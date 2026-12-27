"""Project-scoped cast editor and short local auditions."""
import base64
import threading
from types import SimpleNamespace
from uuid import uuid4

from director_core import Shot
from film_cast_azure import voices as azure_voices
from film_cast import Casting, code, empty_cast, line_slots, validate_profile
from film_cast_voices import catalog
from film_core import film_error, identifier
from film_languages import language as film_language
from project_core import WorkspaceError, text
from stage_settings import effective, select_spec

AUDITIONS = threading.BoundedSemaphore(1)


def get_cast(director,tail):
    store=Casting(director.repo)
    if tail=="/history":
        return {"revisions":store.history()}
    if tail.startswith("/revisions/"):
        revision=identifier(tail[len("/revisions/"):],"Choose a cast revision.")
        return store.at(revision)
    if tail!="":
        raise film_error("Unknown Film casting path.","film_cast",404)
    # Read the plan and configuration from the same SQLite read transaction.
    with director.repo.store.connection() as con:
        con.execute("BEGIN")
        stage_rev,raw=store.stages.latest(con)
        state=director.repo.load(con)
    cast=raw.get("$cast") or empty_cast()
    language=code(raw.get("$language","auto"))
    actors=store.characters.list()
    stage=effective(raw)["voice"]
    shot_rows=[]
    for value in (state.get("plan") or {}).get("shots",[]):
        shot=Shot.parse(value)
        assignment=cast["shots"].get(shot.id,{})
        lines=[]
        error=None
        try:
            slots=line_slots(shot)
        except WorkspaceError as exc:
            slots,error=[],str(exc)
        for slot in slots:
            binding=assignment.get("lines",{}).get(language,{}).get(slot["line"],{})
            recording=binding.get("recording")
            needs_permission=bool(recording and recording.get("actor")!=binding.get("actor",assignment.get("actor")))
            lines.append({**slot,**binding,"needsPermission":needs_permission})
        shot_rows.append({"id":shot.id,"seconds":shot.seconds,"actor":assignment.get("actor"),"lines":lines,"error":error})
    assets=[{"id":a["id"],"revision":a["revision"],"name":a["name"]} for a in director.repo.media.list()
            if a["mime"] in ("audio/wav","audio/mpeg") and a["size"]<=64*1024**2]
    return {"revision":cast["revision"],"stageRevision":stage_rev,"planRevision":state["revision"],
            "enabled":cast["enabled"],"language":language,"automatic":raw.get("$language","auto")=="auto","languageName":film_language(language)["name"],
            "characters":[{"id":c["id"],"name":c["name"]} for c in actors],
            "profiles":{actor:langs[language] for actor,langs in cast["profiles"].items() if language in langs},
            "choices":catalog(language),"shots":shot_rows,"assets":assets,
            "stage":{"template":stage["template"],"enabled":stage["enabled"],
                     "mode":select_spec("voice",stage["template"])["mode"],
                     "azureVoices":azure_voices(language) if stage["template"]=="azure-api" else []}}


def preview(director,payload):
    from film_cast_audio import render
    store=Casting(director.repo)
    rev,raw=store.stages.read()
    language=code(raw.get("$language","auto"))
    if payload.get("stageRevision")!=rev or payload.get("language")!=language:
        raise film_error("The voice or Film language changed. Reload casting.","film_cast_preview",409)
    selected=effective(raw)["voice"]
    profile=validate_profile(payload.get("profile"),language,selected["template"])
    if profile.get("providerTemplate") or (profile["voice"]=="stage" and (selected["template"].endswith("-api") or selected["template"]=="import-voice")):
        raise film_error("Select a local synthesis voice for an audition. The Film run reviews provider transfers.",
                         "film_cast_preview",409)
    caption=text(payload.get("text"),160,multiline=True)
    if not caption.strip() or "\n" in caption or "\r" in caption:
        raise film_error("Enter one short line to audition this voice.","film_cast_preview")
    if not AUDITIONS.acquire(blocking=False):
        raise film_error("Another voice audition is running. Try again shortly.","film_cast_preview",409)
    try:
        shot=Shot(uuid4().hex,8,"Local audition",caption)
        actor="audition"
        cfg={"version":1,"enabled":True,"revision":None,"names":{},"profiles":{actor:{language:profile}},
             "shots":{shot.id:{"actor":actor}}}
        options={**selected["options"],"filmLanguage":language,"$cast":cfg}
        with director.repo.staging() as work:
            filename=work/"audition.wav"
            result=render(filename,director.media.film,director.repo,
                          SimpleNamespace(frames=shot.frames,shots=(shot,)),selected["template"],options)
            sound=filename.read_bytes()
        return {"mime":"audio/wav","audio":base64.b64encode(sound).decode("ascii"),"cue":result["cues"][0],
                "sampleRate":result["sampleRate"]}
    finally:
        AUDITIONS.release()


def post_cast(director,tail,payload):
    if tail=="/preview":
        return preview(director,payload)
    return Casting(director.repo).save(tail.removeprefix("/"),payload)

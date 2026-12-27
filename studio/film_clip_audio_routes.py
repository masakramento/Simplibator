"""Scoped HTTP-to-use-case mapping for the Music Video master's audio editor."""
from functools import partial
import json

from director_core import stable_hash
from film_clip_audio import ClipAudio, interval_asset, language_code
from film_clip_audio_engine import PARAKEET, WHISPER, install, status
from film_clip_audio_media import MAX_BYTES, MIMES
from film_clip_transcript import IRISH, current_job, engine_for, start_job, transcribe
from film_core import film_error,identifier
from film_languages import LANGUAGES
from project_core import WorkspaceError
from store import Conflict


def get_clip_audio(director,tail=""):
    repo=director.repo
    store=ClipAudio(repo)
    if tail=="/history":
        with repo.store.connection() as con:
            rows=con.execute("SELECT body FROM film_clip_editions ORDER BY rowid DESC LIMIT 100").fetchall()
        return {"revisions":[{k:r.get(k) for k in ("revision","parent","created","transcriptRevision")}
                             for r in (json.loads(row[0]) for row in rows)]}
    if tail.startswith("/transcripts/"):
        return store.transcript_at(tail.removeprefix("/transcripts/"))
    if tail.startswith("/revisions/"):
        rid=identifier(tail.removeprefix("/revisions/"),"Choose a saved audio revision.")
        try:
            return store.info(rid)
        except WorkspaceError as exc:
            if exc.code!="clip_audio_revision":
                raise
            return store.transcript_at(rid)
    if tail=="/job":
        return {"job":current_job(repo)}
    if tail not in ("","/"):
        raise film_error("Unknown Music Video audio resource.","clip_audio",404)
    assets=[{k:f[k] for k in ("id","revision","name","mime","url","size","sha256")} for f in repo.media.list()
            if f["mime"] in MIMES and f["size"]<=MAX_BYTES]
    from film_clip_audio_irish import irish_status
    european=[code for code in LANGUAGES if code!="ga"]
    engine={**status(WHISPER),"languages":european,"defaultFor":["auto",*[code for code in european if code!="mt"]]}
    irish={**irish_status(),"defaultFor":["ga"]}
    parakeet={**status(PARAKEET),"languages":european,"defaultFor":["mt"]}
    return {**store.info(),"assets":assets,"engine":engine,"irishEngine":irish,"malteseEngine":parakeet,
            "engines":[engine,parakeet,irish],"job":current_job(repo)}


def post_clip_audio(director,tail,payload):
    if not isinstance(payload,dict):
        raise film_error("Enter the parameters for this Music Video action.","clip_audio")
    store=ClipAudio(director.repo)
    if tail=="/install":
        which=payload.get("engine",WHISPER)
        if which in (WHISPER,PARAKEET):
            info=status(which)
            action=partial(install,engine=which)
        elif which==IRISH:
            from film_clip_audio_irish import irish_install,irish_status
            info=irish_status()
            action=irish_install
        else:
            raise film_error("Choose a reviewed local recognition engine.","clip_audio_install")
        digest=payload.get("manifestSha256")
        if payload.get("consent") is not True or digest!=info["manifestSha256"]:
            raise film_error("Approve this exact speech package and destination.","clip_audio_consent",403)
        if info["installed"]:
            return {"engine":info,"job":None}
        return {"job":start_job(director,"install",digest,lambda progress:action(digest,True,progress),track_bytes=True)}
    if "expectedRevision" not in payload:
        raise Conflict("Send the soundtrack revision shown by this Film.")
    expected=payload["expectedRevision"]
    if tail=="/select":
        row=store.select(director.media.film,payload,expected)
    elif tail=="/range":
        row=store.change_range(payload,expected)
    elif tail=="/detach":
        row=store.detach(expected)
    elif tail=="/lyrics":
        row=store.save_transcript(expected,payload)
    elif tail=="/restore":
        target=store.read(identifier(payload.get("targetRevision"),"Choose a soundtrack revision from this Film."))
        with director.repo.store.connection() as db:
            row=store.save(db,store.locked(db,expected),target["selected"],target["transcriptRevision"])
    elif tail=="/transcribe":
        lang=language_code(payload.get("language","auto"),allow_auto=True)
        chosen=engine_for(lang,payload.get("engine"))
        selected=store.read()
        if selected["revision"]!=expected:
            raise Conflict("The soundtrack changed before transcription.")
        store.selected(selected)
        return {"job":start_job(director,"transcribe",stable_hash([expected,lang,chosen]),lambda:transcribe(director,expected,lang,chosen))}
    else:
        raise film_error("Unknown Music Video audio action.","clip_audio",404)
    return store.info(row["revision"])


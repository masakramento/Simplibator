"""Film casting, line assignment and optimistic revisions within one project's stage settings."""
from copy import deepcopy
import json
import re
from uuid import uuid4

from director_core import MediaRef, Plan, stable_hash
from director_storage import DirectorFiles
from film_cast_azure import voices as azure_voices
from film_cast_voices import CAST_VERSION, catalog
from film_core import film_error, identifier, integer
from film_languages import language as film_language
from store import Conflict, now


def empty_cast():
    return {"version":CAST_VERSION,"revision":None,"enabled":False,"profiles":{},"names":{},"shots":{}}


def code(language):
    return film_language("uk" if language == "auto" else language)["id"]


def line_slots(shot):
    """Partition a shot at frame boundaries. Newlines delineate separately castable dialogue."""
    texts = [line.strip() for line in shot.caption.splitlines() if line.strip()]
    if not texts:
        return []
    if len(texts) > shot.frames:
        raise film_error("Each spoken line needs at least one frame. Extend the shot or combine lines.","film_cast_timing",422)
    counts, slots, used, offset = {}, [], 0, 0
    weights = [max(1,len(re.findall(r"\w+", value, re.UNICODE))) for value in texts]
    free = shot.frames - len(texts)
    for i,(value,weight) in enumerate(zip(texts,weights)):
        used += weight
        end = i + 1 + (free * used // sum(weights))
        token = stable_hash(value)[:24]
        counts[token]=counts.get(token,0)+1
        slots.append({"line":f"{token}-{counts[token]}", "text":value, "start":offset, "end":end})
        offset=end
    return slots


def validate_profile(data, language, template=None):
    if not isinstance(data,dict) or data.keys()-{"voice","pace","expression","providerVoice","providerTemplate"}:
        raise film_error("Choose a casting voice with its supported settings.","film_cast_voice")
    row=next((x for x in catalog(language) if x["id"]==data.get("voice")),None)
    if row is None:
        raise film_error("Choose a voice available for this Film language.","film_cast_voice",422)
    pace=integer(data.get("pace",100),80,130,"Choose a casting pace from 80 to 130 percent.")
    expression=data.get("expression","natural")
    if expression not in ("natural","laugh","breath","sigh") or (row["engine"]!="supertonic" and expression!="natural"):
        raise film_error("This voice does not support that expression.","film_cast_voice",422)
    if row["engine"]=="stage" and pace!=100:
        raise film_error("Edit inherited pace in the selected Voice stage.","film_cast_voice",422)
    result={"voice":row["id"],"pace":pace,"expression":expression}
    if row.get("provider"):
        if template!=row["provider"] or data.get("providerVoice") not in (None,row["providerVoice"]):
            raise film_error("Connect and select Azure Speech in the Voice stage to assign this child voice.",
                             "film_cast_provider",409)
        result.update(providerTemplate=row["provider"],providerVoice=row["providerVoice"])
        return result
    override=data.get("providerVoice")
    if override:
        valid=(row["engine"]=="stage" and data.get("providerTemplate")==template
               and ((template=="azure-api" and override in azure_voices(language))
                    or (template=="eleven-voice-api" and isinstance(override,str) and re.fullmatch(r"[A-Za-z0-9]{12,32}",override))))
        if not valid:
            raise film_error("Choose a voice for the selected API and Film language.","film_cast_provider",422)
        result.update(providerTemplate=template,providerVoice=override)
    return result


class Casting:
    def __init__(self, repo):
        from stage_settings import StageSettings
        self.repo, self.stages = repo, StageSettings(repo)

    @property
    def characters(self):
        from film_characters import CharacterLibrary
        return CharacterLibrary(self.repo)

    def history(self):
        versions=[]
        seen=set()
        with self.repo.store.connection() as con:
            for row in con.execute("SELECT body FROM film_stage_revisions ORDER BY rowid DESC"):
                cast=json.loads(row["body"]).get("$cast")
                if cast and cast["revision"] not in seen:
                    seen.add(cast["revision"])
                    versions.append({key:cast.get(key) for key in ("revision","parent","created","enabled")})
                    if len(versions)==50:
                        break
        return versions

    def at(self, revision):
        identifier(revision,"Choose a saved casting revision.")
        with self.repo.store.connection() as con:
            query = """SELECT body FROM film_stage_revisions
                       WHERE json_extract(body,'$."$cast".revision')=? ORDER BY rowid DESC LIMIT 1"""
            row=con.execute(query,(revision,)).fetchone()
        if not row:
            raise film_error("Casting revision unavailable in this Film.","film_cast_revision",404)
        return json.loads(row["body"])["$cast"]

    def save(self, action, data):
        if action not in {"enable","profile","assign","recording","restore"} or not isinstance(data,dict):
            raise film_error("Unknown Film casting action.","film_cast",404)
        actor = data.get("actor")
        actor_row = None
        if actor is not None:
            actor_row=self.characters.get(identifier(actor,"Select a character from this Film."))
        preliminary=self.stages.read()[1]
        lang=code(preliminary.get("$language","auto"))
        if data.get("language")!=lang:
            raise Conflict("The Film language changed. Reopen casting.")
        from stage_settings import effective
        profile=validate_profile(data.get("profile"),lang,effective(preliminary)["voice"]["template"]) if action=="profile" else None
        restore=self.at(data.get("targetRevision")) if action=="restore" else None
        recording=None
        if action=="recording" and data.get("asset") is not None:
            if data.get("authorized") is not True:
                raise film_error("Confirm permission to use this performance for this line.","film_cast_rights",403)
            ref=MediaRef.parse(data["asset"])
            asset,_=self.repo.pin(ref,("audio/wav","audio/mpeg"),64*1024**2,True)
            recording={"asset":ref.dto(),"sha256":asset.sha256,"authorized":True}
        with self.repo.store.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            DirectorFiles.check_idle(con)
            stage_revision,raw=self.stages.latest(con)
            current=raw.get("$cast",empty_cast())
            if ("expectedRevision" not in data or "stageRevision" not in data or stage_revision!=data["stageRevision"]
                    or current["revision"]!=data["expectedRevision"]):
                raise Conflict("Casting or stage settings changed. Reload before saving.")
            changed=deepcopy(current)
            if actor_row:
                changed["names"][actor]=actor_row["name"]
            if action=="restore":
                changed={**deepcopy(restore),"revision":current["revision"],"parent":current.get("parent"),
                         "created":current.get("created")}
            elif action=="enable":
                if type(data.get("enabled")) is not bool:
                    raise film_error("Choose whether to use character casting.","film_cast")
                changed["enabled"]=data["enabled"]
            elif action=="profile":
                if actor_row is None:
                    raise film_error("Select a character before editing a voice.","film_cast_character")
                changed["profiles"].setdefault(actor,{})[lang]=profile
            else:
                state=self.repo.load(con)
                if "planRevision" not in data or data["planRevision"]!=state["revision"] or not state["plan"]:
                    raise Conflict("Save and reload the Film plan before assigning its dialogue.")
                shot=next((s for s in Plan.parse(state["plan"]).shots if s.id==data.get("shot")),None)
                if shot is None:
                    raise film_error("This shot is outside the saved Film.","film_cast_shot",404)
                slot=data.get("line")
                slots=line_slots(shot)
                if slot is not None and slot not in {s["line"] for s in slots}:
                    raise Conflict("This dialogue changed. Reopen its speaker assignment.")
                target=changed["shots"].setdefault(shot.id,{"actor":None,"lines":{}})
                if slot is None and action=="assign":
                    target["actor"]=actor
                elif slot is not None:
                    row=target["lines"].setdefault(lang,{}).setdefault(slot,{})
                    if action=="recording":
                        if recording:
                            row["recording"]={**recording,"actor":row.get("actor",target.get("actor")),"authorizedAt":now()}
                        else:
                            row.pop("recording",None)
                    elif data.get("inherit") is True:
                        row.pop("actor",None)
                    else:
                        row["actor"]=actor
                else:
                    raise film_error("Select one spoken line for its recording.","film_cast_line")
                if len(changed["shots"])>1024:
                    live={s["id"] for s in state["plan"]["shots"]}
                    changed["shots"]={k:v for k,v in changed["shots"].items() if k in live}
            if len(changed["profiles"])>128:
                raise film_error("This Film has reached its 128-character casting limit.","film_cast")
            if changed!=current:
                from stage_settings import default, effective
                changed.update(revision=uuid4().hex,parent=current["revision"],created=now())
                raw["$cast"]=changed
                if action in {"enable","restore"} and changed["enabled"]:
                    voice=effective(raw)["voice"]
                    raw["voice"]={**voice,"enabled":True}
                    if effective(raw)["mix"]["template"]=="source-audio":
                        raw["mix"]={**default("mix"),"template":"mix-stems"}
                stage_revision=uuid4().hex
                con.execute("INSERT INTO film_stage_revisions VALUES (?,?)",
                            (stage_revision,json.dumps(raw,ensure_ascii=False)))
            return {"revision":changed["revision"],"stageRevision":stage_revision}


def resolve(plan, cast, language, *, strict=True):
    """Resolve only live, spoken lines. Keys, names and recording grants stay on this machine."""
    lang=code(language)
    choices={row["id"]:row for row in catalog(lang)}
    cues=[]
    start=0
    for shot in plan.shots:
        state=cast.get("shots",{}).get(shot.id,{})
        for slot in line_slots(shot):
            override=state.get("lines",{}).get(lang,{}).get(slot["line"],{})
            actor=override.get("actor",state.get("actor"))
            recording=override.get("recording")
            if strict and recording and recording.get("actor")!=actor:
                raise film_error("Reconfirm or remove the recording after changing this line's character.",
                                 "film_cast_recording",409)
            profile=cast.get("profiles",{}).get(actor,{}).get(lang)
            missing = bool(actor and not profile and not override.get("recording"))
            if strict and missing:
                raise film_error("Choose a voice for this character in the current Film language.","film_cast_voice",409)
            profile=profile or {"voice":"stage","pace":100,"expression":"natural"}
            intent=choices.get(profile["voice"])
            if strict and intent is None and not override.get("recording"):
                raise film_error("This character's voice is unavailable in the Film language.","film_cast_voice",409)
            cues.append({**slot,"start":start+slot["start"],"end":start+slot["end"],"shot":shot.id,"actor":actor,
                         "name":cast.get("names",{}).get(actor),"missing":missing,"profile":profile,"choice":intent or choices["stage"],
                         "recording":override.get("recording")})
        start+=shot.frames
    return cues

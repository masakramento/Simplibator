"""Film-scoped selection of a locally installed Ollama planning model."""
import json
import re
from uuid import uuid4

import bridges
from director_storage import DirectorFiles
from film_core import film_error
from store import Conflict

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./:-]{0,110}")
DIGEST = re.compile(r"[0-9a-f]{64}")

def inventory():
    try:
        rows=bridges.read_json(bridges.OLLAMA+"/api/tags",timeout=3).get("models",[])
    except (OSError,ValueError,TypeError):
        return []
    result=[]
    for row in rows if isinstance(rows,list) else []:
        if not isinstance(row,dict):
            continue
        name,raw_digest,details=row.get("name"),row.get("digest"),row.get("details")
        if not isinstance(name,str) or not isinstance(raw_digest,str) or not isinstance(details,dict) or type(row.get("size")) is not int:
            continue
        digest=raw_digest.removeprefix("sha256:")
        if (not NAME.fullmatch(name) or not DIGEST.fullmatch(digest) or ":cloud" in name.lower()
                or name.lower().endswith("-cloud") or row.get("remote_model") or row.get("remote_host")
                or str(details.get("format","")).lower()!="gguf" or details.get("family") in ("bert","nomic-bert")):
            continue
        result.append({"name":name,"digest":digest,"bytes":row["size"],"quantization":details.get("quantization_level",""),
                       "parameters":details.get("parameter_size","")})
    return result

def resolved_choice(selection):
    if not selection:
        return bridges.LLM
    match=next((row for row in inventory() if row["name"]==selection["name"] and row["digest"]==selection["digest"]),None)
    if not match:
        raise film_error("The selected local language model changed or is unavailable. Select an installed model again.","film_llm",409)
    try:
        info=bridges.read_json(bridges.OLLAMA+"/api/show",{"model":match["name"]},timeout=8)
    except (OSError,ValueError):
        raise film_error("Could not inspect this model on local Ollama.","film_llm",503) from None
    if (info.get("remote_model") or info.get("remote_host")
            or "completion" not in info.get("capabilities",["completion"])):
        raise film_error("Choose a chat model with local weights for this stage.","film_llm",422)
    return match["name"]

def view_models(director):
    _,settings=director.stages.store.read()
    return {"local":inventory(),"selected":settings.get("$storyModel"),"default":bridges.LLM,
            "script":director.stages.settings["script"]["template"],"revision":director.stages.revision}

def select_model(director,data):
    if not isinstance(data.get("name"),str) or not isinstance(data.get("digest"),str):
        raise film_error("Select an installed local language model.","film_llm")
    selected={"name":data["name"],"digest":data["digest"]}
    resolved_choice(selected)
    store=director.stages.store
    with director.repo.store.connection() as con:
        con.execute("BEGIN IMMEDIATE")
        DirectorFiles.check_idle(con)
        revision,raw=store.latest(con)
        if "expectedRevision" not in data or revision!=data["expectedRevision"]:
            raise Conflict("The Film settings changed. Reopen the model picker.")
        from stage_settings import default
        script=raw.get("script",default("script"))
        if script["template"]!="ollama":
            script={**default("script"),"template":"ollama"}
        updated={**raw,"script":script,"$storyModel":selected}
        if updated!=raw:
            con.execute("INSERT INTO film_stage_revisions VALUES (?,?)",(uuid4().hex,json.dumps(updated)))
    return {"model":selected}

def project_planner(default,pipeline):
    _,settings=pipeline.store.read()
    from director_engine import OllamaStoryPlanner
    if not isinstance(default,OllamaStoryPlanner):
        return default
    from film_characters import CharacterLibrary
    return OllamaStoryPlanner(settings.get("$storyModel"),lambda story: CharacterLibrary(pipeline.repo).mentioned(story))

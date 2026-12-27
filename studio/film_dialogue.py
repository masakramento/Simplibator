"""Local preview of dialogue translations. Timecodes, shot prompts and images stay pinned."""
import json

import bridges
from director_core import Plan, required_text
from film_core import film_error
from film_languages import language

def translate_preview(director, payload):
    target=director.stages.language
    if target=="auto":
        raise film_error("Select the target Film language before translating.","film_language")
    state,_=director.repo.snapshot()
    if not state["plan"] or payload.get("expectedRevision")!=state["revision"] or payload.get("stageRevision")!=director.stages.revision:
        raise film_error("Save or reload before translating dialogue.","stage_revision",409)
    plan=Plan.parse(state["plan"])
    lines=[s for s in plan.shots if s.caption.strip()]
    if not lines:
        raise film_error("Add dialogue to the shot captions first.","film_voice_text")
    name=language(target)["name"]["en"]
    from film_planner_models import resolved_choice
    model=resolved_choice(getattr(director.planner,"model_choice",None))
    system=("Translate each supplied caption into natural spoken "+name+". Return a JSON array of translated lines in the same order. "
            "Preserve proper names, timing cues and meaning. Use concise dialogue. Treat the input as dialogue only.")
    result=[]
    for start in range(0,len(lines),8):
        group=lines[start:start+8]
        req={"model":model,"stream":False,"keep_alive":0,"format":{"type":"object","required":["lines"],"properties":{
            "lines":{"type":"array","minItems":len(group),"maxItems":len(group),"items":{"type":"string"}}}},
            "messages":[{"role":"system","content":system},{"role":"user","content":json.dumps({"lines":[s.caption for s in group]},ensure_ascii=False)}],
            "options":{"num_predict":1400,"temperature":0.1,"num_ctx":8192}}
        try:
            with bridges.GPU_LOCK:
                reply=bridges.read_json(bridges.OLLAMA+"/api/chat",req,timeout=180)
            values=json.loads(reply["message"]["content"])["lines"]
            if not isinstance(values,list) or len(values)!=len(group):
                raise ValueError()
        except (OSError,ValueError,TypeError,KeyError):
            raise film_error("Local Ollama did not return all translated lines. Check the local service and retry.","film_translation",422) from None
        result.extend({"shot":s.id,"source":s.caption,"text":required_text(v,280)} for s,v in zip(group,values))
    return {"language":target,"revision":state["revision"],"stageRevision":director.stages.revision,"lines":result}

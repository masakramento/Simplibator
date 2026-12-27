"""HTTP DTO mapping for project Film production settings."""
from stage_advisor import advisor_status, install_tool, propose, tool_catalog
from stage_api import STAGE_APIS
from stage_commercial import COMMERCIAL
from stage_graph import graph_action, graph_library
from stage_pipeline import connection
from stage_runners import piper_status
from stage_settings import CATALOG, STAGES, compatible, select_spec, spec_options
from film_languages import LANGUAGES
from film_voice_packs import voice_options, manifests, install_pack
from stage_music_ace_install import TOOL as ACE_TOOL, tool_catalog as music_tools, install_tool as install_music
from film_dialogue import translate_preview
from director_core import Plan, required_text
from film_core import film_error

SOURCES={
    "script":("Ollama MIT · Qwen2.5 7B Apache-2.0","https://huggingface.co/Qwen/Qwen2.5-7B-Instruct"),
    "guides":("Project media · FFmpeg build license","https://ffmpeg.org/legal.html"),
    "continuity":("Project media · FFmpeg build license","https://ffmpeg.org/legal.html"),
    "video":("ComfyUI GPL-3.0 · LTX model license","https://huggingface.co/Lightricks/LTX-2.5"),
    "voice":("Piper GPL-3.0 · separate voice terms","https://github.com/OHF-Voice/piper1-gpl"),
    "music":("Original Studio synthesis or project recording","https://docs.python.org/3/library/wave.html"),
    "effects":("Original Studio synthesis or project recording","https://docs.python.org/3/library/wave.html"),
    "mix":("FFmpeg build license","https://ffmpeg.org/ffmpeg-filters.html#amix"),
    "captions":("FFmpeg build license","https://ffmpeg.org/ffmpeg-formats.html"),
    "export":("FFmpeg build license · libx264 GPL","https://ffmpeg.org/legal.html"),
    "qc":("FFmpeg build license","https://ffmpeg.org/ffprobe.html"),
}
def view(director):
    pipeline=director.stages
    rows=[]
    for stage in CATALOG:
        sid=stage["id"]
        templates=[]
        for item in stage["templates"]:
            tid=item["id"]
            flavor=item["mode"]
            terms,link=SOURCES[sid]
            if tid=="timed": terms,link="Studio parser",None
            if tid.startswith("import-"): terms,link="Project asset rights",None
            if tid=="holos": terms="MIT engine & weights · CC0 voice pack"
            if tid=="supertonic": terms="MIT inference code · Open RAIL-M weights & presets"
            if tid=="ace-step": terms="ACE-Step MIT · Comfy package Apache-2.0"
            row=item | {"fields":spec_options(sid,tid,pipeline.language),"compatible":compatible(tid,pipeline.language),
                        "license":terms if flavor=="local" else
                        "Provider terms" if flavor=="commercial" else "Apache-2.0 serving framework · model terms apply",
                        "source":item.get("source") or link}
            if flavor!="local":
                row["connection"]=connection(director.scope,sid,tid)
            templates.append(row)
        rows.append(stage | {"templates":templates,"selected":pipeline.settings[sid]})
    lang=pipeline.language
    return {"revision":pipeline.revision,"stages":rows,"language":lang,"languages":list(LANGUAGES.values()),
            "voices":voice_options("uk" if lang=="auto" else lang),
            "advisor":advisor_status(),"tools":tool_catalog()+manifests()+music_tools(),
            "speakers":piper_status()["speakers"]}

def suggestion(stage, locale, lang):
    entries=[]
    for t in STAGES[stage]["templates"]:
        if not compatible(t["id"],lang):
            continue
        opts={}
        for key,field in spec_options(stage,t["id"],lang).items():
            if field["type"]=="enum":
                opts[key]=field["values"]
            if field["type"]=="int" and key not in {"index","seed"}:
                opts[key]=sorted({field["min"],field["max"],field["default"],*range(field["min"],field["max"]+1,5)})
        entries.append({"id":t["id"],"name":t["name"][locale],"description":t["description"][locale],
                        "mode":"local" if t["mode"]=="local" else "api","options":opts})
    return entries

def get_stage(director, tail):
    section, _, rest = tail.lstrip("/").partition("/")
    subpath = "/" + rest if rest else ""
    if section=="direction":
        from film_direction_routes import get_direction
        return get_direction(director,subpath)
    if section=="clip-audio":
        from film_clip_audio_routes import get_clip_audio
        return get_clip_audio(director,subpath)
    if section=="characters":
        from film_character_routes import get_characters
        return get_characters(director,subpath)
    if section=="casting":
        from film_cast_routes import get_cast
        return get_cast(director,subpath)
    if section=="profiles":
        from film_profile_routes import get_profiles
        return get_profiles(director,subpath)
    if section=="training":
        from film_training_routes import get_training
        return get_training(director,subpath)
    if tail=="/story-models":
        from film_planner_models import view_models
        return view_models(director)
    if tail=="":
        return view(director)
    if tail=="/graph":
        return graph_library(director)
    if tail=="/music-graph":
        from stage_music_graph import music_graph_library
        return music_graph_library(director)
    raise film_error("Unknown Film stage route.","stage_route",404)

def post_stage(director,tail,payload):
    section, _, rest = tail.lstrip("/").partition("/")
    subpath = "/" + rest if rest else ""
    if section=="direction":
        from film_direction_routes import post_direction
        return post_direction(director,subpath,payload)
    if section=="clip-audio":
        from film_clip_audio_routes import post_clip_audio
        return post_clip_audio(director,subpath,payload)
    if section=="characters":
        from film_character_routes import post_characters
        return post_characters(director,subpath,payload)
    if section=="casting":
        from film_cast_routes import post_cast
        return post_cast(director,subpath,payload)
    if section=="profiles":
        from film_profile_routes import post_profiles
        return post_profiles(director,subpath,payload)
    if section=="training":
        from film_training_routes import post_training
        return post_training(director,subpath,payload)
    if tail=="/story-models/select":
        from film_planner_models import select_model
        return select_model(director,payload)
    pipeline=director.stages
    if tail.startswith("/graph/"):
        return graph_action(director,tail.rsplit("/",1)[1],payload)
    if tail.startswith("/music-graph/"):
        from stage_music_graph import music_graph_action
        return music_graph_action(director,tail.rsplit("/",1)[1],payload)
    if tail=="/preflight":
        return pipeline.preview(director,payload)
    if tail=="/language":
        pipeline.store.set_language(payload)
        return {"revision":pipeline.store.read()[0]}
    if tail=="/translate":
        return translate_preview(director,payload)
    if tail=="/apply-translation":
        state,_=director.repo.snapshot()
        lines=payload.get("lines")
        if (payload.get("stageRevision")!=pipeline.revision or payload.get("language")!=pipeline.language
                or payload.get("expectedRevision")!=state["revision"] or not state["plan"]):
            raise film_error("The Film or its language changed. Preview the dialogue again.","stage_revision",409)
        plan=Plan.parse(state["plan"]).dto()
        spoken={s["id"] for s in plan["shots"] if s["caption"]}
        if not isinstance(lines,dict) or lines.keys()!=spoken:
            raise film_error("Review each nonempty dialogue line before applying.","film_translation")
        for shot in plan["shots"]:
            if shot["id"] in lines:
                shot["caption"]=required_text(lines[shot["id"]],280)
        translated = Plan.parse(plan)
        with director.repo.store.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            director.repo.check_idle(con)
            current = director.repo.load(con)
            if pipeline.store.latest(con)[0] != payload["stageRevision"] or current["revision"] != state["revision"]:
                raise film_error("The Film changed while reviewing this translation.", "stage_revision", 409)
            director.repo.write_plan(con, current, translated)
        return director.read()
    if tail=="/install":
        tool=payload.get("tool")
        handler=install_music if tool==ACE_TOOL else install_pack if isinstance(tool,str) and tool.startswith("film-voice-") else install_tool
        return handler(tool,consent=payload.get("consent") is True,
                            expected_digest=payload.get("manifestSha256"))
    sid,tid=payload.get("stage"),payload.get("template")
    if not isinstance(sid,str) or sid not in STAGES:
        raise film_error("Choose a Film stage.","stage_route")
    if tail=="/propose":
        loc="uk" if payload.get("locale")=="uk" else "en"
        return propose(sid,payload.get("prompt"),suggestion(sid,loc,pipeline.language),provider=payload.get("provider","local"),
                       consent=payload.get("consent") is True,locale=loc)
    template=select_spec(sid,tid)
    scope=director.scope
    if tail=="/save":
        pipeline.store.update(payload, connection(scope,sid,tid))
        # The request's frozen object still describes its previous revision.
        return {"revision":pipeline.store.read()[0]}
    if template["mode"]=="local":
        raise film_error("This template runs locally.","stage_key")
    chosen=COMMERCIAL if template["mode"]=="commercial" else STAGE_APIS
    if tail=="/connect":
        if payload.get("consent") is not True:
            raise film_error("Confirm the provider connection first.","stage_key",409)
        if chosen is COMMERCIAL:
            return chosen.bind(scope,sid,tid,payload.get("key"))
        return chosen.bind(scope,sid,tid,payload.get("endpoint"),payload.get("key"),consent=True)
    if tail=="/forget":
        chosen.forget(scope,sid,tid)
        return {"bound":False}
    raise film_error("Unknown Film stage action.","stage_route",404)

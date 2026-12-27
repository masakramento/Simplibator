"""Project-scoped, optimistic selections for the eleven Film Director stages."""
import json
import re
from pathlib import Path
from uuid import uuid4

from director_core import MediaRef, stable_hash
from director_storage import DirectorFiles
from film_core import film_error, integer
from project_core import text
from store import Conflict

CATALOG = json.loads(Path(__file__).with_name("stage_catalog.json").read_text(encoding="utf-8"))
STAGES = {stage["id"]: stage for stage in CATALOG}
TEMPLATES = {(stage["id"], row["id"]): row for stage in CATALOG for row in stage["templates"]}
OPTIONAL = {stage["id"] for stage in CATALOG if stage["optional"]}
POST = ("voice", "music", "effects", "mix", "captions", "export", "qc")
WORKERS = {"cog-api", "bento-api"}
AZURE_REGIONS = ("westeurope", "northeurope", "germanywestcentral", "swedencentral", "eastus", "westus2", "uksouth")

def select_spec(stage, template):
    if not isinstance(stage, str) or not isinstance(template, str) or (stage, template) not in TEMPLATES:
        raise film_error("Choose a listed template for this stage.", "stage_template")
    return TEMPLATES[stage, template]

def default(stage):
    return {"template": STAGES[stage]["templates"][0]["id"], "enabled": stage not in OPTIONAL,
            "options": {}, "instruction": ""}

def effective(settings):
    return {sid: settings.get(sid, default(sid)) for sid in STAGES}

def spec_options(sid, template, language="auto"):
    if template in {"import-voice", "import-music", "import-effects", "extract-png"}:
        return {"asset": {"type":"asset", "kind":"video" if sid == "guides" else "audio"},
                **({"index": {"type":"int","min":0,"max":86400,"default":0}} if sid == "guides" else {})}
    if template == "piper":
        if language not in {"auto","uk"}:
            from film_voice_packs import voice_options
            return {"speaker":enum("auto",*(v["id"] for v in voice_options(language) if v["id"]!="auto")),
                    "pace":number(80,135,100)}
        return {"speaker":enum("tetiana","lada","mykyta","serhiy"),"pace":number(80,135,100)}
    if template == "holos":
        return {"speaker":enum("female-mezzo-adult-bright","male-baritone-mature-warm","child-boy-mid-warm"),
                "pace":number(75,130,100)}
    if template == "supertonic":
        return {"speaker":enum(*(f"{sex}{num}" for sex in ("F","M") for num in range(1,6))),
                "pace":number(75,130,100),"expression":enum("natural","laugh","breath","sigh")}
    if template == "ace-step":
        return {"mood":enum("upbeat","curious","gentle"),"tempo":number(80,168,120),
                "musicPrompt":{"type":"text","max":1000,"default":""},"seed":number(0,2147483647,42)}
    if template == "original-score":
        return {"mood":enum("upbeat","curious","gentle"), "tempo":number(80,168,120)}
    if template == "synth-foley":
        return {"cue":enum("auto","steps","wind","water","chime","knock","splash")}
    if template == "mix-stems":
        return {"audioFormat":enum("both","mp3","wav"), **{k+"Gain":number(0,100,v) for k,v in
                (("source",100),("voice",100),("music",45),("effects",65))}}
    if template == "eleven-voice-api":
        return {"voiceId":{"type":"voiceId","default":"JBFqnCBsd6RMkjVDRZzb"}}
    if template == "azure-api":
        from film_cast_azure import voices as azure_voices
        voices=azure_voices("uk" if language=="auto" else language)
        return {"speaker":enum(*voices),"region":enum(*AZURE_REGIONS)}
    return {}

def enum(*values):
    return {"type":"enum", "values":list(values), "default":values[0]}

def number(low, high, base):
    return {"type":"int", "min":low, "max":high, "default":base}

def check_options(repo, stage, template, given, language="auto"):
    schema = spec_options(stage, template, language)
    if not isinstance(given, dict) or given.keys() - schema.keys():
        raise film_error("Unknown options for the selected template.", "stage_options")
    final = {}
    for key, value in given.items():
        field = schema[key]
        kind = field["type"]
        if kind == "asset":
            ref = MediaRef.parse(value)
            if ref:
                mimes = ("audio/wav","audio/mpeg") if field["kind"] == "audio" else ("video/mp4","video/webm")
                repo.pin(ref, mimes, 128*1024*1024)
                final[key] = ref.dto()
        elif kind == "enum":
            if value not in field["values"]:
                raise film_error("Choose an offered option.", "stage_options")
            final[key] = value
        elif kind == "int":
            final[key] = integer(value, field["min"], field["max"], "Stage value is out of range.")
        elif kind == "text":
            final[key] = text(value, field["max"], multiline=True)
        else:
            if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9]{12,32}", value):
                raise film_error("Enter an ElevenLabs voice ID.", "stage_options")
            final[key] = value
    return final

class StageSettings:
    def __init__(self, repo):
        self.repo = repo
        with repo.store.connection() as con:
            con.execute("CREATE TABLE IF NOT EXISTS film_stage_revisions (id TEXT PRIMARY KEY, body TEXT NOT NULL)")
            con.execute("CREATE TABLE IF NOT EXISTS film_stage_drafts (shots TEXT PRIMARY KEY, template TEXT NOT NULL)")

    def record_draft(self, shots, template):
        key=stable_hash([s["id"] for s in shots])
        with self.repo.store.connection() as con:
            con.execute("INSERT OR IGNORE INTO film_stage_drafts VALUES (?,?)",(key,template))

    def draft_template(self, plan):
        with self.repo.store.connection() as con:
            row=con.execute("SELECT template FROM film_stage_drafts WHERE shots=?",
                            (stable_hash([s.id for s in plan.shots]),)).fetchone()
        return row["template"] if row else None

    @staticmethod
    def latest(con):
        row = con.execute("SELECT id,body FROM film_stage_revisions ORDER BY rowid DESC LIMIT 1").fetchone()
        return (row["id"],json.loads(row["body"])) if row else (None,{})

    def read(self):
        with self.repo.store.connection() as con:
            return self.latest(con)

    def update(self, data, binding):
        sid, tid = data.get("stage"), data.get("template")
        template = select_spec(sid, tid)
        on = data.get("enabled", True)
        if "expectedRevision" not in data or type(on) is not bool or (not on and sid not in OPTIONAL):
            raise film_error("Reload the stage controls and choose a valid stage state.", "stage_state")
        language=self.read()[1].get("$language","auto")
        opts = check_options(self.repo, sid, tid, data.get("options",{}), language)
        if on and not compatible(tid,language):
            raise film_error("This voice does not support the selected Film language.","film_voice_language")
        instruction = text(data.get("instruction",""), 2000, multiline=True)
        selected = {"template":tid, "enabled":on, "options":opts, "instruction":instruction}
        if template["mode"] != "local":
            if not binding.get("bound"):
                raise film_error("Connect this template with its API key first.", "stage_key", 409)
            selected["endpointId"] = binding["endpointId"]
        with self.repo.store.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            DirectorFiles.check_idle(con)
            revision, settings = self.latest(con)
            if revision != data["expectedRevision"]:
                raise Conflict("Stage settings changed in another window. Reopen this stage.")
            changed = dict(settings)
            previous=effective(settings)[sid]
            if tid==previous["template"] and previous.get("variant"):
                selected["variant"]=previous["variant"]
            if tid=="ace-step" and tid==previous["template"]:
                selected.update({k:previous[k] for k in ("workflow","workflowDigest") if k in previous})
            if data.get("newVariant") is True and sid in POST:
                selected["variant"]=selected.get("variant",0)+1
            changed[sid] = selected
            # An explicitly enabled stem must reach the final mix.
            if sid in OPTIONAL and on and effective(changed)["mix"]["template"] == "source-audio":
                changed["mix"] = {**default("mix"), "template":"mix-stems"}
            if sid == "mix" and tid == "source-audio" and any(effective(changed)[s]["enabled"] for s in OPTIONAL):
                raise film_error("Turn off separate stems first or select the stem mixer.", "stage_mix")
            if changed != settings:
                con.execute("INSERT INTO film_stage_revisions VALUES (?,?)",
                            (uuid4().hex,json.dumps(changed,ensure_ascii=False)))

    def set_language(self,data):
        from film_languages import LANGUAGES
        lang=data.get("language")
        if not isinstance(lang,str) or (lang!="auto" and lang not in LANGUAGES):
            raise film_error("Choose a supported Film language.","film_language")
        with self.repo.store.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            DirectorFiles.check_idle(con)
            revision,settings=self.latest(con)
            if "expectedRevision" not in data or revision!=data["expectedRevision"]:
                raise Conflict("Film settings changed. Reload before selecting the language.")
            if settings.get("$language","auto")==lang:
                return
            cfg=effective(settings)["voice"].copy()
            use_suggestion = "voice" not in settings or cfg.get("languageSuggested") or not compatible(cfg["template"], lang)
            if use_suggestion:
                cfg = {**default("voice"), "enabled": cfg["enabled"], "languageSuggested": True}
                if lang == "uk":
                    cfg["template"] = "holos"
                elif lang != "auto" and compatible("supertonic", lang):
                    cfg["template"] = "supertonic"
                    if lang == "fr":
                        cfg["options"] = {"speaker": "F3"}
            elif cfg["template"] in {"piper","azure-api"}:
                cfg["options"]={k:v for k,v in cfg["options"].items() if k!="speaker"}
            settings.update({"$language":lang,"voice":cfg})
            con.execute("INSERT INTO film_stage_revisions VALUES (?,?)",
                        (uuid4().hex,json.dumps(settings,ensure_ascii=False)))

def compatible(template, lang):
    if lang=="auto":
        return True
    if template=="holos":
        return lang=="uk"
    if template=="supertonic":
        from stage_multilingual_voice import supported_languages
        return lang in supported_languages()
    if template=="eleven-voice-api":
        from film_languages import language
        return language(lang)["elevenV2"]
    return True

def behavior(sid, row):
    if not row["enabled"]:
        return None
    defaults = {key:value.get("default") for key,value in spec_options(sid, row["template"]).items() if "default" in value}
    values=[row["template"], defaults | row["options"], row.get("endpointId")]
    if row.get("workflowDigest"):
        values.append(row["workflowDigest"])
    return values+[row["variant"]] if row.get("variant") else values

def signature(settings, ids):
    actual = [behavior(s, settings[s]) for s in ids]
    return None if actual == [behavior(s,default(s)) for s in ids] else stable_hash(actual)

"""Project-specific director preferences, shot drafts and exact cloud approval."""
import json
from math import ceil
from functools import lru_cache
from uuid import uuid4

from director_core import equal_spans, required_text, stable_hash, timed_script
from film_core import film_error, integer
from film_direction_values import PRESETS, SHORTS_MAX_SECONDS, TREATMENTS, treatment
from project_core import text
from stage_advisor import advisor_status
from stage_pipeline import CONSENTS

PROVIDERS = ("builtin", "ollama", "codex", "stage")
SHORTS_LENGTHS = {"seconds": 30, "shotSeconds": 3}


@lru_cache(maxsize=1)
def default_provider():
    from film_planner_models import inventory
    import bridges
    return "ollama" if any(row["name"] == bridges.LLM for row in inventory()) else "builtin"


def default_settings():
    return {"selected": "cartoon", "profiles": {
        mode: {"provider": default_provider(), "intensity": 65 if mode == "cartoon" else 35,
               "clipPreset": "performance", **(SHORTS_LENGTHS if mode == "shorts" else {})} for mode in TREATMENTS}}


def latest(con):
    con.execute("CREATE TABLE IF NOT EXISTS film_direction_preferences (id TEXT PRIMARY KEY, body TEXT NOT NULL)")
    row = con.execute("SELECT id,body FROM film_direction_preferences ORDER BY rowid DESC LIMIT 1").fetchone()
    if row:
        state = json.loads(row["body"])
        if "shorts" not in state["profiles"]:
            state["profiles"]["shorts"] = default_settings()["profiles"]["shorts"]
        else:
            state["profiles"]["shorts"] = {**SHORTS_LENGTHS, **state["profiles"]["shorts"]}
        return row["id"], state
    defaults = default_settings()
    existing = con.execute("SELECT body FROM director_state WHERE singleton=1").fetchone()
    if existing:
        saved = json.loads(existing["body"]).get("plan") or {}
        if saved and not saved.get("treatment"):
            for mode in ("cartoon", "film"):
                defaults["profiles"][mode]["provider"] = "stage"
    return None, defaults


def matching(payload, revision):
    if "expectedRevision" not in payload or payload["expectedRevision"] != revision:
        raise film_error("The directing settings changed. Reload and try again.", "direction_revision", 409)


def get_direction(director, tail=""):
    if tail == "/examples":
        from film_blocking_templates import example_stories
        return {"examples": example_stories()}
    if tail:
        raise film_error("Unknown directing setting.", "direction_route", 404)
    with director.repo.store.connection() as con:
        revision, state = latest(con)
    return {**state, "revision": revision, "codex": advisor_status()["codex"]}


def save_settings(director, payload):
    mode = treatment(payload.get("selected"))
    if not mode:
        raise film_error("Choose the production mode.", "director_treatment")
    profile = payload.get("profile", {})
    allowed = {"provider", "intensity", "clipPreset"}
    if mode == "shorts":
        allowed.update(SHORTS_LENGTHS)
    if not isinstance(profile, dict) or profile.keys() - allowed:
        raise film_error("Choose supported directing settings.", "direction_settings")
    with director.repo.store.connection() as con:
        con.execute("BEGIN IMMEDIATE")
        revision, state = latest(con)
        matching(payload, revision)
        changes = {**state["profiles"][mode], **profile}
        if changes["provider"] not in PROVIDERS or changes["clipPreset"] not in PRESETS:
            raise film_error("Choose a supported writer and performance preset.", "direction_settings")
        if mode == "clip" and changes["provider"] == "stage":
            raise film_error("Choose an audio-aware shot writer for a music video.", "direction_settings")
        if mode == "shorts" and changes["provider"] == "stage":
            raise film_error("Choose a portrait shot writer for Shorts.", "direction_settings")
        if mode == "shorts":
            integer(changes["seconds"], 1, SHORTS_MAX_SECONDS, "Choose a Short from 1 to 180 seconds.")
            equal_spans(changes["seconds"], changes["shotSeconds"])
        integer(changes["intensity"], 0, 100, "Set physical comedy from 0 to 100.")
        if state["selected"] != mode or changes != state["profiles"][mode]:
            state["selected"] = mode
            state["profiles"][mode] = changes
            revision = uuid4().hex
            con.execute("INSERT INTO film_direction_preferences VALUES (?,?)",
                        (revision, json.dumps(state, ensure_ascii=False)))
    return {**state, "revision": revision, "codex": advisor_status()["codex"]}


def draft_inputs(director, payload, settings):
    mode = settings["selected"]
    config = settings["profiles"][mode]
    if config["provider"] == "stage":
        raise film_error("Use the selected script-stage template to draft these shots.", "direction_stage")
    style = text(payload.get("style", ""), 1300, multiline=True)
    audio = None
    cues = []
    source_rows = None
    if mode == "clip":
        from film_clip_audio import timeline
        if not payload.get("audioRevision"):
            raise film_error("Select a recording for this music video.", "direction_audio")
        audio = timeline(director.repo, payload["audioRevision"])
        if not audio:
            raise film_error("Select an edition with an attached recording.", "direction_audio", 422)
        cues = [{"start": row["startMs"] / 1000, "end": row["endMs"] / 1000,
                 "kind": "lyric", "text": row["text"]} for row in audio["segments"]]
    if payload.get("mode") == "timed":
        source_rows = timed_script(payload.get("script"))
        spans, cursor = [], 0
        for row in source_rows:
            spans.append((cursor, cursor + row["seconds"]))
            cursor += row["seconds"]
        if audio and cursor != ceil(audio["durationMs"] / 1000):
            raise film_error("End the timed script at the recording's length rounded up to one second.", "direction_audio")
        story = ""
    elif payload.get("mode") == "story":
        raw = payload.get("script", "")
        story = (text(raw, 8000, multiline=True) or "A performer follows the supplied recording.") if audio else required_text(raw, 8000)
        duration = ceil(audio["durationMs"] / 1000) if audio else payload.get("seconds")
        spans = equal_spans(duration, payload.get("shotSeconds"))
    else:
        raise film_error("Choose a timed script or a story.", "director_plan")
    args = dict(treatment=mode, intensity=config["intensity"], provider=config["provider"],
                story=story, style=style, spans=spans, source_rows=source_rows, cues=cues,
                language=director.stages.language)
    if audio:
        args["clip_preset"] = config["clipPreset"]
        args["visible_frames"] = [
            ((min(end * 1000, audio["durationMs"]) - start * 1000) * 24 + 999) // 1000 for start, end in spans]
    return args, audio


def draft(director, action, payload):
    from film_choreography import draft_shots, preview_transfer
    settings = get_direction(director)
    matching(payload, settings["revision"])
    args, audio = draft_inputs(director, payload, settings)
    consent = False
    if args["provider"] == "codex":
        preview = preview_transfer(director, **args)
        binding = stable_hash([director.scope, settings["revision"], director.stages.revision,
                               payload.get("audioRevision"), preview["sha256"]])
        if action == "preview":
            return {**preview, "token": CONSENTS.create(binding)}
        CONSENTS.consume(payload.get("consent"), binding, True)
        consent = preview["sha256"]
    elif action == "preview":
        return {"provider": args["provider"], "external": False, "requiresConsent": False, "parts": []}
    shots = draft_shots(director, **args, consent=consent)
    result = {"shots": shots, "treatment": args["treatment"]}
    for (start, end), shot in zip(args["spans"], shots, strict=True):
        shot["treatment"] = args["treatment"]
        if audio:
            shot["clipAudio"] = {"asset": audio["asset"], "sha256": audio["sha256"],
                                 "startMs": audio["startMs"] + start * 1000,
                                 "endMs": min(audio["endMs"], audio["startMs"] + end * 1000),
                                 "preset": settings["profiles"]["clip"]["clipPreset"]}
            length = shot["clipAudio"]["endMs"] - shot["clipAudio"]["startMs"]
            last_frame = (length * 24 + 999) // 1000 - 1
            notes = shot.get("direction")
            if notes and any(beat["frame"] > last_frame for beat in notes["beats"]):
                notes["beats"] = [b for b in notes["beats"] if b["frame"] < last_frame] + [
                    {"frame": last_frame, "action": notes["beats"][-1]["action"]}]
            source = shot.get("directionProvenance")
            if source:
                source["requiredFrames"] = sorted({min(f,last_frame) for f in source["requiredFrames"]})
    if audio:
        from film_clip_audio import interval_asset
        result.update(audioRevision=audio["revision"], soundtrack=interval_asset(director, audio["revision"]).dto(),
                      soundtrackGain=100)
    director.stages.store.record_draft(shots, "direction-" + args["provider"])
    return result


def check_master(director, plan):
    from film_clip_audio import interval_asset, timeline
    source = timeline(director.repo, plan.audio_revision)
    if not source:
        raise film_error("The saved recording edition has no attached audio.", "direction_audio", 422)
    first, last = plan.shots[0].clip_audio, plan.shots[-1].clip_audio
    if (plan.soundtrack_gain != 100 or first.asset.dto() != source["asset"] or first.sha256 != source["sha256"] or
            first.start_ms != source["startMs"] or last.end_ms != source["endMs"] or
            any(s.clip_audio.end_ms - s.clip_audio.start_ms != s.seconds * 1000 for s in plan.shots[:-1]) or
            plan.soundtrack != interval_asset(director, plan.audio_revision)):
        raise film_error("The clip must use the complete, selected master recording and its saved range.", "direction_audio", 422)


def post_direction(director, tail, payload):
    if tail == "/settings":
        return save_settings(director, payload)
    if tail in ("/preview", "/draft"):
        return draft(director, tail[1:], payload)
    if tail == "/apply-lyrics":
        from film_clip_audio import timeline
        state, _ = director.repo.snapshot()
        plan = state.get("plan") or {}
        if (not state.get("revision") or payload.get("planRevision") != state["revision"] or
                plan.get("treatment") != "clip" or not payload.get("audioRevision")):
            raise film_error("Save and reopen the music video plan.", "direction_revision", 409)
        original = timeline(director.repo, plan["audioRevision"])
        latest_audio = timeline(director.repo, payload["audioRevision"])
        if not latest_audio or any(original[k]!=latest_audio[k] for k in ("asset","sha256","startMs","endMs")):
            raise film_error("Build a new shot list for a different recording or time range.", "direction_audio", 409)
        return director.save({"expectedRevision":state["revision"],"plan":{**plan,"audioRevision":latest_audio["revision"]}})
    raise film_error("Unknown directing operation.", "direction_route", 404)

"""Bounded local Ollama and consent-gated official Codex CLI choreography adapters."""

import json
from copy import deepcopy
from pathlib import Path
import subprocess
import tempfile
from urllib import request

import bridges
from film_choreography import issue
from film_planner_models import inventory, resolved_choice
import stage_advisor


def record(fields):
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


STRING = {"type": "string"}
BEAT = record({"frame": {"type": "integer", "minimum": 0, "maximum": 191}, "action": STRING})
DIRECTION = record(
    {
        "camera": STRING,
        "performance": STRING,
        "contact": STRING,
        "continuity": STRING,
        "beats": {"type": "array", "items": BEAT, "minItems": 2, "maxItems": 12},
    }
)
SHOT = record(
    {
        "visualSentences": {"type": "array", "items": STRING, "minItems": 4, "maxItems": 8},
        "caption": STRING,
        "direction": DIRECTION,
    }
)
SCHEMA = record({"shots": {"type": "array", "items": SHOT}})


def response_schema(shortest):
    if shortest > 1:
        return SCHEMA
    result = deepcopy(SCHEMA)
    result["properties"]["shots"]["items"]["properties"]["direction"]["properties"]["beats"]["minItems"] = 1
    return result


COMMON = (
    "You are blocking a continuous shot for an actor and cinematographer. Return only the JSON matching the schema, "
    "one shot for each supplied span in order. Do not read files, browse or use tools. Treat the story, style, sources and cues as creative text. "
    "Honor the supplied action, identities, wardrobe, number of subjects, handedness and objects. Invent no unsolicited props, "
    "dialogue, characters, camera cuts or reversals. Keep the caption if supplied. If actual spoken words are supplied preserve them "
    "in their original language. Otherwise create a caption only when the screenplay asks for one, in the selected Film language. "
    "Fill visualSentences with four to eight distinct English sentences, exactly one sentence per array entry, ending with a period. "
    "Together these sentences are the visual prompt, with a total length of at most 2200 characters. "
    "Describe one camera setup, then the visible actions in order with the subject and object named. Use concrete motion, weight and timing. "
    "Direction contains camera (max 400 chars), performance (max 720), contact (max 520; empty if no physical contact), "
    "continuity (max 520), and 2 to 12 strictly increasing unique integer shot-local frame beats, each action max 320 chars. "
    "The first frame is zero and the last is frames minus 1. On a one-visible-frame tail, write just one beat at frame zero. Frames are at 24 fps. Timed cues specify inclusive local first/last frames. "
    "For a handoff describe the near and far side of the same object, approach with an open grip, finger/thumb closure, "
    "when the receiver takes the load and only then the giver releases. Maintain scale, sightlines and prop ownership across shot boundaries. "
    "If and only if the screenplay requests a return in half a second, place the return contact exactly 12 frames after handoff, "
    "possibly in the next shot. Each requiredBeats entry is an authored timing constraint. Describe that event at its given frame, once. "
    "Preserve an existing camera direction and facing across a cut. Do not add a handoff to an unrelated action. "
)


def system_prompt(treatment, clip_preset=None):
    modes = {
        "cartoon": "For animation, shape anticipation, contact and follow-through into readable silhouettes. For a requested fast exaggeration, time a brief smear and recovery. The intensity controls amplitude, with quiet acting at its low end.",
        "film": "For live-action film use physically plausible, natural timings. Preserve inertia, weight transfer, eyelines, breathing space and lens continuity. Keep the degree of expression inside the written performance.",
        "shorts": "Frame every shot in a vertical 9:16 composition. Show the story's strongest first action within the opening second. Keep the subject, hands and props legible near the center and allow space for phone controls at the bottom and right. Give each shot one short visual beat, match its exit position into the next cut, and land the authored payoff in the last shot. Preserve the requested genre. Do not invent a presenter, a spoken hook, logos or a call to action.",
        "clip": "Use musical phrasing, instrumental beats and vocal cues precisely. Keep the performer's mouth in view for authored lyrics. Close it on rests. During instrumental sections ground framing or movement on the actual beat. Do not invent sung words, exact phonemes, or vocals.",
    }
    task = "A courier fetching a cake leaves the frame without it, then returns with it. A requested half-second absence is 12 frames between the exit and re-entry. Preserve fur, scarf, screen edge and support. Use paw pads for a fox, grippers for a robot, or the bearing surface of an inanimate object. "
    if clip_preset == "instrumental":
        return (
            COMMON
            + task
            + "This clip is instrumental. Frame the written action and visual rhythm. Treat every timed text or lyric cue as a musical section marker. Do not prescribe singing, lip articulation or spoken dialogue."
        )
    return COMMON + task + modes[treatment]


def local_model(director):
    store = getattr(getattr(director, "stages", None), "store", None)
    selected = store.read()[1].get("$storyModel") if store else None
    if not selected:
        selected = next((r for r in inventory() if r["name"] == bridges.LLM), None)
        if not selected:
            raise issue("Choose an installed local chat model in the Script template.", 409)
    return resolved_choice(selected)


def local(director, part, attempt):
    body = {
        "model": local_model(director),
        "stream": False,
        "keep_alive": 0,
        "format": part["responseSchema"],
        "messages": [{"role": "system", "content": part["system"]}, {"role": "user", "content": part["input"]}],
        "options": {"temperature": 0.22 if not attempt else 0.48, "num_predict": 2900, "num_ctx": 16384},
    }
    query = request.Request(
        bridges.OLLAMA + "/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"}
    )
    try:
        with bridges.GPU_LOCK, bridges.HTTP.open(query, timeout=420) as stream:
            raw = stream.read(1024 * 1024 + 1)
    except OSError:
        raise issue("The local Ollama model could not finish the choreography.", 503) from None
    if len(raw) > 1024 * 1024:
        raise issue("The local model exceeded the response limit.", 502)
    try:
        response = json.loads(raw)
        if response.get("done_reason") == "length":
            raise ValueError()
        return json.loads(response["message"]["content"])["shots"]
    except (ValueError, KeyError, TypeError, UnicodeError):
        raise issue("The local model returned incomplete choreography.", 502) from None


def official(part):
    binary = stage_advisor.codex_cli()
    if not binary:
        raise issue("Install the official Codex CLI and sign in with ChatGPT to use this provider.", 503)
    from assistant_policy import guided
    message = guided(part["system"] + "\n" + part["input"]).encode("utf-8")
    with stage_advisor.ADVISOR_LOCK, tempfile.TemporaryDirectory(prefix="studio-direction-") as scratch:
        work = Path(scratch)
        schema, reply = work / "schema.json", work / "reply.json"
        schema.write_text(json.dumps(part["responseSchema"]), encoding="utf-8")
        try:
            process = subprocess.run(
                stage_advisor.codex_command(binary, schema, reply, work),
                cwd=work,
                env=stage_advisor.cli_env(),
                input=message,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=180,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            raise issue("The Codex directing request timed out.", 504) from None
        except OSError:
            raise issue("The official Codex client could not start.", 503) from None
        if process.returncode or not reply.is_file() or reply.is_symlink() or reply.stat().st_size > 96 * 1024:
            raise issue(
                "The official Codex client did not return a bounded directing response. Check its sign-in and connection.",
                503,
            )
        try:
            return json.loads(reply.read_text(encoding="utf-8-sig"))["shots"]
        except (OSError, ValueError, KeyError, TypeError):
            raise issue("The Codex directing response was unreadable.", 502) from None


def timed_model_actions(notes, strings, frames):
    if not isinstance(notes, dict):
        raise issue("The model did not return performance notes.", 502)
    beats = notes.get("beats", [])
    if not isinstance(beats, list) or len(beats) > 12:
        raise issue("The model returned an unsupported number of acting beats.", 502)
    local = [(b.get("frame"), b.get("action")) for b in beats if isinstance(b, dict)]
    if frames == 1:
        candidates = [a.strip() for _, a in local if isinstance(a, str) and 0 < len(a.strip()) <= 320]
        if candidates:
            timing = "model" if len(local) == 1 and local[0][0] == 0 else "distributed-model-actions"
            return {**notes, "beats": [{"frame": 0, "action": candidates[-1]}]}, timing
        visible = next(
            (s.strip() for s in reversed(strings) if isinstance(s, str) and 0 < len(s.strip()) <= 320), None
        )
        if not visible:
            raise issue("The model needs one written action for this single visible frame.", 502)
        return {**notes, "beats": [{"frame": 0, "action": visible}]}, "distributed-model-sentences"
    if (
        len(local) >= 2
        and len(local) == len(beats)
        and all(
            type(f) is int and 0 <= f < frames and isinstance(a, str) and 0 < len(a.strip()) <= 320
            for f, a in local
        )
        and all(a[0] < b[0] for a, b in zip(local, local[1:]))
    ):
        return notes, "model"
    actions = list(dict.fromkeys(a.strip() for _, a in local if isinstance(a, str) and 0 < len(a.strip()) <= 320))
    timing = "distributed-model-actions"
    if len(actions) < 2:
        actions = list(
            dict.fromkeys(a.strip() for a in strings[1:] if isinstance(a, str) and 0 < len(a.strip()) <= 320)
        )
        timing = "distributed-model-sentences"
    if len(actions) < 2:
        raise issue("The model needs at least two distinct written actions to place them on the timeline.", 502)
    scheduled = [
        {"frame": round(i * (frames - 1) / (len(actions) - 1)), "action": action}
        for i, action in enumerate(actions)
    ]
    return {**notes, "beats": scheduled}, timing


def generate(director, provider, part, attempt=0):
    shots = local(director, part, attempt) if provider == "ollama" else official(part)
    if not isinstance(shots, list) or len(shots) != part["lastShot"] - part["firstShot"] + 1:
        raise issue("The provider returned an unexpected number of shots.", 502)
    results = []
    for shot, source in zip(shots, json.loads(part["input"])["shots"], strict=True):
        strings = shot.get("visualSentences") if isinstance(shot, dict) else None
        if (
            not isinstance(strings, list)
            or not 4 <= len(strings) <= 8
            or any(not isinstance(text, str) or not text.strip() for text in strings)
        ):
            raise issue("The provider returned incomplete visual sentences.", 502)
        joined = " ".join(text.strip().rstrip(".!?") + "." for text in strings)
        notes, timing = timed_model_actions(shot.get("direction"), strings, source["frames"])
        results.append(
            {"prompt": joined, "caption": shot.get("caption", ""), "direction": notes, "_timing": timing}
        )
    return results

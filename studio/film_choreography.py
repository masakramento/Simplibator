"""Reviewable choreography for Film Director. All frames are local to the 24 fps shot."""

from dataclasses import dataclass
import hmac
import json
import math
import re
import unicodedata
from uuid import uuid4

from director_core import FPS, MAX_SECONDS, MAX_SHOTS, MAX_SHOT_SECONDS, stable_hash
from film_core import film_error
from film_direction_values import SHORTS_MAX_SECONDS, TREATMENTS
from film_languages import language as film_language
from project_core import WorkspaceError


PROVIDERS = ("builtin", "ollama", "codex")
LEVELS = {"subtle": 20, "balanced": 50, "exaggerated": 85}
LIMITS = {"camera": 400, "performance": 720, "contact": 520, "continuity": 520}
CUE_KINDS = ("beat", "lyric", "phrase", "rest")
MAX_BEATS = 12


def issue(message, status=422):
    return film_error(message, "film_choreography", status)


def plain(raw, size, *, optional=False):
    if not isinstance(raw, str) or len(raw) > size or (not optional and not raw.strip()):
        raise issue("A directing field is missing or exceeds its text limit.")
    if any(ord(c) < 32 and c not in "\t\n\r" for c in raw):
        raise issue("Remove control characters from the directing text.")
    return raw.strip()


@dataclass(frozen=True)
class Brief:
    treatment: str
    intensity: int
    provider: str
    story: str
    style: str
    language: str
    rows: tuple
    cues: tuple
    clip_preset: str | None


def prepare(
    treatment,
    intensity,
    provider,
    story,
    style,
    spans,
    source_rows=None,
    cues=None,
    language="auto",
    clip_preset=None,
    visible_frames=None,
):
    if clip_preset is not None and (treatment != "clip" or clip_preset not in ("performance", "instrumental")):
        raise issue("Choose a supported music-video performance preset.")
    if treatment not in TREATMENTS or provider not in PROVIDERS:
        raise issue("Choose a supported Film treatment and choreography provider.")
    if isinstance(intensity, str):
        intensity = LEVELS.get(intensity)
    if type(intensity) is not int or not 0 <= intensity <= 100:
        raise issue("Choose a performance intensity from 0 to 100.")
    story = plain(story, 8000, optional=True)
    style = plain(style, 1300, optional=True)
    target_language = "auto" if language == "auto" else film_language(language)["id"]
    if not isinstance(spans, (tuple, list)) or not 1 <= len(spans) <= MAX_SHOTS:
        raise issue("Choose 1 to 144 contiguous shots.")
    if visible_frames is not None and (not isinstance(visible_frames, list) or len(visible_frames) != len(spans)):
        raise issue("Provide the visible frame count for every shot.")
    if source_rows is not None and (not isinstance(source_rows, list) or len(source_rows) != len(spans)):
        raise issue("Provide one written source row per shot.")
    rows = []
    seen = set()
    cursor = 0
    for i, span in enumerate(spans):
        if not isinstance(span, (list, tuple)) or len(span) != 2 or not all(type(x) is int for x in span):
            raise issue("Shot spans use whole-second start and end times.")
        start, end = span
        if start != cursor or not 1 <= end - start <= MAX_SHOT_SECONDS or end > MAX_SECONDS:
            raise issue("Use contiguous 1 to 8 second shots within a ten minute Film.")
        if treatment == "shorts" and end > SHORTS_MAX_SECONDS:
            raise issue("A Short can run for up to 180 seconds.")
        count = visible_frames[i] if visible_frames is not None else (end - start) * FPS
        if type(count) is not int or not 1 <= count <= (end - start) * FPS:
            raise issue("Each shot requires at least one visible frame within its native span.")
        row = source_rows[i] if source_rows is not None else {}
        if not isinstance(row, dict):
            raise issue("A source shot must contain text.")
        key = row.get("id")
        if key is not None:
            if not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{32}", key) or key in seen:
                raise issue("Each source shot needs a distinct Studio shot ID.")
            seen.add(key)
        prompt = plain(row.get("prompt", ""), 2200, optional=True)
        if not story and not prompt:
            raise issue("Write the Film story or an action for each shot.")
        rows.append(
            {
                "id": key,
                "index": i,
                "start": start,
                "end": end,
                "frames": count,
                "source": prompt,
                "caption": plain(row.get("caption", ""), 280, optional=True),
            }
        )
        cursor = end
    cues = [] if cues is None else cues
    if not isinstance(cues, list) or len(cues) > 1200:
        raise issue("Use up to 1200 timed cues.")
    timed = []
    for cue in cues:
        if not isinstance(cue, dict) or cue.get("kind") not in CUE_KINDS:
            raise issue("Choose a beat, lyric, phrase or rest cue.")
        start, end = cue.get("start"), cue.get("end")
        if (
            not all(type(x) in (float, int) and math.isfinite(x) for x in (start, end))
            or not 0 <= start < end <= cursor
        ):
            raise issue("Audio cues must fall within the Film timeline.")
        first = min(round(start * FPS), cursor * FPS - 1)
        last = max(first + 1, min(round(end * FPS), cursor * FPS))
        timed.append(
            {
                "startFrame": first,
                "endFrame": last,
                "kind": cue["kind"],
                "text": plain(cue.get("text", ""), 280, optional=True),
            }
        )
    return Brief(
        treatment,
        intensity,
        provider,
        story,
        style,
        target_language,
        tuple(rows),
        tuple(sorted(timed, key=lambda c: (c["startFrame"], c["endFrame"]))),
        clip_preset,
    )


def shot_cues(brief, row):
    a = row["start"] * FPS
    b = a + row["frames"]
    return [
        {
            "first": max(a, c["startFrame"]) - a,
            "last": min(b, c["endFrame"]) - a - 1,
            "kind": c["kind"],
            "text": c["text"],
        }
        for c in brief.cues
        if c["startFrame"] < b and c["endFrame"] > a
    ]


def direction(value, frame_count):
    if not isinstance(value, dict):
        raise issue("Each shot requires camera, performance, contact, beats and continuity.")
    result = {key: plain(value.get(key, ""), limit, optional=(key == "contact")) for key, limit in LIMITS.items()}
    beats = value.get("beats")
    if not isinstance(beats, list) or not min(2, frame_count) <= len(beats) <= min(MAX_BEATS, frame_count):
        raise issue(
            "Place one action on the only visible frame."
            if frame_count == 1
            else "Place two to twelve ordered action beats in each shot."
        )
    clean = []
    for item in beats:
        if not isinstance(item, dict):
            raise issue("An acting beat needs a frame and action.")
        frame = item.get("frame")
        if type(frame) is not int or not 0 <= frame < frame_count or (clean and frame <= clean[-1]["frame"]):
            raise issue("Beat frames must increase within the shot.")
        clean.append({"frame": frame, "action": plain(item.get("action"), 320)})
    return {**result, "beats": clean}


def sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]


def english_text(source):
    if any(c.isalpha() and "LATIN" not in unicodedata.name(c, "") for c in source):
        return False
    words = set(re.findall(r"[a-z]+", source.lower()))
    return bool(
        words.intersection(
            {
                "the",
                "this",
                "with",
                "from",
                "toward",
                "into",
                "near",
                "through",
                "one",
                "two",
                "while",
                "and",
                "her",
                "his",
                "their",
                "your",
                "keep",
                "camera",
                "hold",
                "move",
                "turn",
                "look",
                "walk",
                "jump",
                "walks",
                "jumps",
                "runs",
                "dances",
                "waves",
                "opens",
                "closes",
                "blinks",
                "smiles",
                "spins",
                "moves",
                "blue",
                "green",
                "yellow",
                "red",
                "bright",
                "soft",
                "animation",
                "lighting",
                "natural",
            }
        )
    )


def checked_output(rows, outputs):
    if not isinstance(outputs, list) or len(outputs) != len(rows):
        raise issue("The provider did not return one choreography for each requested shot.", 502)
    results = []
    for row, candidate in zip(rows, outputs, strict=True):
        if not isinstance(candidate, dict):
            raise issue("The provider returned an unreadable shot.", 502)
        prompt = plain(candidate.get("prompt"), 2200)
        if not 4 <= len(sentences(prompt)) <= 8 or not english_text(prompt):
            raise issue("Each visual prompt needs four to eight English directing sentences.", 502)
        cap = plain(candidate.get("caption", ""), 280, optional=True)
        seconds = row["end"] - row["start"]
        results.append(
            {
                "id": row["id"] or uuid4().hex,
                "seconds": seconds,
                "prompt": prompt,
                "caption": row["caption"] or cap,
                "direction": direction(candidate.get("direction"), row["frames"]),
            }
        )
    return results


def portrait_direction(shot):
    """Preserve the model's shot and make the plan's fixed phone framing legible in the editor."""
    notes = shot["direction"]
    portrait = r"\bportrait\b|\bvertical\s+(?:frame|composition|shot|format)\b|\b9\s*:\s*16\b"
    for target, key in ((notes, "camera"), (shot, "prompt")):
        phrase = re.sub(r"\b16\s*:\s*9\b", "9:16", target[key])
        phrase = re.sub(r"\b(?:landscape|horizontal)(?=\s+(?:framing|composition|orientation|format)\b)",
                        "vertical", phrase, flags=re.I)
        target[key] = phrase
    if not re.search(portrait, notes["camera"], re.I):
        framing = "Use a vertical 9:16 frame with room at the lower and right edges. "
        if len(framing + notes["camera"]) <= LIMITS["camera"]:
            notes["camera"] = framing + notes["camera"]
    if not re.search(portrait, shot["prompt"], re.I):
        prefix = "In a vertical 9:16 composition — "
        if len(prefix + shot["prompt"]) <= 2200:
            shot["prompt"] = prefix + shot["prompt"]
    if not any(re.search(portrait, part, re.I) for part in (notes["camera"], shot["prompt"])):
        raise issue("Leave room in the shot prompt or camera directions for the Short's portrait framing.", 502)


def plan_transfer(brief):
    from film_choreography_models import response_schema, system_prompt
    from film_blocking_templates import constraints

    required = constraints(brief)
    schema = response_schema(min(r["frames"] for r in brief.rows))
    chunks = []
    for off in range(0, len(brief.rows), 3):
        selected = brief.rows[off : off + 3]
        shots = [
            {
                "shot": r["index"] + 1,
                "startSeconds": r["start"],
                "frames": r["frames"],
                "visibleFrames": r["frames"],
                "nativeFrames": (r["end"] - r["start"]) * FPS,
                "source": r["source"],
                "caption": r["caption"],
                "cues": shot_cues(brief, r),
                "requiredBeats": required.get(r["index"], []),
            }
            for r in selected
        ]
        payload = {
            "treatment": brief.treatment,
            "intensity": brief.intensity,
            "language": brief.language,
            "clipPreset": brief.clip_preset,
            "story": brief.story,
            "style": brief.style,
            "fps": FPS,
            "shots": shots,
        }
        source = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if len(source) > 30000:
            raise issue("This group has too much cue text. Shorten or group its cues before drafting.")
        chunks.append(
            {
                "firstShot": off + 1,
                "lastShot": off + len(shots),
                "system": system_prompt(brief.treatment, brief.clip_preset),
                "input": source,
                "responseSchema": schema,
            }
        )
    public = {
        "provider": brief.provider,
        "external": brief.provider == "codex",
        "requiresConsent": brief.provider == "codex",
        "parts": chunks,
        "responseSchema": schema,
    }
    return {**public, "sha256": stable_hash(public)}


def preview_transfer(
    director,
    *,
    treatment,
    intensity,
    provider,
    story,
    style,
    spans,
    source_rows=None,
    cues=None,
    language="auto",
    clip_preset=None,
    visible_frames=None,
):
    brief = prepare(
        treatment,
        intensity,
        provider,
        story,
        style,
        spans,
        source_rows,
        cues,
        language,
        clip_preset,
        visible_frames,
    )
    return plan_transfer(brief)


def draft_shots(
    director,
    *,
    treatment,
    intensity,
    provider,
    story,
    style,
    spans,
    source_rows=None,
    cues=None,
    language="auto",
    clip_preset=None,
    visible_frames=None,
    consent=False,
):
    brief = prepare(
        treatment,
        intensity,
        provider,
        story,
        style,
        spans,
        source_rows,
        cues,
        language,
        clip_preset,
        visible_frames,
    )
    from film_blocking_actions import honor_contact, honor_instrumental, check_fetch_blocking

    if provider == "builtin":
        from film_blocking_templates import draft

        rows = checked_output(brief.rows, draft(brief))
        from film_blocking_templates import constraints

        locks = constraints(brief)
        for i, row in enumerate(rows):
            row["directionProvenance"] = {
                "provider": "builtin",
                "timing": "authored",
                "requiredFrames": [p["frame"] for p in locks.get(i, [])],
            }
            honor_contact(brief, brief.rows[i], row)
            honor_instrumental(brief, brief.rows[i], row)
        return rows
    transfer = plan_transfer(brief)
    if provider == "codex" and not (
        isinstance(consent, str)
        and re.fullmatch(r"[0-9a-f]{64}", consent)
        and hmac.compare_digest(consent, transfer["sha256"])
    ):
        raise issue("Approve the exact screenplay and directing text shown before sending it to Codex.", 403)
    from film_choreography_models import generate
    from film_blocking_templates import apply_constraints

    results = []
    for part in transfer["parts"]:
        group = brief.rows[part["firstShot"] - 1 : part["lastShot"]]
        for attempt in range(2 if provider == "ollama" else 1):
            try:
                raw = generate(director, provider, part, attempt)
                checked = checked_output(group, raw)
                for shot, submitted, source in zip(checked, json.loads(part["input"])["shots"], raw, strict=True):
                    shot["directionProvenance"] = {
                        "provider": provider,
                        "timing": source.get("_timing", "model"),
                        "requiredFrames": [p["frame"] for p in submitted["requiredBeats"]],
                    }
                    apply_constraints(shot, submitted["requiredBeats"])
                    row = brief.rows[submitted["shot"] - 1]
                    check_fetch_blocking(brief, row, shot, submitted["requiredBeats"])
                    honor_contact(brief, row, shot)
                    honor_instrumental(brief, row, shot)
                    if brief.treatment == "shorts":
                        portrait_direction(shot)
                break
            except WorkspaceError as err:
                if (
                    attempt
                    or provider != "ollama"
                    or err.code != "film_choreography"
                    or err.status not in (422, 502)
                ):
                    raise
        results.extend(checked)
    return results

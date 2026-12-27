"""Timed shot values and deterministic dependencies for the local film director."""
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import re
from typing import Protocol
from uuid import uuid4

from film_core import Cut, Scene, Soundtrack, film_error, identifier, integer
from project_core import text
from film_direction_values import ClipAudio, Direction, DirectionSource, SHORTS_MAX_SECONDS, treatment

FPS = 24
MAX_SHOTS = 144
MAX_SECONDS = 600
MIN_SHOT_SECONDS = 1
MAX_SHOT_SECONDS = 8
SPAN = re.compile(r"^\s*(\d{1,4}(?::[0-5]\d)?)\s*[-–—]\s*(\d{1,4}(?::[0-5]\d)?)\s*\|\s*(.+?)\s*$")
PROFILE = "ltx25-director-576-v1"


class StoryPlanner(Protocol):
    def draft(self, story: str, spans: list[tuple[int, int]]) -> list[dict]: ...


def stable_hash(value):
    binary = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(binary.encode("utf-8")).hexdigest()


def required_text(value, size):
    value = text(value, size, multiline=True)
    if not value:
        raise film_error("Add a prompt for every shot.", "director_prompt")
    return value


def absolute_seconds(value):
    parts = value.split(":")
    return int(parts[0]) * 60 + int(parts[1]) if len(parts) == 2 else int(parts[0])


def timed_script(value):
    shots, cursor = [], 0
    for index, line in enumerate(required_text(value, 200_000).splitlines(), 1):
        if not line.strip():
            continue
        match = SPAN.fullmatch(line)
        if not match:
            raise film_error(f"Line {index}: use 00:00-00:05 | action prompt.", "director_timeline")
        start, end = map(absolute_seconds, match.groups()[:2])
        if start != cursor or not MIN_SHOT_SECONDS <= end - start <= MAX_SHOT_SECONDS:
            raise film_error(f"Line {index}: start at the prior end and use 1 to 8 seconds.", "director_timeline")
        shots.append({"id": uuid4().hex, "seconds": end - start, "prompt": match[3]})
        cursor = end
    if not shots or len(shots) > MAX_SHOTS or cursor > MAX_SECONDS:
        raise film_error("Use up to 144 shots and 600 seconds.", "director_timeline")
    return shots


def equal_spans(seconds, chunk):
    seconds = integer(seconds, 1, MAX_SECONDS, "Choose a film from 1 to 600 seconds.")
    chunk = integer(chunk, MIN_SHOT_SECONDS, MAX_SHOT_SECONDS, "Choose shots from 1 to 8 seconds.")
    spans = [(start, min(seconds, start + chunk)) for start in range(0, seconds, chunk)]
    if len(spans) > MAX_SHOTS:
        raise film_error("Use longer shots to stay within 144 shots.", "director_timeline")
    return spans


@dataclass(frozen=True)
class LocalFrame:
    path: Path
    sha256: str


@dataclass(frozen=True)
class MediaRef:
    asset: str
    revision: str

    def dto(self):
        return {"asset": self.asset, "revision": self.revision}

    @classmethod
    def parse(cls, raw):
        if raw is None:
            return None
        if not isinstance(raw, dict) or raw.keys() != {"asset", "revision"}:
            raise film_error("Select a saved project media revision.", "director_reference")
        return cls(identifier(raw["asset"], "Invalid media ID."), identifier(raw["revision"], "Invalid media revision."))


@dataclass(frozen=True)
class CharacterAdapter:
    id: str
    character: str
    sha256: str
    strength: float

    def dto(self):
        return {"id": self.id, "characterId": self.character, "sha256": self.sha256, "strength": self.strength}

    @classmethod
    def parse(cls, value):
        if value is None:
            return None
        if not isinstance(value, dict) or value.keys() != {"id", "characterId", "sha256", "strength"}:
            raise film_error("Use a trained character adapter from this Film.", "film_shot_adapter", 422)
        strength = value["strength"]
        if type(strength) not in (int, float) or not math.isfinite(strength) or not 0.05 <= strength <= 2:
            raise film_error("Choose an adapter strength from 0.05 to 2.00.", "film_shot_adapter", 422)
        if not isinstance(value["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", value["sha256"]):
            raise film_error("The character adapter digest is invalid.", "film_shot_adapter", 422)
        return cls(identifier(value["id"], "Select an adapter."), identifier(value["characterId"], "Select a character."),
                   value["sha256"], float(strength))


@dataclass(frozen=True)
class Shot:
    id: str
    seconds: int
    prompt: str
    caption: str = ""
    first: MediaRef | None = None
    last: MediaRef | None = None
    seed: int | None = None
    workflow: str | None = None
    secondary_seed: int | None = None
    prompt_override: tuple[str, str] | None = None
    adapter: CharacterAdapter | None = None
    treatment: str | None = None
    direction: Direction | None = None
    clip_audio: ClipAudio | None = None
    direction_source: DirectionSource | None = None

    @property
    def frames(self):
        return self.seconds * FPS

    @property
    def play_frames(self):
        return self.clip_audio.play_frames if self.clip_audio else self.frames

    def action_text(self):
        notes=self.direction.prompt() if self.direction else ""
        return self.prompt+"\n"+notes if notes else self.prompt

    def prompt_key(self,style,action=None):
        fields=[style,self.prompt if action is None else action,self.seconds]
        if self.treatment or self.direction:
            fields.extend([self.treatment,self.direction.dto() if self.direction else None])
        return stable_hash(fields)

    def key(self, style):
        fields = [PROFILE, style, self.seconds, self.prompt, self.first.dto() if self.first else None,
                  self.last.dto() if self.last else None, self.seed]
        if self.secondary_seed is not None or self.bound_prompt(style) is not None:
            fields.extend([self.secondary_seed, self.bound_prompt(style)])
        if self.adapter:
            fields.append(["ltx25-character", self.adapter.dto()])
        if self.treatment or self.direction or self.clip_audio:
            fields.append([self.treatment,self.direction.dto() if self.direction else None,
                           self.clip_audio.dto() if self.clip_audio else None])
        if self.clip_audio:
            fields.append("master-audio-frame-zero-v1")
        return stable_hash(fields)

    def bound_prompt(self, style):
        if self.prompt_override and self.prompt_override[0] == self.prompt_key(style):
            return self.prompt_override[1]
        return None

    def dto(self):
        return {"id": self.id, "seconds": self.seconds, "prompt": self.prompt, "caption": self.caption,
                "first": self.first.dto() if self.first else None, "last": self.last.dto() if self.last else None,
                "seed": self.seed, **({"workflow": self.workflow} if self.workflow else {}),
                **({"secondarySeed": self.secondary_seed} if self.secondary_seed is not None else {}),
                **({"characterAdapter": self.adapter.dto()} if self.adapter else {}),
                **({"treatment":self.treatment} if self.treatment else {}),
                **({"direction":self.direction.dto()} if self.direction else {}),
                **({"directionProvenance":self.direction_source.dto()} if self.direction_source else {}),
                **({"clipAudio":self.clip_audio.dto()} if self.clip_audio else {}),
                **({"promptOverride": list(self.prompt_override)} if self.prompt_override else {})}

    @classmethod
    def parse(cls, raw):
        if not isinstance(raw, dict) or raw.keys() - {"id", "seconds", "prompt", "caption", "first", "last", "seed",
                                                      "workflow", "secondarySeed", "promptOverride", "characterAdapter",
                                                      "treatment","direction","clipAudio","directionProvenance"}:
            raise film_error("A shot is invalid.", "director_shot")
        seed = raw.get("seed")
        if seed is not None:
            integer(seed, 0, (1 << 48) - 1, "The seed must be a nonnegative integer up to 48 bits.")
        secondary = raw.get("secondarySeed")
        if secondary is not None:
            integer(secondary, 0, (1 << 48) - 1, "The second sampler seed must fit in 48 bits.")
        override = raw.get("promptOverride")
        if override is not None:
            if not isinstance(override, list) or len(override) != 2 or not isinstance(override[0], str) or not re.fullmatch(r"[0-9a-f]{64}", override[0]):
                raise film_error("Invalid native prompt binding.")
            override = (override[0], required_text(override[1], 12000))
        seconds=integer(raw.get("seconds"),MIN_SHOT_SECONDS,MAX_SHOT_SECONDS,"Shots must be 1 to 8 seconds long.")
        mode=treatment(raw.get("treatment"))
        audio=ClipAudio.parse(raw.get("clipAudio"),seconds)
        if (mode=="clip")!=bool(audio):
            raise film_error("Each music video shot needs its own interval of the source recording.","direction_audio")
        return cls(
            identifier(raw.get("id"), "The shot ID is invalid."),
            seconds,
            required_text(raw.get("prompt"), 2200), text(raw.get("caption", ""), 280, multiline=True),
            MediaRef.parse(raw.get("first")), MediaRef.parse(raw.get("last")), seed,
            identifier(raw["workflow"], "Invalid workflow revision.") if raw.get("workflow") is not None else None,
            secondary, override, CharacterAdapter.parse(raw.get("characterAdapter")),
            mode,Direction.parse(raw.get("direction"),audio.play_frames if audio else seconds*FPS),audio,
            DirectionSource.parse(raw.get("directionProvenance"),audio.play_frames if audio else seconds*FPS),
        )


@dataclass(frozen=True)
class Plan:
    title: str
    style: str
    shots: tuple[Shot, ...]
    soundtrack: MediaRef | None = None
    soundtrack_gain: int = 50
    treatment: str | None = None
    audio_revision: str | None = None

    @property
    def frames(self):
        return sum(shot.play_frames for shot in self.shots)

    def dto(self):
        return {"title": self.title, "style": self.style, "shots": [shot.dto() for shot in self.shots],
                "soundtrack": self.soundtrack.dto() if self.soundtrack else None, "soundtrackGain": self.soundtrack_gain,
                **({"treatment":self.treatment} if self.treatment else {}),
                **({"audioRevision":self.audio_revision} if self.audio_revision else {})}

    @classmethod
    def parse(cls, raw):
        if not isinstance(raw, dict) or raw.keys() - {"title", "style", "shots", "soundtrack", "soundtrackGain","treatment","audioRevision"}:
            raise film_error("A director plan is invalid.", "director_plan")
        if not isinstance(raw.get("shots"), list) or not 1 <= len(raw["shots"]) <= MAX_SHOTS:
            raise film_error("Add 1 to 144 shots.", "director_timeline")
        plan = cls(text(raw.get("title"), 100), text(raw.get("style", ""), 1300, multiline=True),
                   tuple(Shot.parse(shot) for shot in raw["shots"]), MediaRef.parse(raw.get("soundtrack")),
                   integer(raw.get("soundtrackGain", 50), 0, 100, "Set soundtrack volume from 0 to 100."),
                   treatment(raw.get("treatment")),identifier(raw["audioRevision"],"Choose a fixed clip audio revision.") if raw.get("audioRevision") else None)
        if any(shot.treatment!=plan.treatment for shot in plan.shots):
            raise film_error("Use the selected production mode for every shot in this plan.","director_treatment")
        if plan.treatment=="clip":
            clips=[shot.clip_audio for shot in plan.shots]
            if (not plan.soundtrack or not plan.audio_revision or any(
                    a.asset!=b.asset or a.sha256!=b.sha256 or a.end_ms!=b.start_ms for a,b in zip(clips,clips[1:]))):
                raise film_error("Build the clip from a contiguous interval of one verified recording.","direction_audio")
        elif plan.audio_revision:
            raise film_error("An audio master revision belongs to a music video.","direction_audio")
        if len({shot.id for shot in plan.shots}) != len(plan.shots) or plan.frames > MAX_SECONDS * FPS:
            raise film_error("Use unique shots and a film of up to 600 seconds.", "director_timeline")
        if plan.treatment == "shorts" and plan.frames > SHORTS_MAX_SECONDS * FPS:
            raise film_error("A Short can run for up to 180 seconds.", "shorts_duration", 422)
        if plan.treatment!="clip" and plan.shots[0].last and not plan.shots[0].first:
            raise film_error("Choose a first frame as well as a last frame for the opening shot.", "director_reference")
        return plan

    def cut(self, takes):
        first = 0 if self.treatment == "clip" else 1
        scenes = tuple(Scene(shot.id, takes[shot.id]["id"], first, shot.play_frames + first, "",
                             "" if self.treatment == "clip" else shot.caption)
                       for shot in self.shots)
        track = Soundtrack(self.soundtrack.asset, 0, 0, self.soundtrack_gain) if self.soundtrack else None
        if self.treatment == "shorts":
            return Cut(scenes=scenes, audio=track, ratio="9:16", caption_bottom=205)
        return Cut(scenes=scenes, audio=track)


def shot_status(plan, takes, accepted, signature=Shot.key):
    result, previous, prior_status, cursor = [], None, None, 0
    for shot in plan.shots:
        take = takes.get(shot.id)
        start = take.get("start") if take else None
        parent = takes.get(previous.id) if previous and not shot.first else None
        state = "pending"
        if take:
            if take["signature"] != signature(shot, plan.style):
                state = "edited"
            elif previous and not shot.first:
                pinned = bool(parent and accepted.get(shot.id) == [take["id"], parent["id"]])
                same_source = (parent and start and start.get("shotId") == previous.id and
                               start.get("sourceSha256", start.get("sha256")) == parent["last"]["sha256"])
                if prior_status not in {"ready", "accepted"} or not (same_source or pinned):
                    state = "boundary"
                else:
                    state = "accepted" if not same_source else "ready"
            else:
                state = "ready"
        result.append({"id": shot.id, "startFrame": cursor, "endFrame": cursor + shot.play_frames,
                       "state": state, "take": take,
                       "boundary": parent["last"] if parent else None})
        previous, prior_status, cursor = shot, state, cursor + shot.play_frames
    return result

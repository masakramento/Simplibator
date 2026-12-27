"""Frame-based manual cuts and the media ports they depend on."""

from dataclasses import dataclass
from fractions import Fraction
from typing import Protocol

from project_core import PROJECT_ID, WorkspaceError, text


FPS = {key: Fraction(key) for key in ("24", "25", "30", "30000/1001", "60")}
DEFAULT_RESOLUTION = "720p"
FRAME_SIZES = {
    DEFAULT_RESOLUTION: {"16:9": (1280, 720), "9:16": (720, 1280), "1:1": (720, 720)},
    "1080p": {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080)},
}
MAX_SCENES = 12
MAX_SECONDS = 180
MAX_SOURCE_SECONDS = 3600


def film_error(message, code="film_invalid", status=400):
    return WorkspaceError(message, code, status)


def identifier(value, message):
    if not isinstance(value, str) or not PROJECT_ID.fullmatch(value):
        raise film_error(message)
    return value


def integer(value, lower, upper, message):
    if type(value) is not int or not lower <= value <= upper:
        raise film_error(message)
    return value


@dataclass(frozen=True)
class Scene:
    id: str
    asset_id: str
    start: int
    end: int
    title: str
    subtitle: str

    @property
    def frames(self):
        return self.end - self.start

    def dto(self):
        return {"id": self.id, "assetId": self.asset_id, "startFrame": self.start,
                "endFrame": self.end, "title": self.title, "subtitle": self.subtitle}


@dataclass(frozen=True)
class Soundtrack:
    asset_id: str
    start: int
    offset: int
    gain: int

    def dto(self):
        return {"assetId": self.asset_id, "startFrame": self.start,
                "offsetFrame": self.offset, "gain": self.gain}


@dataclass(frozen=True)
class Cut:
    fps: str = "24"
    ratio: str = "16:9"
    scenes: tuple[Scene, ...] = ()
    audio: Soundtrack | None = None
    resolution: str = DEFAULT_RESOLUTION
    caption_bottom: int = 42

    @property
    def rate(self):
        return FPS[self.fps]

    @property
    def frames(self):
        return sum(scene.frames for scene in self.scenes)

    @property
    def dimensions(self):
        return FRAME_SIZES[self.resolution][self.ratio]

    def dto(self):
        record = {"fps": self.fps, "ratio": self.ratio, "scenes": [scene.dto() for scene in self.scenes],
                  "audio": self.audio.dto() if self.audio else None}
        if self.resolution != DEFAULT_RESOLUTION:
            record["resolution"] = self.resolution
        return record


class Cuts(Protocol):
    def sources(self) -> list[dict]: ...
    def read(self) -> dict: ...
    def save(self, cut: Cut, expected: str | None) -> dict: ...
    def render(self, cut: Cut, revision: str) -> dict: ...


def decode_cut(payload, sources):
    if not isinstance(payload, dict):
        raise film_error("Choose a film format and add scenes.")
    fps, ratio, entries = payload.get("fps"), payload.get("ratio"), payload.get("scenes")
    resolution = payload.get("resolution", DEFAULT_RESOLUTION)
    if not isinstance(resolution, str) or resolution not in FRAME_SIZES:
        raise film_error("Choose 720p or 1080p.", "film_resolution")
    if (not isinstance(fps, str) or fps not in FPS
            or not isinstance(ratio, str) or ratio not in FRAME_SIZES[resolution]):
        raise film_error("Choose a supported frame rate and frame shape.")
    if not isinstance(entries, list) or len(entries) > MAX_SCENES:
        raise film_error("A cut can contain up to 12 scenes.", "film_limit")
    frame_limit = int(MAX_SOURCE_SECONDS * FPS[fps])
    scenes = []
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise film_error("A scene is invalid.")
        scene_id = identifier(entry.get("id"), "The scene ID is invalid.")
        if scene_id in seen:
            raise film_error("Each scene must have its own ID.")
        seen.add(scene_id)
        asset = identifier(entry.get("assetId"), "Select a media source for each scene.")
        if sources.get(asset) not in {"image", "video"}:
            raise film_error("A scene source is missing from this project.", "film_source_missing", 404)
        start = integer(entry.get("startFrame"), 0, frame_limit - 1, "The scene start frame is out of range.")
        end = integer(entry.get("endFrame"), start + 1, frame_limit, "The scene end must follow the start frame.")
        title = text(entry.get("title", ""), 120, multiline=True)
        subtitle = text(entry.get("subtitle", ""), 280, multiline=True)
        scenes.append(Scene(scene_id, asset, start, end, title, subtitle))
    frames = sum(scene.frames for scene in scenes)
    if frames > int(MAX_SECONDS * FPS[fps]):
        raise film_error("The cut can be up to 180 seconds long.", "film_limit")
    audio = decode_audio(payload.get("audio"), sources, frame_limit, frames)
    return Cut(fps, ratio, tuple(scenes), audio, resolution)


def decode_audio(entry, sources, frame_limit, frames):
    if entry is None:
        return None
    if not isinstance(entry, dict):
        raise film_error("Choose a soundtrack from this project.")
    asset = identifier(entry.get("assetId"), "Choose a soundtrack from this project.")
    if sources.get(asset) != "audio":
        raise film_error("The soundtrack is missing from this project.", "film_source_missing", 404)
    start = integer(entry.get("startFrame"), 0, frame_limit - 1, "The soundtrack trim is out of range.")
    offset = integer(entry.get("offsetFrame"), 0, frames - 1, "The soundtrack must start within the cut.")
    gain = integer(entry.get("gain"), 0, 100, "Set soundtrack volume from 0 to 100.")
    return Soundtrack(asset, start, offset, gain)


class FilmService:
    def __init__(self, repository: Cuts):
        self.repository = repository

    def sources(self):
        return self.repository.sources()

    def read(self):
        return self.repository.read()

    def decode(self, value):
        return decode_cut(value, {source["id"]: source["mediaType"] for source in self.sources()})

    def save(self, payload):
        if "expectedRevision" not in payload:
            raise film_error("Reload the cut before saving.", "invalid_revision")
        expected = payload["expectedRevision"]
        if expected is not None:
            identifier(expected, "Reload the cut before saving.")
        return self.repository.save(self.decode(payload.get("cut")), expected)

    def export(self, payload):
        revision = identifier(payload.get("revision"), "Save the film before exporting.")
        snapshot = self.repository.read()
        if revision != snapshot["revision"]:
            raise film_error("The film changed. Reload or save it before exporting.", "revision_conflict", 409)
        cut = self.decode(snapshot["cut"])
        if not cut.scenes:
            raise film_error("Add a scene before exporting.", "film_empty")
        return self.repository.render(cut, revision)

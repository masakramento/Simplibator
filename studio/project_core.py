"""Use cases and public DTOs for the local workspace. No HTTP, SQLite, or engine dependencies."""

from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import BinaryIO, Protocol
import re
import unicodedata


PROJECT_ID = re.compile(r"[0-9a-f]{32}\Z")
MAX_MEDIA_BYTES = 128 * 1024 * 1024
KINDS = {"film", "game"}
MEDIA = {
    ".png": ("image", "image/png"),
    ".jpg": ("image", "image/jpeg"),
    ".jpeg": ("image", "image/jpeg"),
    ".webp": ("image", "image/webp"),
    ".mp4": ("video", "video/mp4"),
    ".webm": ("video", "video/webm"),
    ".wav": ("audio", "audio/wav"),
    ".mp3": ("audio", "audio/mpeg"),
}


class WorkspaceError(ValueError):
    def __init__(self, message, code="invalid_input", status=400):
        super().__init__(message)
        self.code = code
        self.status = status


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    kind: str
    created: str

    @property
    def prefix(self):
        return "" if self.kind == "legacy" else f"/p/{self.id}"

    def dto(self):
        return {
            "id": self.id, "name": self.name, "kind": self.kind,
            "created": self.created, "href": self.prefix + "/",
        }


@dataclass(frozen=True)
class Blob:
    id: str
    url: str
    size: int
    sha256: str


class Projects(Protocol):
    def list(self) -> list[Project]: ...
    def create(self, name: str, kind: str) -> Project: ...


class ImportedMedia(Protocol):
    def put(self, stream: BinaryIO, size: int, suffix: str) -> Blob: ...
    def remove_unregistered(self, blob: Blob) -> None: ...
    def insert(self, record: dict) -> dict: ...
    def list(self) -> list[dict]: ...
    def find(self, aid: str, revision: str) -> dict | None: ...
    def update(self, aid: str, expected: str, name: str, notes: str) -> dict: ...


def text(value, maximum, *, multiline=False):
    if not isinstance(value, str) or len(value) > maximum:
        raise WorkspaceError(f"Enter text of up to {maximum} characters.")
    if any(unicodedata.category(char) in {"Cc", "Cs"} and
           not (multiline and char in "\t\r\n") for char in value):
        raise WorkspaceError("The text contains an unsupported control character.")
    value = value.strip()
    if not value and not multiline:
        raise WorkspaceError("Enter a name.")
    return value


def source_file(name):
    leaf = text(name, 180)
    if any(char in leaf for char in '/\\:<>|?*"') or leaf in {".", ".."}:
        raise WorkspaceError("Choose a supported local media file.", "invalid_filename")
    suffix = PurePosixPath(leaf).suffix.lower()
    if suffix not in MEDIA:
        raise WorkspaceError("Supported formats are PNG, JPEG, WebP, MP4, WebM, WAV, and MP3.",
                             "unsupported_media")
    return leaf, suffix


def matches_header(suffix, header):
    """Cheap format gate for local preview, not a full media validator."""
    if suffix == ".png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if suffix in {".jpg", ".jpeg"}:
        return header.startswith(b"\xff\xd8\xff")
    if suffix in {".wav", ".webp"}:
        return header[:4] == b"RIFF" and header[8:12] == (b"WAVE" if suffix == ".wav" else b"WEBP")
    if suffix == ".mp4":
        return len(header) >= 16 and header[4:8] == b"ftyp"
    if suffix == ".webm":
        return header.startswith(b"\x1a\x45\xdf\xa3")
    if suffix == ".mp3":
        return header.startswith(b"ID3") or (len(header) >= 4 and header[0] == 255 and
            header[1] & 0xE0 == 0xE0 and header[1] & 0x06 != 0 and header[2] & 0xF0 not in (0, 0xF0))
    return False


class ProjectService:
    def __init__(self, projects: Projects):
        self.projects = projects

    def list(self):
        return [project.dto() for project in self.projects.list()]

    def create(self, payload):
        name, kind = text(payload.get("name"), 100), payload.get("kind")
        if not isinstance(kind, str) or kind not in KINDS:
            raise WorkspaceError("Select Film or Game.")
        return self.projects.create(name, kind).dto()


class MediaService:
    def __init__(self, media: ImportedMedia):
        self.media = media

    def list(self):
        return self.media.list()

    def require_png(self, aid, revision, max_bytes):
        source = self.media.find(aid, revision)
        if source is None:
            raise WorkspaceError("Image revision not found in this project.", "asset_not_found", 404)
        if source["mime"] != "image/png" or source["size"] > max_bytes:
            raise WorkspaceError("Choose a project PNG up to 32 MiB for the first frame.", "video_first_frame")
        return source

    def import_file(self, stream, size, name):
        if type(size) is not int or size < 12:
            raise WorkspaceError("The media file is empty or incomplete.", "incomplete_media")
        if size > MAX_MEDIA_BYTES:
            raise WorkspaceError("Choose a media file up to 128 MiB.", "media_too_large", 413)
        name, suffix = source_file(name)
        media_type, mime = MEDIA[suffix]
        blob = self.media.put(stream, size, suffix)
        try:
            return self.media.insert({
                "name": PurePosixPath(name).stem[:100],
                "sourceName": name,
                "mediaType": media_type, "mime": mime,
                "url": blob.url, "size": blob.size, "sha256": blob.sha256,
                "notes": "",
            })
        except Exception:
            self.media.remove_unregistered(blob)
            raise

    def edit(self, aid, payload):
        expected = payload.get("expectedRevision")
        if not isinstance(expected, str) or not PROJECT_ID.fullmatch(expected):
            raise WorkspaceError("Reload the asset before editing.", "invalid_revision")
        return self.media.update(aid, expected, text(payload.get("name"), 100),
                                 text(payload.get("notes"), 4000, multiline=True))

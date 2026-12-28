"""Project-only sequencer. One atomic JSON file per revision, separate PCM sources."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
import struct
from tempfile import NamedTemporaryFile
from uuid import uuid4

from film_core import film_error
from project_core import MAX_MEDIA_BYTES, PROJECT_ID


MAX_AUDIO_BYTES = MAX_MEDIA_BYTES
MAX_SECONDS = 1800
MAX_SONG_BYTES = 4_000_000
UUID = r"(?:[a-fA-F0-9]{32}|[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12})"
AUDIO = re.compile(UUID + r"\.wav")
REVISION = re.compile(r"[0-9]{12}\.json")
HEADER = struct.Struct("<4sI4s4sIHHIIHH4sI")
INSTRUMENTS = ("piano", "bass", "lead", "pad", "drums", "audio")


def _require(ok):
    if not ok:
        raise film_error("Check the song, tracks and event timing.", "sequence_invalid", 422)


def _fields(row, names):
    _require(isinstance(row, dict) and row.keys() == set(names.split()))


def _number(value, low, high, *, integer=False):
    _require((type(value) is int or (not integer and type(value) is float)) and low <= value <= high)


def _name(value):
    _require(isinstance(value, str) and 1 <= len(value) <= 80 and value.strip() and value.isprintable())


def _event(event, beats):
    _number(event["at"], 0, beats)
    _number(event["duration"], 0, beats)
    _require(event["duration"] > 0 and event["at"] + event["duration"] <= beats + 1e-8)


def _song(song, source):
    _fields(song, "name bpm beats tracks")
    _name(song["name"])
    _number(song["bpm"], 40, 240)
    _number(song["beats"], 4, 1024, integer=True)
    _require(isinstance(song["tracks"], list) and len(song["tracks"]) <= 32)
    ids, lengths = set(), {}
    notes = clips = 0
    for track in song["tracks"]:
        _fields(track, "id name instrument volume pan mute solo notes clips")
        _require(isinstance(track["id"], str) and re.fullmatch(UUID, track["id"]))
        key = track["id"].lower().replace("-", "")
        _require(key not in ids)
        ids.add(key)
        _name(track["name"])
        _require(track["instrument"] in INSTRUMENTS)
        _number(track["volume"], 0, 2)
        _number(track["pan"], -1, 1)
        _require(type(track["mute"]) is bool and type(track["solo"]) is bool)
        _require(isinstance(track["notes"], list) and isinstance(track["clips"], list))
        _require(not (track["notes"] if track["instrument"] == "audio" else track["clips"]))
        notes += len(track["notes"])
        clips += len(track["clips"])
        _require(notes <= 20_000 and clips <= 2048)
        for note in track["notes"]:
            _fields(note, "pitch at duration velocity")
            _event(note, song["beats"])
            _number(note["pitch"], 0, 127, integer=True)
            _number(note["velocity"], 1, 127, integer=True)
        for clip in track["clips"]:
            _fields(clip, "file at duration offset gain fadeIn fadeOut")
            _event(clip, song["beats"])
            _number(clip["gain"], 0, 2)
            _number(clip["fadeIn"], 0, clip["duration"])
            _number(clip["fadeOut"], 0, clip["duration"])
            _number(clip["offset"], 0, MAX_SECONDS)
            filename = clip["file"]
            _require(isinstance(filename, str) and AUDIO.fullmatch(filename))
            if filename not in lengths:
                lengths[filename] = source(filename)[1]
            # Offset is in seconds. Allow a 5 ms silent tail for resampling and codec rounding, as in the editor.
            _require(clip["offset"] < lengths[filename])
            _require(clip["offset"] + clip["duration"] * 60 / song["bpm"] <= lengths[filename] + .005 + 1e-12)


def _import_pcm(data):
    """Strip a bounded FFmpeg LIST/INFO tag before storage. Never alter sample bytes."""
    if (56 <= len(data) <= MAX_AUDIO_BYTES and data[36:40] == b"LIST"
            and data[44:48] == b"INFO" and int.from_bytes(data[4:8], "little") == len(data) - 8):
        size = int.from_bytes(data[40:44], "little")
        end = 44 + size + size % 2
        if 4 <= size <= 65536 and end + 8 <= len(data) and data[end:end + 4] == b"data":
            total = len(data) - (end - 36) - 8
            header = data[:4] + struct.pack("<I", total) + data[8:36] + data[end:end + 8]
            _wav(header, total + 8)
            return header + memoryview(data)[end + 8:]
    _wav(data[:HEADER.size], len(data))
    return data


def _wav(header, size):
    """Only accept the canonical interleaved s16le layout produced by Studio."""
    if HEADER.size < size <= MAX_AUDIO_BYTES and len(header) == HEADER.size:
        riff, total, wave, fmt, n, pcm, channels, hz, rate, align, bits, data, length = HEADER.unpack(header)
        if ((riff, wave, fmt, n, pcm, bits, data) == (b"RIFF", b"WAVE", b"fmt ", 16, 1, 16, b"data")
                and total == size - 8 and length == size - HEADER.size and channels in (1, 2)
                and 8000 <= hz <= 192000 and align == channels * 2 and rate == hz * align
                and length % align == 0 and length <= rate * MAX_SECONDS):
            return length / rate
    raise film_error("Choose a 16-bit mono or stereo PCM WAV up to 30 minutes and 128 MiB.",
                     "sequence_audio", 422)


def _unsafe():
    return film_error("Sequencer storage is unavailable or redirected.", "sequence_storage", 409)


def _check(path, *, folder=False, missing=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        if missing:
            return None
        raise film_error("The requested sequencer item is missing.", "sequence_missing", 404) from None
    expected = stat.S_ISDIR(info.st_mode) if folder else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    if (not expected or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or path.resolve(strict=True) != path):
        raise _unsafe()
    return info


def _publish(path, data):
    """Flush fully before making a revision or a clip visible. Never replace a file."""
    with NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temp = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        except Exception:
            out.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        if os.name == "nt":
            temp.rename(path)  # Windows rejects an existing destination.
        else:
            os.link(temp, path)
    finally:
        temp.unlink(missing_ok=True)


class SequenceStore:
    def __init__(self, project_id, root):
        if not isinstance(project_id, str) or not (project_id == "legacy" or PROJECT_ID.fullmatch(project_id)):
            raise film_error("Choose a Studio project.", "sequence_project", 400)
        self.project_id = project_id
        self.root = Path(root).absolute()
        self.folder = self.root / ".sequence"
        self.assets = self.folder / "assets"
        try:
            _check(self.root, folder=True)
            for path in (self.folder, self.assets):
                if _check(path, folder=True, missing=True) is None:
                    path.mkdir(exist_ok=True)
                    _check(path, folder=True)
        except (OSError, RuntimeError):
            raise _unsafe() from None

    def _audio(self, filename):
        if not isinstance(filename, str) or not AUDIO.fullmatch(filename):
            raise film_error("Choose a local sequencer clip.", "sequence_audio", 422)
        try:
            _check(self.assets, folder=True)
            path = self.assets / filename
            info = _check(path)
            with path.open("rb") as stream:
                if not os.path.samestat(info, os.fstat(stream.fileno())):
                    raise _unsafe()
                return path, _wav(stream.read(HEADER.size), info.st_size)
        except (OSError, RuntimeError):
            raise _unsafe() from None

    def audio_path(self, filename):
        return self._audio(filename)[0]

    def import_audio(self, data):
        if not isinstance(data, bytes):
            raise film_error("Upload a PCM WAV.", "sequence_audio", 422)
        data = _import_pcm(data)
        try:
            _check(self.assets, folder=True)
            filename = uuid4().hex + ".wav"
            _publish(self.assets / filename, data)
            return {"file": filename}
        except (OSError, RuntimeError):
            raise _unsafe() from None

    def _load(self, revision):
        if not revision:
            return {"revision": 0, "song": None}
        path = self.folder / f"{revision:012d}.json"
        if _check(path).st_size > MAX_SONG_BYTES:
            raise _unsafe()
        try:
            song = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, RecursionError):
            raise _unsafe() from None
        _song(song, self._audio)
        return {"revision": revision, "song": song}

    def _dispatch(self, payload):
        action = payload.get("action")
        _require(action in ("save", "load", "history"))
        revisions = sorted((p for p in self.folder.iterdir() if REVISION.fullmatch(p.name)), reverse=True)
        latest = int(revisions[0].stem) if revisions else 0
        if latest != len(revisions):
            raise _unsafe()
        if action == "history":
            _fields(payload, "projectId action")
            return {"revisions": [
                {"revision": int(p.stem), "created": datetime.fromtimestamp(_check(p).st_mtime, timezone.utc).isoformat()}
                for p in revisions]}
        if action == "load":
            _fields(payload, "projectId action revision" if "revision" in payload else "projectId action")
            revision = payload.get("revision", latest)
            _number(revision, 0, 999_999_999_999, integer=True)
            return self._load(revision)
        _fields(payload, "projectId action expectedRevision song")
        _number(payload["expectedRevision"], 0, 999_999_999_999, integer=True)
        if payload["expectedRevision"] != latest:
            raise film_error("Reload the latest song before saving.", "revision_conflict", 409)
        if latest:
            _check(revisions[0])
        _song(payload["song"], self._audio)
        data = json.dumps(payload["song"], ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        _require(len(data) <= MAX_SONG_BYTES)
        _publish(self.folder / f"{latest + 1:012d}.json", data)
        return {"revision": latest + 1, "song": json.loads(data)}

    def handle(self, payload):
        if not isinstance(payload, dict) or payload.get("projectId") != self.project_id:
            raise film_error("Select the correct sequencer project.", "sequence_project", 403)
        try:
            from filelock import FileLock, Timeout
        except ImportError:
            raise film_error("Install filelock to use the sequencer.", "sequence_dependency", 503) from None
        try:
            _check(self.folder, folder=True)
            lock = self.folder / "writer.lock"
            _check(lock, missing=True)
            with FileLock(lock, timeout=5):
                return self._dispatch(payload)
        except Timeout:
            raise film_error("The sequencer is busy.", "sequence_busy", 409) from None
        except (OSError, RuntimeError):
            raise _unsafe() from None

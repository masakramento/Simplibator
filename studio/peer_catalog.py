"""Metadata for authorized videos and optional read-only project media.

PeerLibrary authorizes the project and the extra scope before listing or
resolving a key. Only a fresh internal row from that project reaches snapshot.
"""

from contextlib import ExitStack, closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from tempfile import TemporaryFile
from types import SimpleNamespace

from project_core import MEDIA, PROJECT_ID, WorkspaceError, matches_header
from social_queue import table
from social_sources import VIDEO_URL


MAX_EXTRA_BYTES = 256 * 1024**2
EXTRA_URL = re.compile(r"/media/([a-f0-9]{32})/(soundtrack\.(?:mp3|wav)|(?:original|preview)\.(?:png|jpe?g|webp))")


def _missing():
    return WorkspaceError("Project media unavailable.", "missing", 404)


def _checked(path, *, folder=False):
    info = path.lstat()
    valid = stat.S_ISDIR(info.st_mode) if folder else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    if (not valid or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or path.resolve(strict=True) != path.absolute()):
        raise _missing()
    return info


@contextmanager
def _database(project, store):
    # LocalWorkspaces binds each non-legacy project to its own ID directory.
    if ((project.id != "legacy" and store.root.name != project.id)
            or store.db != store.root / "project.sqlite3"):
        raise _missing()
    try:
        _checked(store.root, folder=True)
        _checked(store.db)
        with closing(sqlite3.connect(store.db.absolute().as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN")
            yield db
    except (OSError, RuntimeError, sqlite3.Error) as exc:
        raise _missing() from exc


def _path(store, parts):
    if store.media != store.root / "media":
        raise _missing()
    path = store.media.joinpath(*parts)
    _checked(store.root, folder=True)
    _checked(store.media, folder=True)
    _checked(path.parent, folder=True)
    return path, _checked(path)


def _seconds(value):
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return max(0, int(stamp.timestamp()))
    except (TypeError, ValueError, OverflowError, OSError):
        return 0


def _video_time(store, row):
    # Director export receipts don't carry a creation timestamp.
    match = VIDEO_URL.fullmatch(row.get("url") or "")
    if match:
        try:
            _, info = _path(store, match.groups())
            return max(0, int(info.st_mtime))
        except (OSError, WorkspaceError, RuntimeError):
            pass
    return 0


def video_fields(project, store, rows):
    """Enrich just the SocialVideos selection. Unknown dates sort last."""
    times = {}
    with _database(project, store) as db:
        if table(db, "director_takes"):
            times.update(("take:" + uid, _seconds(created))
                         for uid, created in db.execute("SELECT id, created FROM director_takes"))
        for uid, category, created in db.execute("""
                SELECT CASE WHEN a.category='filmExport' THEN json_extract(v.data,'$.export.id')
                            ELSE v.id END, a.category, v.created
                FROM versions v JOIN assets a ON v.asset=a.id
                WHERE a.category IN ('asset','projectMedia','filmExport') AND json_valid(v.data)"""):
            kind = {"asset": "video", "projectMedia": "import", "filmExport": "edit"}[category]
            if isinstance(uid, str):
                times[kind + ":" + uid] = _seconds(created)
    result = {}
    for row in rows:
        key, kind = row["key"], row["kind"]
        category = "full" if kind in ("director", "edit") else "clip"
        result[key] = dict(category="game" if project.kind == "game" else category,
                           kind=kind, media="video", access="download",
                           created=times.get(key) or _seconds(row.get("created")) or _video_time(store, row))
    return result


def _record(body):
    try:
        data = json.loads(body)
        return data if isinstance(data, dict) else {}
    except (TypeError, ValueError, RecursionError):
        return {}


def _tracks(db, project):
    if not table(db, "director_state"):
        return
    current = db.execute("SELECT body FROM director_state WHERE singleton=1").fetchone()
    receipt = _record(current[0]).get("export") if current else None
    if not isinstance(receipt, dict):
        return
    uid, tracks = receipt.get("id"), receipt.get("audioExports")
    if (not isinstance(uid, str) or not PROJECT_ID.fullmatch(uid) or not isinstance(tracks, list)
            or receipt.get("url") != f"/media/{uid}/film.mp4"):
        return
    for item in tracks:
        if not isinstance(item, dict) or item.get("file") not in ("soundtrack.wav", "soundtrack.mp3"):
            continue
        filename = item["file"]
        suffix = Path(filename).suffix
        if item.get("mime") != MEDIA[suffix][1] or item.get("url") != f"/media/{uid}/{filename}":
            continue
        yield dict(key=f"track:{uid}:{suffix[1:]}", name=f"{project.name} · {suffix[1:].upper()}",
                   revision=uid, category="track", kind="track", media="audio", stems=True,
                   url=item["url"], bytes=item.get("bytes"), sha256=item.get("sha256"),
                   created=_seconds(receipt.get("created")))


def _images(db):
    for revision, name, category, raw, created in db.execute("""
            SELECT v.id,a.name,a.category,v.data,v.created FROM assets a
            JOIN versions v ON v.id=a.current AND v.asset=a.id
            WHERE a.category='projectMedia' OR (a.category='asset' AND v.approved=1)
            ORDER BY v.rowid DESC"""):
        body = _record(raw)
        if not isinstance(name, str) or not isinstance(revision, str) or not PROJECT_ID.fullmatch(revision):
            continue
        if category == "projectMedia":
            item = body.get("projectMedia")
            if (body.get("kind") != "projectMedia" or not isinstance(item, dict)
                    or item.get("mediaType") != "image"):
                continue
        elif body.get("kind") == "image":
            item = body
        else:
            continue
        url = item.get("url")
        match = EXTRA_URL.fullmatch(url) if isinstance(url, str) else None
        if not match:
            continue
        folder, filename = match.groups()
        suffix = Path(filename).suffix
        if category == "projectMedia":
            if filename != "original" + suffix or item.get("mime") != MEDIA[suffix][1]:
                continue
        elif folder != revision or filename != "preview" + suffix:
            continue
        yield dict(key="game:" + revision, name=name, revision=revision, category="game",
                   kind="image", media="image", stems=False, url=url, bytes=item.get("size"),
                   sha256=item.get("sha256"), created=_seconds(created))


@contextmanager
def _source(store, row):
    url, size, digest = row.get("url"), row.get("bytes"), row.get("sha256")
    match = EXTRA_URL.fullmatch(url) if isinstance(url, str) else None
    if (not match or type(size) is not int or not 12 <= size <= MAX_EXTRA_BYTES
            or not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest)):
        raise _missing()
    path, before = _path(store, match.groups())
    if before.st_size != size or MEDIA[path.suffix][0] != row.get("media"):
        raise _missing()
    with path.open("rb") as source:
        opened = os.fstat(source.fileno())
        if (not os.path.samestat(before, opened) or opened.st_nlink != 1
                or not matches_header(path.suffix, source.read(64))):
            raise _missing()
        source.seek(0)
        yield source, path.suffix, before
        _, after = _path(store, match.groups())
        if (not os.path.samestat(before, after) or before.st_mtime_ns != after.st_mtime_ns
                or after.st_size != size):
            raise _missing()


def extra_rows(project, store):
    """Only call after opt-in. Exclude intermediate audio, stems and film imports."""
    with _database(project, store) as db:
        candidates = list(_images(db) if project.kind == "game" else _tracks(db, project))
    result = {}
    for row in candidates:
        try:
            with _source(store, row) as (_, _, info):
                row["created"] = row["created"] or max(0, int(info.st_mtime))
            result.setdefault(row["key"], dict(row, access="download", future=False))
        except (OSError, RuntimeError, WorkspaceError):
            continue
    return list(result.values())


def extra_snapshot(store, row):
    """Return a rewound verified copy. The caller owns and closes the stream."""
    with ExitStack() as stack:
        try:
            with _source(store, row) as (source, suffix, _):
                output = stack.enter_context(TemporaryFile())
                digest = hashlib.sha256()
                remaining = row["bytes"]
                while remaining:
                    data = source.read(min(remaining, 1024**2))
                    if not data:
                        raise _missing()
                    digest.update(data)
                    output.write(data)
                    remaining -= len(data)
                if source.read(1) or digest.hexdigest() != row["sha256"]:
                    raise _missing()
            output.seek(0)
        except (OSError, RuntimeError) as exc:
            raise _missing() from exc
        title = re.sub(r"[^\w .()\-]", "_", row["name"])[:72].strip(" .") or "Media"
        stack.pop_all()
        return SimpleNamespace(title=title + suffix, size=row["bytes"], digest=digest.hexdigest()), output

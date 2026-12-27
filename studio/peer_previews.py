"""Owner-only preparation of bounded, independent workflow previews."""
from contextlib import closing, contextmanager
import hashlib
from io import BytesIO
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import stat
import subprocess
from tempfile import TemporaryDirectory
from threading import Lock
from types import SimpleNamespace

from project_core import WorkspaceError

LIMIT = 12 * 1024**2
_ENCODER = Lock()


def unavailable():
    return WorkspaceError("Media unavailable.", "missing", 404)


def render_preview(video, stream):
    """Only a local Studio action can run this fixed, offline transcode."""
    import bridges
    encoder = bridges.executable("FFmpeg", "ffmpeg.exe") or shutil.which("ffmpeg")
    suffix = Path(video.title).suffix.lower()
    if not encoder or suffix not in (".mp4", ".webm") or video.size > 2 * 1024**3:
        raise unavailable()
    with TemporaryDirectory(prefix="studio-preview-") as temp:
        path = Path(temp)
        with (path / "input").open("xb") as target:
            shutil.copyfileobj(stream, target, 1024**2)
        source = (["-f", "mov", "-enable_drefs", "0", "-use_absolute_path", "0"]
                  if suffix == ".mp4" else ["-f", "matroska"])
        command = [
            str(encoder), "-nostdin", "-v", "error", "-n", "-max_alloc", "134217728",
            "-protocol_whitelist", "file", "-threads", "2", *source, "-i", "input",
            "-t", "30", "-map", "0:v:0", "-map", "0:a:0?", "-map_metadata", "-1",
            "-map_chapters", "-1", "-sn", "-dn", "-vf",
            "scale=640:640:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1,fps=24",
            "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-crf", "26", "-maxrate", "1400k", "-bufsize", "2800k", "-c:a", "aac",
            "-ac", "2", "-b:a", "96k", "-movflags", "+faststart", "-fs", str(LIMIT), "sample.mp4",
        ]
        try:
            subprocess.run(command, cwd=temp, check=True, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            out = path / "sample.mp4"
            if not 32 < out.stat().st_size <= LIMIT:
                raise unavailable()
            data = out.read_bytes()
            if data[4:8] != b"ftyp" or hashlib.sha256(data).hexdigest() == video.digest:
                raise unavailable()
            return data
        except (OSError, subprocess.SubprocessError) as exc:
            raise unavailable() from exc


class PreviewStore:
    """A local policy and its derivative commit together. Never export the policy."""
    def __init__(self, workspaces):
        self.path = workspaces.root / "hub-previews.sqlite3"
        self.marker = workspaces.root / ".hub-previews-required"
        self.present = os.path.lexists(self.path) or os.path.lexists(self.marker)
        self.epoch = 0

    @contextmanager
    def open(self, write=False):
        path = self.path
        try:
            if path.parent.resolve(strict=True) != path.parent.absolute():
                raise unavailable()
            exists = os.path.lexists(path)
            if exists:
                st = path.lstat()
                if (path.resolve(strict=True) != path.absolute() or not stat.S_ISREG(st.st_mode)
                        or st.st_nlink != 1 or getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                    raise unavailable()
            elif self.present or os.path.lexists(self.marker):
                raise unavailable()
            elif not write:
                yield None
                return
            mode = "rw" if write and exists else "rwc" if write else "ro"
            uri = path.absolute().as_uri() + "?mode=" + mode
            with closing(sqlite3.connect(uri, uri=True, timeout=3)) as db, db:
                db.execute("PRAGMA trusted_schema=OFF")
                if write and not exists:
                    db.execute("""CREATE TABLE previews(
                        project TEXT, source TEXT, digest TEXT NOT NULL, token TEXT UNIQUE,
                        clip BLOB NOT NULL, PRIMARY KEY(project,source))""")
                    self.marker.touch(exist_ok=False)
                    self.present = True
                db.execute("SELECT source, token FROM previews LIMIT 0")
                yield db
        except (sqlite3.Error, OSError) as exc:
            raise unavailable() from exc

    def rules(self):
        with self.open() as db:
            if db is None:
                return {}, set()
            rows = db.execute("SELECT project,source,digest,token FROM previews").fetchall()
            return {(p, k): token for p, k, _, token in rows}, {d for _, _, d, _ in rows}

    def protect(self, library, project, key):
        if not _ENCODER.acquire(blocking=False):
            raise WorkspaceError("Preview creation in progress.", "busy", 409)
        try:
            # Commit a block before copying or converting. A failed conversion
            # never falls back to the original. Only an explicit restore may do so.
            token = "preview:" + secrets.token_hex(16)
            with self.open(write=True) as db:
                db.execute("INSERT INTO previews VALUES(?,?,?,?,?)", (project, key, "", token, b""))
            self.epoch += 1
            video, stream = library.video(project, key)
            with stream:
                with self.open(write=True) as db:
                    db.execute("UPDATE previews SET digest=? WHERE token=?", (video.digest, token))
                data = render_preview(video, stream)
            with self.open(write=True) as db:
                if db.execute("UPDATE previews SET clip=? WHERE token=?", (data, token)).rowcount != 1:
                    raise unavailable()
        finally:
            _ENCODER.release()

    def restore(self, project, key):
        with self.open(write=True) as db:
            if db.execute("DELETE FROM previews WHERE project=? AND source=?", (project, key)).rowcount != 1:
                raise unavailable()
        self.epoch += 1

    def read(self, project, token):
        with self.open() as db:
            if db is None:
                raise unavailable()
            row = db.execute("SELECT clip FROM previews WHERE project=? AND token=? AND length(clip) BETWEEN 1 AND ?",
                             (project, token, LIMIT)).fetchone()
        if not row:
            raise unavailable()
        data = row[0]
        return SimpleNamespace(title="Preview.mp4", size=len(data),
                               digest=hashlib.sha256(data).hexdigest()), BytesIO(data)

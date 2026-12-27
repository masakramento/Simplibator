"""Desktop-only API and verified, temporary snapshots of scoped media."""

from contextlib import ExitStack
import hashlib
import json
import os
import re
import stat
from tempfile import TemporaryFile
from threading import Lock

from phone_https import PhoneServer, interfaces
from phone_session import MAX_FILES, PhoneSession, Video, select_videos
from project_core import WorkspaceError, matches_header, source_file as media_name
from social_sources import SocialVideos, source_file

MAX_BYTES = 8 * 1024**3


def copy_video(stack, source, row, suffix, size, budget):
    if size > budget:
        raise WorkspaceError("Select up to 8 GiB per transfer.", "phone_size", 413)
    copy = stack.enter_context(TemporaryFile())
    digest = hashlib.sha256()
    remaining = size
    while remaining:
        chunk = source.read(min(1024 * 1024, remaining))
        if not chunk or (remaining == size and not matches_header(suffix, chunk[:16])):
            raise WorkspaceError("Invalid or incomplete video.", "phone_stale", 409)
        digest.update(chunk)
        copy.write(chunk)
        remaining -= len(chunk)
    expected = row.get("sha256")
    if (not size or (expected and digest.hexdigest() != expected)
            or (row.get("bytes") is not None and row["bytes"] != size)):
        raise WorkspaceError("Video changed during selection.", "phone_stale", 409)
    copy.flush()
    title = re.sub(r'[^\w .()\-]', '_', row["name"])[:56].strip(" .") or "Video"
    if title.lower().endswith(suffix):
        title = title[:-len(suffix)]
    return Video(row["key"], title + suffix, size, digest.hexdigest()), copy


def snapshot(stack, store, row, budget):
    path = source_file(store, row["url"])
    suffix = path.suffix.lower()
    with path.open("rb") as source:
        info = os.fstat(source.fileno())
        if (info.st_nlink != 1 or not stat.S_ISREG(info.st_mode)
                or path.resolve() != path.absolute() or not os.path.samestat(info, path.stat())):
            raise WorkspaceError("Invalid video original.", "phone_stale", 409)
        result = copy_video(stack, source, row, suffix, info.st_size, budget)
        if os.fstat(source.fileno()).st_mtime_ns != info.st_mtime_ns:
            raise WorkspaceError("Video changed during selection.", "phone_stale", 409)
        return result


class PhoneDownloads:
    def __init__(self):
        self._lock = Lock()
        self._active = {}
        self._starting = set()

    def _finished(self, server):
        with self._lock:
            project_id = server.session.project_id
            if self._active.get(project_id) is server:
                del self._active[project_id]

    def _start(self, project_id, store, rows, host, upload=None):
        network = interfaces().get(host) if isinstance(host, str) else None
        if not network:
            raise WorkspaceError("Choose a local network.", "phone_network", 409)
        with self._lock:
            if project_id in self._active or project_id in self._starting or len(self._active) + len(self._starting) >= 4:
                raise WorkspaceError("An active transfer must be stopped first.", "phone_busy", 409)
            self._starting.add(project_id)
        try:
            with ExitStack() as stack:
                items, streams, budget = [], [], MAX_BYTES
                for row in rows:
                    if row["kind"] == "local":
                        video, stream = copy_video(stack, upload, row, row["suffix"], row["bytes"], budget)
                    else:
                        video, stream = snapshot(stack, store, row, budget)
                    items.append(video)
                    streams.append(stream)
                    budget -= video.size
                session = PhoneSession(project_id, items)
                server = PhoneServer(host, network, session, streams, self._finished)
                stack.callback(server.server_close)
                with self._lock:
                    server.start()
                    self._active[project_id] = server
                    stack.pop_all()  # The server now owns the snapshots until stop or expiry.
                return server.status()
        except OSError as exc:
            raise WorkspaceError("Check free disk space, files and network.", "phone_io", 409) from exc
        finally:
            with self._lock:
                self._starting.discard(project_id)

    @staticmethod
    def _check(handler):
        if getattr(handler.server, "recovery", False):
            raise WorkspaceError("Phone transfers are disabled in recovery.", "recovery_workspace", 403)
        if (handler.headers.get_all("Origin", []) != ["http://" + handler.headers["Host"]]
                or handler.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"):
            raise WorkspaceError("Open phone downloads in Studio.", "phone_origin", 403)

    def files(self, handler, size):
        """One bounded JSON line followed by the exact bytes of each user-picked file."""
        self._check(handler)
        if (handler.headers.get_content_type() != "application/octet-stream"
                or not 1 <= size <= MAX_BYTES + 32768):
            raise WorkspaceError("Invalid transfer.", "phone_size", 413)
        line = handler.rfile.readline(min(size, 32768))
        if not line.endswith(b"\n"):
            raise WorkspaceError("Missing video list.", "phone_selection")
        body = json.loads(line.decode("utf-8"))
        files = body.get("files") if isinstance(body, dict) else None
        if not isinstance(files, list) or not 1 <= len(files) <= MAX_FILES:
            raise WorkspaceError("Choose one to twelve videos.", "phone_selection")
        rows = []
        for i, item in enumerate(files):
            if not isinstance(item, dict) or type(item.get("bytes")) is not int or item["bytes"] < 16:
                raise WorkspaceError("Invalid video size.", "phone_selection")
            name, suffix = media_name(item.get("name"))
            if suffix not in (".mp4", ".webm"):
                raise WorkspaceError("Choose MP4 or WebM videos.", "phone_selection")
            rows.append(dict(kind="local", key=f"local:{i}", name=name, suffix=suffix, bytes=item["bytes"]))
        if sum(r["bytes"] for r in rows) + len(line) != size:
            raise WorkspaceError("Truncated transfer.", "phone_selection")
        return {"session": self._start(handler.project.id, handler.store, rows, body.get("host"), handler.rfile)}

    def handle(self, handler, action, body):
        self._check(handler)
        project = handler.project
        if action in ("status", "stop"):
            with self._lock:
                server = self._active.get(project.id)
            if action == "stop":
                if not server or server.session.id != body.get("id"):
                    raise WorkspaceError("Transfer not found.", "phone_missing", 404)
                server.stop()
                return {"session": None}
            return {"session": server.status() if server and server.session.remaining() else None}
        if action not in ("list", "start"):
            raise WorkspaceError("Unknown phone action.", "phone_missing", 404)
        catalog = SocialVideos(project, handler.store, handler.director).catalog(ready_only=True)
        ready = {row["key"]: row for row in catalog if not row["future"]}
        if action == "list":
            return {"project": project.dto(), "hosts": list(interfaces()),
                    "videos": [{field: row.get(field) for field in ("key", "kind", "name", "bytes")}
                               | {"format": row["url"].rsplit(".", 1)[1]} for row in ready.values()]}
        rows = select_videos(body.get("keys"), ready)
        return {"session": self._start(project.id, handler.store, rows, body.get("host"))}

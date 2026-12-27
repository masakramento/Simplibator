"""One desktop grant. Public labels and opaque revision keys only."""
from threading import Lock

from peer_catalog import extra_rows, extra_snapshot, video_fields
from peer_library import PeerLibrary
from peer_previews import unavailable
from project_core import WorkspaceError


class MediaLibrary:
    def __init__(self, workspaces, projects, previews, *, tracks=False, games=False, mobile=True):
        self.base = PeerLibrary(workspaces, projects)
        self.projects = projects
        self.previews = previews
        self.tracks = tracks
        self.games = games
        self.mobile = mobile
        self._lock = Lock()
        self._requests = {}

    @property
    def epoch(self):
        return self.previews.epoch

    def _extras(self, project, store):
        if not (self.games if project.kind == "game" else self.tracks):
            return []
        return extra_rows(project, store)

    def list(self):
        rules, protected = self.previews.rules()
        items = []
        for pid in self.projects:
            try:
                project, store, rows = self.base._catalog(pid)
                fields = video_fields(project, store, rows) if self.mobile else {}
                extras = self._extras(project, store)
            except (WorkspaceError, OSError):
                continue
            for row in rows + extras:
                key = row["key"]
                item = dict(type="item", project=pid, projectName=project.name[:512],
                            key=key, title=row["name"][:180], bytes=row.get("bytes"))
                token = rules.get((pid, key))
                if token:
                    if not self.mobile:
                        continue
                    item.update(key=token, category="workflow", media="video", access="preview",
                                kind="preview", created=fields[key]["created"], bytes=None)
                elif row.get("sha256") in protected:
                    continue
                elif self.mobile:
                    if key in fields:
                        item.update(fields[key])
                    else:
                        item.update({k: row[k] for k in ("category", "kind", "media", "access", "created", "stems")})
                items.append(item)
        return items

    def video(self, project, key):
        rules, protected = self.previews.rules()
        if (project not in self.projects or (project, key) in rules or key.startswith("preview:")):
            raise unavailable()
        if key.startswith(("track:", "game:")):
            scope, store, _ = self.base._catalog(project)
            row = next((r for r in self._extras(scope, store) if r["key"] == key), None)
            if not row:
                raise unavailable()
            video, stream = extra_snapshot(store, row)
        else:
            video, stream = self.base.video(project, key)
        if "" in protected or video.digest in protected:
            stream.close()
            raise unavailable()
        return video, stream

    def preview(self, project, token):
        if not self.mobile or project not in self.projects or not token.startswith("preview:"):
            raise unavailable()
        _, _, rows = self.base._catalog(project)
        rules, _ = self.previews.rules()
        if not any(rules.get((project, r["key"])) == token for r in rows):
            raise unavailable()
        return self.previews.read(project, token)

    def request_stems(self, project, key):
        if not self.tracks or not key.startswith("track:"):
            raise unavailable()
        scope, store, _ = self.base._catalog(project)
        item = next((r for r in self._extras(scope, store) if r["key"] == key and r["stems"]), None)
        if not item:
            raise unavailable()
        with self._lock:
            if len(self._requests) >= 32 and (project, key) not in self._requests:
                raise unavailable()
            self._requests[project, key] = dict(project=project, key=key,
                                                projectName=scope.name[:512], title=item["name"][:180])

    def acknowledge(self, project, key):
        with self._lock:
            if self._requests.pop((project, key), None) is None:
                raise unavailable()

    def requests(self):
        with self._lock:
            return list(self._requests.values())

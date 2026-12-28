"""Read-only, explicitly linked Studio video revisions for an authenticated peer."""

from contextlib import ExitStack
from dataclasses import dataclass
import os
import re

from phone_routes import snapshot
from project_core import WorkspaceError
from social_sources import SocialVideos


def _private_projects(workspaces):
    # Optional local operator exclusion list. The network has no setter.
    path = workspaces.root / ".hub-private-projects"
    if not os.path.lexists(path):
        return set()
    try:
        if path.resolve(strict=True) != path.absolute() or not path.is_file() or path.stat().st_size > 65536:
            raise ValueError
        blocked = set(path.read_text(encoding="ascii").splitlines())
        if not blocked or not all(re.fullmatch(r"legacy|[0-9a-f]{32}", uid) for uid in blocked):
            raise ValueError
        return blocked
    except (ValueError, OSError) as exc:
        raise WorkspaceError("Check the local exclusion list.", "denied", 403) from exc


@dataclass(frozen=True)
class PeerLibrary:
    workspaces: object
    projects: tuple[str, ...]

    def _catalog(self, project_id):
        if project_id not in self.projects or project_id in _private_projects(self.workspaces):
            raise WorkspaceError("Video unavailable.", "missing", 404)
        project, store = self.workspaces.open(None if project_id == "legacy" else project_id)
        if project.id != project_id:
            raise WorkspaceError("Video unavailable.", "missing", 404)
        rows = SocialVideos(project, store, None).catalog(ready_only=True)
        return project, store, [row for row in rows if not row["future"]]

    def list(self):
        items = []
        for project_id in self.projects:
            try:
                project, _, rows = self._catalog(project_id)
            except (WorkspaceError, OSError):
                continue
            for row in rows:
                items.append(dict(type="item", project=project.id, projectName=project.name,
                                  key=row["key"], title=row["name"][:180], bytes=row.get("bytes")))
        return items

    def video(self, project_id, key):
        _, store, rows = self._catalog(project_id)
        row = next((r for r in rows if r["key"] == key), None)
        if not row:
            raise WorkspaceError("Video unavailable.", "missing", 404)
        with ExitStack() as stack:
            video, stream = snapshot(stack, store, row, 8 * 1024**3)
            stream.seek(0)
            stack.pop_all()
            return video, stream

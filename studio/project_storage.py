"""Windows-friendly SQLite and file adapters for the local project use cases."""

from contextlib import closing, suppress
from pathlib import Path
from threading import RLock
import hashlib
import json
import os
import sqlite3

from project_core import Blob, PROJECT_ID, Project, WorkspaceError, matches_header
from store import Conflict, Store, new_id, now


class LocalWorkspaces:
    def __init__(self, legacy, root, examples):
        self.legacy = legacy
        self.root = Path(root).resolve()
        self.examples = Path(examples)
        self.projects_root = self.root / "projects"
        self.projects_root.mkdir(parents=True, exist_ok=True)
        if self.projects_root.resolve() != self.projects_root:
            raise ValueError("The workspace project directory cannot be redirected.")
        self.index = self.root / "index.sqlite3"
        self.lock = RLock()
        self.cache = {}
        self.default = Project("legacy", "Existing Studio project", "legacy", "")
        with closing(self.connect()) as con, con:
            con.execute("""CREATE TABLE IF NOT EXISTS projects (
                   id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, created TEXT NOT NULL
                )""")

    def connect(self):
        if self.index.resolve() != self.index:
            raise WorkspaceError("The workspace catalog was redirected.", "project_path", 409)
        return sqlite3.connect(self.index, timeout=10)

    def list(self):
        with closing(self.connect()) as con:
            rows = con.execute("SELECT id,name,kind,created FROM projects ORDER BY rowid DESC").fetchall()
        return [*(Project(*row) for row in rows), self.default]

    def folder(self, project_id):
        directory = self.projects_root / project_id
        if any(path.resolve() != path for path in (directory, directory / "media", directory / "project.sqlite3")):
            raise WorkspaceError("This project directory was redirected.", "project_path", 409)
        return directory

    def create(self, name, kind):
        project = Project(new_id(), name, kind, now())
        with self.lock:
            directory = self.folder(project.id)
            created_directory = False
            try:
                with closing(self.connect()) as con, con:
                    con.execute("INSERT INTO projects VALUES (?,?,?,?)",
                                (project.id, project.name, project.kind, project.created))
                    directory.mkdir()
                    created_directory = True
                    store = Store(directory, self.examples, seed_examples=False)
            except Exception:
                if created_directory:
                    self.discard_unregistered(project.id)
                raise
            self.cache[project.id] = (project, store)
        return project

    def discard_unregistered(self, project_id):
        # If the commit outcome cannot be read, keep the files for recovery.
        with suppress(OSError, sqlite3.Error, WorkspaceError):
            with closing(self.connect()) as con:
                if con.execute("SELECT id FROM projects WHERE id=?", (project_id,)).fetchone():
                    return
            directory = self.folder(project_id)
            media = directory / "media"
            if media.exists():
                media.rmdir()
            for name in ("project.sqlite3", "project.sqlite3-journal"):
                (directory / name).unlink(missing_ok=True)
            directory.rmdir()

    def open(self, project_id=None):
        if project_id is None:
            return self.default, self.legacy
        if not PROJECT_ID.fullmatch(project_id):
            raise WorkspaceError("Project not found.", "project_not_found", 404)
        with self.lock:
            # Validate the storage location even when reopening a cached project.
            folder = self.folder(project_id)
            existing = self.cache.get(project_id)
            if existing is None:
                with closing(self.connect()) as con:
                    row = con.execute("SELECT id,name,kind,created FROM projects WHERE id=?",
                                      (project_id,)).fetchone()
                if row is None:
                    raise WorkspaceError("Project not found.", "project_not_found", 404)
            if not (folder / "project.sqlite3").is_file() or not (folder / "media").is_dir():
                raise WorkspaceError("The project's storage is missing.", "project_storage_missing", 409)
            if existing is None:
                existing = Project(*row), Store(folder, self.examples, seed_examples=False)
                self.cache[project_id] = existing
            return existing


class ProjectMedia:
    category = "projectMedia"

    def __init__(self, store):
        self.store = store

    @staticmethod
    def dto(aid, revision, created, value):
        return {key: value[key] for key in
                ("name", "sourceName", "mediaType", "mime", "sha256", "size", "url", "notes")} | {
                    "id": aid, "revision": revision, "created": created}

    def put(self, stream, size, suffix):
        uid = new_id()
        folder = self.store.media / uid
        filename = "original" + suffix
        partial = folder / "upload.part"
        final = folder / filename
        first = stream.read(min(size, 64))
        if not matches_header(suffix, first):
            raise WorkspaceError("The file header does not match its format.", "invalid_media")
        folder.mkdir()
        digest = hashlib.sha256()
        try:
            with partial.open("xb") as writer:
                writer.write(first)
                digest.update(first)
                remaining = size - len(first)
                while remaining:
                    block = stream.read(min(remaining, 1 << 20))
                    if not block:
                        raise WorkspaceError("The upload was interrupted.", "incomplete_media")
                    writer.write(block)
                    digest.update(block)
                    remaining -= len(block)
                writer.flush()
                os.fsync(writer.fileno())
            partial.replace(final)
        except Exception:
            partial.unlink(missing_ok=True)
            folder.rmdir()
            raise
        return Blob(uid, f"/media/{uid}/{filename}", size, digest.hexdigest())

    def remove_unregistered(self, blob):
        folder = self.store.media / blob.id
        (folder / blob.url.rsplit("/", 1)[-1]).unlink(missing_ok=True)
        folder.rmdir()

    def insert(self, value):
        created = now()
        aid, revision = self.store.create_resource(self.category, 1, value["name"], value, created=created)
        return self.dto(aid, revision, created, value)

    def list(self):
        with self.store.connection() as con:
            rows = con.execute("""SELECT assets.id, assets.created, assets.current, versions.data
                FROM assets JOIN versions ON assets.current=versions.id
                WHERE assets.category=? ORDER BY assets.rowid DESC""", (self.category,)).fetchall()
        return [self.dto(row["id"], row["current"], row["created"],
                         json.loads(row["data"])[self.category]) for row in rows]

    def find(self, aid, revision):
        with self.store.connection() as con:
            row = con.execute("""SELECT assets.created, versions.data
                FROM assets JOIN versions ON assets.id=versions.asset
                WHERE assets.id=? AND assets.category=? AND versions.id=?""",
                (aid, self.category, revision)).fetchone()
        if row is None:
            return None
        return self.dto(aid, revision, row["created"], json.loads(row["data"])[self.category])

    def update(self, aid, expected, name, notes):
        with self.store.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("""SELECT assets.created, assets.current, versions.data
                FROM assets JOIN versions ON assets.current=versions.id
                WHERE assets.id=? AND assets.category=?""", (aid, self.category)).fetchone()
            if row is None:
                raise WorkspaceError("Asset not found in this project.", "asset_not_found", 404)
            if row["current"] != expected:
                raise Conflict("This asset changed. Reload it before saving again.")
            value = json.loads(row["data"])[self.category] | {"name": name, "notes": notes}
            new_version = new_id()
            self.store.insert(con, new_version, aid, expected, name,
                              {"kind": self.category, self.category: value})
            con.execute("UPDATE assets SET current=?,name=? WHERE id=?", (new_version, name, aid))
        return self.dto(aid, new_version, row["created"], value)

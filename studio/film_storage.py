"""SQLite and local artifact publication for a scoped Film workspace."""

from contextlib import suppress
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Lock

from film_core import Cut, film_error
from project_core import MEDIA
from project_storage import ProjectMedia
from social_queue import capture_export
from store import Conflict, new_id, now


EXPORT_LOCK = Lock()


def content_hash(path, *, sync=False):
    digest = hashlib.sha256()
    with path.open("rb+" if sync else "rb") as stream:
        if sync:
            os.fsync(stream.fileno())
        while chunk := stream.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


class FilmFiles:
    def __init__(self, store, resolve_media, renderer):
        self.store = store
        self.resolve_media = resolve_media
        self.renderer = renderer

    def sources(self):
        imported = ProjectMedia(self.store).list()
        sources = [{key: value[key] for key in ("id", "name", "mediaType", "url")} for value in imported]
        with self.store.connection() as con:
            versions = con.execute(
                """SELECT versions.id, assets.name, versions.data
                   FROM versions JOIN assets ON assets.id=versions.asset
                   WHERE assets.category='asset' AND json_extract(versions.data,'$.kind') IN ('image','video')
                   ORDER BY versions.rowid DESC"""
            ).fetchall()
        for version in versions:
            record = json.loads(version["data"])
            url = record.get("preview")
            if url and MEDIA.get(Path(url).suffix.lower(), (None,))[0] == record["kind"]:
                sources.append({
                    "id": version["id"], "name": f"{version['name']} · {version['id'][:6]}",
                    "mediaType": record["kind"], "url": url,
                })
        return [source for source in sources if self.resolve_media(source["url"])]

    @staticmethod
    def current_cut(con):
        return con.execute(
            """SELECT assets.id, assets.current, versions.data
               FROM assets JOIN versions ON assets.current=versions.id
               WHERE assets.category='filmCut' LIMIT 1"""
        ).fetchone()

    @staticmethod
    def current_export(con, revision=None):
        query = """SELECT versions.data FROM assets JOIN versions ON assets.current=versions.id
                   WHERE assets.category='filmExport'"""
        params = ()
        if revision is not None:
            query += " AND assets.name=?"
            params = (revision,)
        item = con.execute(query + " ORDER BY versions.rowid DESC LIMIT 1", params).fetchone()
        return json.loads(item["data"])["export"] if item else None

    @staticmethod
    def state(row, export):
        return {
            "cut": json.loads(row["data"])["cut"] if row else Cut().dto(),
            "revision": row["current"] if row else None, "export": export,
        }

    def read(self):
        with self.store.connection() as con:
            con.execute("BEGIN")
            return self.state(self.current_cut(con), self.current_export(con))

    def save(self, cut, expected):
        dto = cut.dto()
        with self.store.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            row = self.current_cut(con)
            current = row["current"] if row else None
            if current != expected:
                raise Conflict("The film changed. Reload it before saving again.")
            export = self.current_export(con)
            if row and json.loads(row["data"])["cut"] == dto:
                return self.state(row, export)
            aid = row["id"] if row else new_id()
            revision = new_id()
            if not row:
                con.execute(
                    "INSERT INTO assets VALUES (?,?,?,NULL,?,?)",
                    (aid, 9, "Film cut", now(), "filmCut"),
                )
            self.store.insert(con, revision, aid, current, "Edit film", {"kind": "filmCut", "cut": dto})
            con.execute("UPDATE assets SET current=? WHERE id=?", (revision, aid))
            return {"cut": dto, "revision": revision, "export": export}

    def cached(self, revision):
        with self.store.connection() as con:
            export = self.current_export(con, revision)
        if not export:
            return None
        with suppress(OSError):
            path = self.resolve_media(export["url"])
            if path and path.stat().st_size == export["bytes"] and content_hash(path) == export["sha256"]:
                if not export["subtitleUrl"]:
                    return export
                captions = self.resolve_media(export["subtitleUrl"])
                if captions and content_hash(captions) == export.get("subtitleSha256"):
                    return export

    def publish(self, output, result):
        destination = self.store.media / result["id"]
        aid, vid = new_id(), new_id()
        published = False
        try:
            with self.store.connection() as con:
                con.execute("INSERT INTO assets VALUES (?,?,?,NULL,?,?)",
                            (aid, 9, result["revision"], now(), "filmExport"))
                self.store.insert(con, vid, aid, None, "Export film", {"kind": "filmExport", "export": result})
                con.execute("UPDATE assets SET current=? WHERE id=?", (vid, aid))
                capture_export(con, "edit", result, "Film editor export")
                output.replace(destination)
                published = True
        except Exception:
            if published:
                # Retain files for recovery if the database cannot confirm the commit outcome.
                with suppress(OSError, sqlite3.Error):
                    with self.store.connection() as con:
                        if not con.execute("SELECT id FROM assets WHERE id=?", (aid,)).fetchone():
                            (destination / "film.mp4").unlink(missing_ok=True)
                            (destination / "subtitles.srt").unlink(missing_ok=True)
                            destination.rmdir()
            raise

    def render(self, cut, revision):
        if not EXPORT_LOCK.acquire(blocking=False):
            raise film_error("Another film export is in progress. Try again when it finishes.", "film_busy", 409)
        try:
            export = self.cached(revision)
            if export:
                with self.store.connection() as con:
                    con.execute("BEGIN IMMEDIATE")
                    capture_export(con, "edit", export, "Film editor export")
                return export
            selected = {scene.asset_id for scene in cut.scenes}
            if cut.audio:
                selected.add(cut.audio.asset_id)
            paths = {}
            for source in self.sources():
                if source["id"] in selected:
                    path = self.resolve_media(source["url"])
                    if path is not None:
                        paths[source["id"]] = (path.resolve(), source["mediaType"])
            if paths.keys() != selected:
                raise film_error("A selected file is missing from this project.", "film_source_missing", 404)

            with TemporaryDirectory(prefix=".film-", dir=self.store.root) as directory:
                work = Path(directory)
                output = work / "output"
                output.mkdir()
                receipt = self.renderer.render(cut, paths, work, output)
                movie = output / "film.mp4"
                captions = output / "subtitles.srt"
                has_captions = captions.is_file()
                file_id = new_id()
                url = f"/media/{file_id}"
                result = receipt | {
                    "id": file_id, "revision": revision, "url": url + "/film.mp4",
                    "bytes": movie.stat().st_size, "sha256": content_hash(movie, sync=True),
                    "subtitleUrl": url + "/subtitles.srt" if has_captions else None,
                    "subtitleSha256": content_hash(captions, sync=True) if has_captions else None,
                }
                self.publish(output, result)
            return result
        finally:
            EXPORT_LOCK.release()

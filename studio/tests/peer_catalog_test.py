"""Use only synthetic files in disposable Studio workspaces."""

import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from peer_catalog import MAX_EXTRA_BYTES, extra_rows, extra_snapshot, video_fields
from project_core import MediaService, WorkspaceError
from project_storage import LocalWorkspaces, ProjectMedia
from social_sources import SocialVideos
from store import Store, new_id


PNG = b"\x89PNG\r\n\x1a\n" + bytes(32)
WAV = b"RIFF" + bytes(4) + b"WAVE" + bytes(128)
MP3 = b"ID3" + bytes(128)
MP4 = bytes(4) + b"ftypisom" + bytes(48)
TIME = 1723456789


class PeerCatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        ws = LocalWorkspaces(Store(root / "legacy", root, seed_examples=False), root / "new", root)
        self.film, self.f = ws.open(ws.create("Film", "film").id)
        self.game, self.g = ws.open(ws.create("Game", "game").id)

    @staticmethod
    def add(store, name, data):
        return MediaService(ProjectMedia(store)).import_file(BytesIO(data), len(data), name)

    def soundtrack(self):
        uid = new_id()
        folder = self.f.media / uid
        folder.mkdir()
        (folder / "film.mp4").write_bytes(MP4)
        os.utime(folder / "film.mp4", (TIME, TIME))
        tracks = []
        for name, mime, data in [("soundtrack.wav", "audio/wav", WAV), ("soundtrack.mp3", "audio/mpeg", MP3),
                                 ("music.wav", "audio/wav", WAV), ("script.json", "audio/wav", WAV)]:
            path = folder / name
            path.write_bytes(data)
            os.utime(path, (TIME, TIME))
            tracks.append(dict(file=name, mime=mime, bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
                               url=f"/media/{uid}/{name}"))
        receipt = dict(id=uid, url=f"/media/{uid}/film.mp4", audioExports=tracks,
                       stageArtifacts=[tracks[2]], revision=new_id(), sha256=hashlib.sha256(MP4).hexdigest())
        with self.f.connection() as db:
            db.execute("CREATE TABLE director_state(singleton INTEGER PRIMARY KEY, body TEXT)")
            db.execute("INSERT INTO director_state VALUES(1,?)", (json.dumps({"export": receipt}),))
        return uid

    def test_video_classification_utc_and_no_new_items(self):
        imported = self.add(self.f, "clip.mp4", MP4)
        uid = self.soundtrack()
        with self.f.connection() as db:
            db.execute("UPDATE versions SET created='2025-01-01T02:00:00+02:00'")
            db.execute("CREATE TABLE director_takes(id TEXT,created TEXT)")
            db.execute("INSERT INTO director_takes VALUES('shot','2025-01-01T00:00:01Z')")
        rows = [dict(key=key, kind=key.split(":")[0]) for key in
                ("take:shot", "import:" + imported["revision"], "edit:cut", "video:other")]
        rows.append(dict(key="director:" + uid, kind="director", url=f"/media/{uid}/film.mp4"))
        before = self.f.db.read_bytes()
        result = video_fields(self.film, self.f, rows)
        self.assertEqual(self.f.db.read_bytes(), before)
        self.assertEqual(list(result), [row["key"] for row in rows])
        self.assertEqual([r["category"] for r in result.values()], ["clip", "clip", "full", "clip", "full"])
        self.assertEqual([r["created"] for r in result.values()], [1735689601, 1735689600, 0, 0, TIME])
        self.assertTrue(all(r["media"] == "video" and r["access"] == "download" for r in result.values()))
        self.add(self.g, "intro.mp4", MP4)
        game_rows = SocialVideos(self.game, self.g, None).catalog(ready_only=True)
        item, = video_fields(self.game, self.g, game_rows).values()
        self.assertEqual(item["category"], "game")

    def test_final_audio_only_no_stems_imports_or_unregistered_files(self):
        self.add(self.f, "music.wav", WAV)
        self.add(self.f, "cover.png", PNG)
        self.assertEqual(extra_rows(self.film, self.f), [])
        uid = self.soundtrack()
        before = self.f.db.read_bytes()
        rows = extra_rows(self.film, self.f)
        self.assertEqual(self.f.db.read_bytes(), before)
        self.assertEqual([r["key"] for r in rows], [f"track:{uid}:wav", f"track:{uid}:mp3"])
        for row, data in zip(rows, (WAV, MP3)):
            self.assertEqual((row["stems"], row["media"], row["created"]), (True, "audio", TIME))
            info, stream = extra_snapshot(self.f, row)
            with stream:
                self.assertEqual(stream.read(), data)
            self.assertEqual((info.size, info.digest), (len(data), hashlib.sha256(data).hexdigest()))
            self.assertTrue(info.title.endswith(Path(row["url"]).suffix))

    def test_current_game_image_only_and_project_isolation(self):
        self.add(self.g, "sound.wav", WAV)
        self.add(self.g, "intro.mp4", MP4)
        image = self.add(self.g, "tile.png", PNG)
        edited = MediaService(ProjectMedia(self.g)).edit(
            image["id"], dict(expectedRevision=image["revision"], name="Tile", notes="private"))
        row, = extra_rows(self.game, self.g)
        self.assertEqual(row["key"], "game:" + edited["revision"])
        self.assertEqual((row["media"], row["category"], row["stems"]), ("image", "game", False))
        self.assertNotIn("private", json.dumps(row))
        with self.assertRaises(WorkspaceError):
            extra_rows(self.game, self.f)
        info, stream = extra_snapshot(self.g, row)
        with stream:
            (self.g.media / Path(row["url"]).parent.name / "original.png").write_bytes(b"X" * len(PNG))
            self.assertEqual(stream.read(), PNG)
        self.assertEqual(info.title, "Tile.png")
        self.assertEqual(extra_rows(self.game, self.g), [])

    def test_reject_unsafe_paths_links_magic_digest_and_size(self):
        self.add(self.g, "asset.png", PNG)
        row, = extra_rows(self.game, self.g)
        path = self.g.media / Path(row["url"]).parent.name / "original.png"
        for change in (dict(url=row["url"] + ".html"), dict(url="/media/../original.png"),
                       dict(url=row["url"].replace(".png", ".svg")), dict(bytes=MAX_EXTRA_BYTES + 1),
                       dict(bytes=len(PNG) - 1), dict(sha256="0" * 64), dict(media="audio")):
            with self.subTest(change=change), self.assertRaises(WorkspaceError):
                extra_snapshot(self.g, row | change)
        linked = self.g.root / "linked.png"
        os.link(path, linked)
        with self.assertRaises(WorkspaceError):
            extra_snapshot(self.g, row)
        linked.unlink()
        path.write_bytes(b"<script>" + bytes(len(PNG) - 8))
        with self.assertRaises(WorkspaceError):
            extra_snapshot(self.g, row | dict(sha256=hashlib.sha256(path.read_bytes()).hexdigest()))

    def test_removed_or_redirected_after_listing(self):
        self.add(self.g, "asset.png", PNG)
        row, = extra_rows(self.game, self.g)
        path = self.g.media / Path(row["url"]).parent.name / "original.png"
        original = Path.lstat

        def reparse(current):
            if current == path.parent:
                return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            return original(current)

        with patch.object(Path, "lstat", reparse):
            with self.assertRaises(WorkspaceError):
                extra_snapshot(self.g, row)
        path.unlink()
        with self.assertRaises(WorkspaceError):
            extra_snapshot(self.g, row)
        self.assertEqual(extra_rows(self.game, self.g), [])

    def test_unapproved_or_unpinned_game_versions_are_excluded(self):
        asset, revision = self.g.create(1, "Game"), new_id()
        folder = self.g.media / revision
        folder.mkdir()
        (folder / "preview.png").write_bytes(PNG)
        data = dict(kind="image", url=f"/media/{revision}/preview.png", size=len(PNG),
                    sha256=hashlib.sha256(PNG).hexdigest())
        self.g.save(asset, None, revision, "Game", data)
        self.assertEqual(extra_rows(self.game, self.g), [])
        self.g.history_action("approve", asset, revision, revision)
        row, = extra_rows(self.game, self.g)
        self.assertEqual(row["key"], "game:" + revision)
        version = new_id()
        self.g.save(asset, revision, version, "Game", dict(kind="image", url=f"/media/{version}/preview.png"))
        self.g.history_action("approve", asset, version, version)
        self.assertEqual(extra_rows(self.game, self.g), [])


if __name__ == "__main__":
    unittest.main()

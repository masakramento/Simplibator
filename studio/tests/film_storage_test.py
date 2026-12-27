"""Regression tests for publication and reuse of a local Film export."""

from contextlib import contextmanager
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from film_storage import FilmFiles, content_hash
from store import Store, new_id


class FilmStorageTests(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.store = Store(self.root, self.root, seed_examples=False)
        self.film = FilmFiles(self.store, self.resolve, None)

    def resolve(self, url):
        path = self.root / url.lstrip("/")
        return path if path.is_file() else None

    def receipt(self):
        output = self.root / "staging"
        output.mkdir()
        movie = output / "film.mp4"
        movie.write_bytes(b"movie")
        subtitles = output / "subtitles.srt"
        subtitles.write_bytes(b"caption")
        file_id = new_id()
        url = f"/media/{file_id}"
        return output, {
            "id": file_id, "revision": new_id(), "url": url + "/film.mp4",
            "subtitleUrl": url + "/subtitles.srt", "bytes": movie.stat().st_size,
            "sha256": content_hash(movie), "subtitleSha256": content_hash(subtitles),
        }

    def test_equal_size_corruption_invalidates_cached_export(self):
        output, receipt = self.receipt()
        self.film.publish(output, receipt)
        self.assertEqual(self.film.cached(receipt["revision"]), receipt)
        subtitles = self.resolve(receipt["subtitleUrl"])
        subtitles.write_bytes(b"corrupt")
        self.assertIsNone(self.film.cached(receipt["revision"]))
        subtitles.write_bytes(b"caption")
        self.resolve(receipt["url"]).write_bytes(b"wrong")
        self.assertIsNone(self.film.cached(receipt["revision"]))

    def test_uncommitted_publication_cleans_up_its_files(self):
        output, receipt = self.receipt()
        connect = self.store.connection
        pending = True

        @contextmanager
        def fail_first_commit():
            nonlocal pending
            with connect() as connection:
                yield connection
                if pending:
                    pending = False
                    raise sqlite3.OperationalError("simulated failed commit")

        self.store.connection = fail_first_commit
        with self.assertRaises(sqlite3.OperationalError):
            self.film.publish(output, receipt)
        self.assertFalse((self.store.media / receipt["id"]).exists())
        self.assertIsNone(self.film.read()["export"])


if __name__ == "__main__":
    unittest.main()

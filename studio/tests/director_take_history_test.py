"""Director history API, with real project databases and a disposable loopback server."""
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import server
from director_core import Plan, timed_script
from director_storage import DirectorFiles
from project_storage import LocalWorkspaces
from store import Store, now


class TakeHistoryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        ws = LocalWorkspaces(Store(root / "legacy", root, seed_examples=False), root / "work", root)
        self.film, self.other = (ws.create(name, "film") for name in ("One", "Two"))
        self.files = DirectorFiles(ws.open(self.film.id)[1])
        self.peer = DirectorFiles(ws.open(self.other.id)[1])
        plan = Plan.parse({"title": "Shared shot IDs", "shots": timed_script("0-2 | Rain.\n2-4 | Sun.")})
        self.shot, self.neighbor = (s.id for s in plan.shots)
        for repo in (self.files, self.peer):
            repo.save_plan(plan, None)

        app = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.addCleanup(app.server_close)
        self.port = app.server_port
        self.enterContext(patch.object(server, "PORT", self.port))
        self.enterContext(patch.object(server.Handler, "log_request", lambda *args: None))
        app.workspaces = ws
        app.director_lane = server.DirectorLane()
        app.director_engine = app.director_planner = app.director_media = None
        thread = Thread(target=app.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(app.shutdown)

    def publish(self, repo, shot):
        uid = uuid4().hex
        take = {"id": uid, "shotId": shot, "url": f"/media/{uid}/clip.mp4",
                "first": {"url": f"/media/{uid}/first.png"}, "engine": {"private": True}}
        with repo.staging() as work:
            folder = work / "take"
            folder.mkdir()
            (folder / "clip.mp4").write_bytes(b"fixture")
            repo.publish_take(folder, take, repo.snapshot()[0]["revision"])
        return uid

    def request(self, project, query, expected=200):
        client = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            client.request("GET", f"{project.prefix}/api/director/takes?{query}")
            response = client.getresponse()
            body = json.loads(response.read())
            self.assertEqual(response.status, expected, body)
            return body
        finally:
            client.close()

    def test_paging_survives_a_new_render_without_reselecting_or_skipping_takes(self):
        query = f"shot={self.shot}"
        self.assertEqual(self.request(self.film, query), {"takes": []})
        oldest = self.publish(self.files, self.shot)
        neighbor = self.publish(self.files, self.neighbor)
        peer = self.publish(self.peer, self.shot)
        # Fill two pages in one transaction. Timestamps intentionally tie.
        ids = [uuid4().hex for _ in range(399)]
        stamp = now()
        with self.files.store.connection() as con:
            con.executemany("INSERT INTO director_takes VALUES (?,?,?,?)", [
                (uid, self.shot, json.dumps({"id": uid, "shotId": self.shot, "engine": {"private": True}}), stamp)
                for uid in ids])
        newest = self.publish(self.files, self.shot)
        saved = self.files.snapshot()
        untouched = self.peer.snapshot()
        first = self.request(self.film, query)
        self.assertEqual(self.files.snapshot(), saved)
        self.assertEqual(len(first["takes"]), 200)
        self.assertEqual(first["nextBefore"], first["takes"][-1]["id"])
        self.assertEqual(first["takes"][0]["url"], f"{self.film.prefix}/media/{newest}/clip.mp4")
        self.assertEqual(first["takes"][0]["first"]["url"], f"{self.film.prefix}/media/{newest}/first.png")
        self.assertEqual([x["id"] for x in first["takes"]], [x["id"] for x in self.files.takes(self.shot)])

        later = self.publish(self.files, self.shot)
        selected = self.files.snapshot()
        second = self.request(self.film, query + "&before=" + first["nextBefore"])
        self.assertEqual(len(second["takes"]), 200)
        self.assertEqual(second["nextBefore"], second["takes"][-1]["id"])
        third = self.request(self.film, query + "&before=" + second["nextBefore"])
        self.assertEqual(set(third), {"takes"})
        takes = first["takes"] + second["takes"] + third["takes"]
        self.assertEqual([row["id"] for row in takes], [newest, *reversed(ids), oldest])
        self.assertTrue(all(row["shotId"] == self.shot and not {"engine", "rowid"} & row.keys() for row in takes))
        self.assertEqual(self.request(self.film, query + "&before=" + oldest), {"takes": []})
        exact = self.request(self.film, query + "&before=" + ids[199])
        self.assertEqual(len(exact["takes"]), 200)
        self.assertEqual(set(exact), {"takes"})
        self.assertEqual(self.request(self.film, query)["takes"][0]["id"], later)
        self.assertEqual(self.request(self.film, f"shot={self.neighbor}")["takes"][0]["id"], neighbor)
        self.assertEqual(self.request(self.other, query)["takes"][0]["id"], peer)
        self.assertEqual(self.files.snapshot(), selected)
        self.assertEqual(self.peer.snapshot(), untouched)

    def test_invalid_or_foreign_cursor_cannot_expose_another_take(self):
        mine = self.publish(self.files, self.shot)
        other_shot = self.publish(self.files, self.neighbor)
        other_film = self.publish(self.peer, self.shot)
        before = self.files.snapshot(), self.peer.snapshot()
        query = f"shot={self.shot}&before="
        missing = self.request(self.film, query + uuid4().hex, 404)
        self.assertEqual(missing["code"], "director_take")
        for cursor in (other_shot, other_film):
            self.assertEqual(self.request(self.film, query + cursor, 404), missing)
        self.assertEqual(self.request(self.other, query + mine, 404), missing)
        for invalid in ("", "12", "f" * 31, "z" * 32, mine + "&before=" + mine, mine + "&shot=" + self.neighbor):
            with self.subTest(cursor=invalid):
                self.assertNotIn("takes", self.request(self.film, query + invalid, 400))
        self.assertEqual((self.files.snapshot(), self.peer.snapshot()), before)


if __name__ == "__main__":
    unittest.main()

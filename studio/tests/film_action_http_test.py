"""Use the real Director lane and two project stores. Only rendering and decoding are fixtures."""
import json
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
import sys
import tempfile
from threading import Thread
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import server
from director_core import Plan, timed_script
from director_engine import LtxDirector
from director_storage import DirectorFiles
from film_action_engine import ActionEngine
from project_storage import LocalWorkspaces
from store import Store


def render(engine, work, take_id, shot, style, first, last, **kwargs):
    (work / "clip.mp4").write_bytes(take_id.encode())
    recipe = engine.recipe.receipt() if isinstance(engine, ActionEngine) else None
    return dict(seed=32, elapsedSeconds=0.25, profile="fixture", takeWorkflow=recipe)


def inspect(path, frames, work, **kwargs):
    for side in ("first", "last"):
        (work / (side + ".png")).write_bytes(b"fixture")
    return dict(frames=frames, fps=24)


class SwitchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        ws = LocalWorkspaces(Store(base / "legacy", base, seed_examples=False), base / "work", base)
        self.a, self.b = (ws.create(k, "film") for k in ("Target", "Control"))
        self.one, self.two = (DirectorFiles(ws.open(k.id)[1]) for k in (self.a, self.b))
        plan = Plan.parse(dict(title="Two shots", shots=timed_script("0-2 | Run.\n2-4 | Jump.")))
        self.shot, self.next = (s.id for s in plan.shots)
        for repo in (self.one, self.two):
            repo.save_plan(plan, None)
        self.rev = self.one.snapshot()[0]["revision"]
        app = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.port = app.server_port
        self.addCleanup(app.server_close)
        self.enterContext(patch.object(server, "PORT", self.port))
        self.enterContext(patch.object(server.Handler, "log_request", lambda *args: None))
        app.workspaces = ws
        app.recovery = False
        app.director_lane = server.DirectorLane()
        app.director_planner = None
        app.director_engine = LtxDirector()
        app.director_media = SimpleNamespace(film=None, inspect_take=inspect, difference=lambda *a: 0.02)
        for cls in (ActionEngine, LtxDirector):
            self.enterContext(patch.object(cls, "available", lambda self: None))
            self.enterContext(patch.object(cls, "render", render))
        thread = Thread(target=app.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(app.shutdown)

    def send(self, model=None, status=202):
        client = HTTPConnection("127.0.0.1", self.port, timeout=5)
        body = dict(shot=self.shot, keepEnd=False, expectedRevision=self.rev)
        if model:
            body["takeWorkflow"] = dict(model=model, preset="combined")
        try:
            path = "/api/director/generate-take" if model else "/api/director/generate"
            client.request("POST", self.a.prefix + path, json.dumps(body),
                           {"Content-Type": "application/json"})
            response = client.getresponse()
            data = json.loads(response.read())
            self.assertEqual(response.status, status, data)
        finally:
            client.close()
        if status != 202:
            return
        for _ in range(120):
            state, job = self.one.snapshot()
            if job and job["state"] not in {"running", "stopping"}:
                self.assertEqual(job["state"], "completed", job)
                self.assertEqual(state["revision"], self.rev)
                return state["takes"][self.shot]["id"]
            time.sleep(.025)
        self.fail("Director fixture timeout")

    def test_workflow_route_never_falls_back_to_saved_model(self):
        client = HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(client.close)
        body = dict(shot=self.shot, expectedRevision=self.rev)
        client.request("POST", self.a.prefix + "/api/director/generate-take", json.dumps(body),
                       {"Content-Type": "application/json"})
        response = client.getresponse()
        self.assertEqual(response.status, 422)
        self.assertEqual(json.loads(response.read())["code"], "action_missing")
        self.assertEqual(self.one.takes(self.shot), [])

    def test_change_model_after_generation(self):
        baseline = self.two.snapshot()
        self.send("invalid", 422)
        ids = [self.send(key) for key in (None, "h3", "ltx", None)]
        self.assertEqual(len(set(ids)), 4)
        self.assertEqual(len(self.one.takes(self.shot)), 4)
        self.assertEqual(self.one.takes(self.next), [])
        self.assertEqual(self.two.snapshot(), baseline)
        for uid, model in zip(ids, (None, "h3", "ltx", None)):
            value = self.one.take(uid)["engine"]["takeWorkflow"]
            self.assertEqual(value and value["model"], model)


if __name__ == "__main__":
    unittest.main()

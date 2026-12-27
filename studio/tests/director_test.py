"""Director dependency, isolation, pause and failure tests with a deterministic test engine."""
from pathlib import Path
import sys
import tempfile
from threading import Event
from time import monotonic, sleep
import unittest
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from director import Director, DirectorLane
from director_core import Plan, timed_script
from director_storage import DirectorFiles
from project_core import MediaService, WorkspaceError
from project_storage import ProjectMedia
from store import Conflict, Store
from io import BytesIO

PNG = b"\x89PNG\r\n\x1a\n"


class Fixture:
    fail = False
    stall = False

    def __init__(self):
        self.entered, self.release = Event(), Event()
        self.calls = []

    def available(self):
        pass

    def render(self, out, take_id, shot, style, first, last):
        self.calls.append((shot.id, first.sha256 if first else None, last.sha256 if last else None))
        if self.stall:
            self.entered.set()
            assert self.release.wait(3)
        if self.fail:
            raise RuntimeError("Test failure")
        (out / "clip.mp4").write_bytes((shot.prompt + take_id).encode())
        return {"seed": 1, "elapsedSeconds": 0.1}

    def inspect_take(self, path, expected, work):
        self.frame(path, 1, work / "first.png")
        self.frame(path, expected, work / "last.png")
        return {"frames": expected, "fps": 24}

    def frame(self, path, index, image):
        image.write_bytes(PNG + str(index).encode() + path.read_bytes())

    def difference(self, a, b, work):
        return 0.05

    def render_export(self, cut, paths, work, output):
        (output / "film.mp4").write_bytes(b"fixture")
        return {"frames": cut.frames}


class Media:
    def __init__(self, x):
        self.x = x
        self.frame, self.inspect_take, self.difference, self.render = x.frame, x.inspect_take, x.difference, x.render_export


class DirectorTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        store = Store(base / "one", base, seed_examples=False)
        self.other = DirectorFiles(Store(base / "two", base, seed_examples=False))
        self.files = DirectorFiles(store)
        self.engine = Fixture()
        self.lane = DirectorLane()
        self.d = Director("one", self.files, self.engine, Media(self.engine), None, self.lane)
        self.shots = timed_script("00:00-00:06 | Move.\n00:06-00:12 | Wave.\n00:12-00:18 | Stop.")
        self.frame = MediaService(ProjectMedia(store)).import_file(BytesIO(PNG+b"frame"), 13, "approved.png")
        self.ref = {"asset": self.frame["id"], "revision": self.frame["revision"]}

    def plan(self, **kw):
        return {"title": "Director test", "style": "Daylight", "shots": self.shots, **kw}

    def save(self, data, revision=None):
        return self.d.save({"plan": data, "expectedRevision": revision})

    def wait(self):
        deadline = monotonic() + 6
        while monotonic() < deadline:
            value = self.d.read()
            if value["run"]["state"] not in {"running","stopping"} and self.lane.active is None:
                return value
            sleep(.02)
        self.fail("Director queue did not converge")

    def test_exact_timeline(self):
        plan = Plan.parse({"title": "Long film", "shots": timed_script("\n".join(
            f"{i*6}-{(i+1)*6} | Action {i}." for i in range(50)))})
        self.assertEqual(plan.frames, 7200)
        for value in ("0-3 | Walk.\n4-6 | Jump.", "0-3 | Walk.\n2-4 | Jump.", "0-9 | Too long.", "Hello"):
            with self.assertRaises(WorkspaceError):
                timed_script(value)

    def test_chain_rerun_resume_and_isolation(self):
        self.shots[0]["first"] = self.ref
        self.shots[2]["first"] = self.ref
        value = self.save(self.plan())
        rev = value["revision"]
        self.d.start({"expectedRevision":rev}, "render")
        initial = self.wait()
        A, B, C = [row["take"] for row in initial["shots"]]
        self.assertTrue(initial["exportCurrent"])
        self.assertEqual(initial["export"]["frames"], 18*24)
        self.assertEqual(A["last"]["sha256"], B["start"]["sha256"])
        self.assertEqual(B["start"]["takeId"], A["id"])
        self.assertEqual(self.engine.calls[1][1], A["last"]["sha256"])
        self.assertIsNone(self.other.snapshot()[0]["plan"])
        with self.assertRaises(WorkspaceError):
            self.other.take(A["id"])
        with self.assertRaises(WorkspaceError):
            self.other.save_plan(Plan.parse(self.plan()), None)

        # Caption edits only invalidate the export.
        self.shots[1]["caption"] = "One subtitle."
        captioned = self.save(self.plan(), rev)
        self.assertTrue(all(x["state"]=="ready" for x in captioned["shots"]))
        self.d.start({"expectedRevision":captioned["revision"]}, "render")
        captioned = self.wait()
        self.assertEqual(len(self.engine.calls), 3)
        self.assertNotEqual(captioned["export"]["id"], initial["export"]["id"])

        self.shots[0]["prompt"] = "An edited quick hop."
        edited = self.save(self.plan(), captioned["revision"])
        self.assertEqual([x["state"] for x in edited["shots"]], ["edited","boundary","ready"])
        rev = edited["revision"]
        self.d.start({"expectedRevision":rev, "shot":A["shotId"], "keepEnd":True}, "render")
        rerun = self.wait()
        updated = rerun["shots"][0]["take"]
        self.assertEqual(self.engine.calls[-1][2], A["last"]["sha256"])
        self.assertEqual(rerun["shots"][2]["take"]["id"], C["id"])
        self.assertEqual(rerun["shots"][1]["take"]["id"], B["id"])
        self.assertEqual(rerun["shots"][1]["state"], "boundary")
        self.assertFalse(rerun["exportCurrent"])
        with self.assertRaises(WorkspaceError):
            self.d.start({"expectedRevision":rev}, "export")
        with self.assertRaises(Conflict):
            self.d.accept({"expectedRevision":rev,"shot":B["shotId"],"take":B["id"],"previousTake":A["id"]})
        accepted = self.d.accept({"expectedRevision":rev,"shot":B["shotId"],"take":B["id"],"previousTake":updated["id"]})
        self.assertEqual(accepted["shots"][1]["state"], "accepted")
        self.assertEqual({x["id"] for x in self.files.takes(A["shotId"])}, {A["id"], updated["id"]})
        frame = self.d.capture({"take": A["id"], "index": A["frames"]-1})["asset"]
        self.assertEqual(frame["sha256"], A["last"]["sha256"])

    def test_pause_between_shots_keeps_completed_take(self):
        rev = self.save(self.plan())["revision"]
        self.engine.stall = True
        first = self.d.start({"expectedRevision":rev}, "render")
        self.assertTrue(self.engine.entered.wait(2))
        with self.assertRaises(WorkspaceError):
            self.save(self.plan(), rev)
        self.d.pause({"run":first["run"]["id"]})
        self.engine.stall = False
        self.engine.release.set()
        stopped = self.wait()
        self.assertEqual(stopped["run"]["state"], "paused")
        self.assertEqual(len(self.engine.calls), 1)
        self.d.start({"expectedRevision":rev}, "render")
        initial = self.wait()
        self.assertEqual(len(self.engine.calls), 3)
        self.assertEqual(initial["shots"][0]["take"]["id"], stopped["shots"][0]["take"]["id"])
        self.assertTrue(initial["exportCurrent"])

    def test_failed_rerun_preserves_active_take_and_export(self):
        rev = self.save(self.plan())["revision"]
        self.d.start({"expectedRevision":rev}, "render")
        initial = self.wait()
        self.engine.fail = True
        with patch("director.traceback.print_exc"):
            self.d.start({"expectedRevision":rev, "shot":self.shots[0]["id"]}, "render")
            failed = self.wait()
        self.assertEqual(failed["run"]["state"], "error")
        self.assertEqual(failed["export"], initial["export"])
        self.assertEqual(failed["shots"], initial["shots"])

    def test_recover_stale_run(self):
        rev = self.save(self.plan())["revision"]
        self.files.create_job({"id":uuid4().hex,"state":"running","done":0}, rev)
        self.assertEqual(self.d.read()["run"]["state"], "paused")


if __name__ == "__main__":
    unittest.main()

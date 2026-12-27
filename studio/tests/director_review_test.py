"""Quality gates with deterministic fixtures; no model or external inference."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import director_test as fixtures
from director import Director, DirectorLane
from director_review import quality
from director_storage import DirectorFiles
from project_core import WorkspaceError
from store import Conflict


class ReviewTest(unittest.TestCase):
    setUp = fixtures.DirectorTest.setUp
    plan = fixtures.DirectorTest.plan
    save = fixtures.DirectorTest.save
    wait = fixtures.DirectorTest.wait

    def args(self):
        value = self.d.read()
        return {"expectedRevision": value["revision"], "expectedReviewRevision": value["review"]["revision"]}

    def enable(self):
        self.d.review_mode(self.args() | {"enabled": True})

    def review(self, index, verdict="approved"):
        row = self.d.read()["shots"][index]
        return self.d.review_take(self.args() | {"shot": row["id"], "take": row["take"]["id"],
            "verdict": verdict, "reasons": ["identity"] if verdict == "rejected" else [], "note": "Owner review"})

    def render(self):
        self.d.start(self.args(), "render")
        return self.wait()

    def test_selective_retry_gate_history_reopen_and_other_project(self):
        self.save(self.plan())
        initial = self.render()  # Legacy export remains available throughout review/retry.
        original = [row["take"] for row in initial["shots"]]
        other = self.other.snapshot()
        self.enable()
        self.assertFalse(self.d.read()["exportCurrent"])
        self.review(0)
        self.review(1, "rejected")
        before = self.review(2)
        with self.assertRaises(WorkspaceError):
            self.d.start(self.args(), "export")
        self.d.start(self.args(), "retry-rejected")
        after = self.wait()
        self.assertEqual([call[0] for call in self.engine.calls], [s["id"] for s in self.shots] + [self.shots[1]["id"]])
        self.assertEqual(after["run"]["phase"], "review")
        self.assertEqual(after["run"]["selection"], [self.shots[1]["id"]])
        self.assertEqual(after["export"], initial["export"])
        self.assertEqual(after["shots"][0]["take"], original[0])
        self.assertEqual(after["shots"][2]["take"], original[2])
        self.assertEqual([r["quality"]["state"] for r in after["shots"]], ["approved", "pending", "approved"])
        self.assertEqual(after["shots"][2]["state"], "boundary")
        self.assertEqual(self.other.snapshot(), other)
        self.assertEqual(self.files.take(original[1]["id"])["sha256"], original[1]["sha256"])
        self.assertEqual(self.files.review_history(original[1]["id"])[0]["verdict"], "rejected")
        self.d = Director("one", DirectorFiles(self.files.store), self.engine, fixtures.Media(self.engine), None, DirectorLane())
        self.lane = self.d.lane
        self.assertEqual(self.d.read()["review"], after["review"])
        self.assertFalse(self.d.read()["review"]["aiAvailable"])
        self.review(1)
        value = self.d.read()
        B, C = value["shots"][1:]
        self.d.accept({"expectedRevision": value["revision"], "shot": C["id"], "take": C["take"]["id"], "previousTake": B["take"]["id"]})
        self.d.start(self.args(), "export")
        finished = self.wait()
        self.assertTrue(finished["exportCurrent"])
        self.assertEqual(len(finished["export"]["qualityReview"]["records"]), 3)
        self.assertEqual(len(self.engine.calls), 4)

    def test_draft_stops_before_assembly_and_caption_preserves_review(self):
        self.save(self.plan())
        self.enable()
        draft = self.render()
        self.assertIsNone(draft["export"])
        self.assertEqual(draft["run"]["phase"], "review")
        self.review(0)
        self.shots[0]["caption"] = "Subtitle only"
        edited = self.save(self.plan(), draft["revision"])
        self.assertEqual(edited["shots"][0]["quality"]["state"], "approved")
        self.shots[0]["prompt"] = "New movement"
        changed = self.save(self.plan(), edited["revision"])
        self.assertEqual(changed["shots"][0]["quality"]["state"], "pending")
        with self.assertRaises(WorkspaceError):
            self.review(0)

    def test_stale_review_take_hash_and_busy_rejected(self):
        self.save(self.plan())
        self.render()
        self.enable()
        old = self.args()
        self.review(0)
        with self.assertRaises(Conflict):
            self.d.review_mode(old | {"enabled": False})
        row = self.d.read()["shots"][0]
        with self.assertRaises(WorkspaceError):
            self.d.review_take(self.args() | {"shot": row["id"], "take": uuid4().hex, "verdict": "approved"})
        self.engine.stall = True
        self.d.start(self.args() | {"shot": row["id"]}, "render")
        self.assertTrue(self.engine.entered.wait(2))
        try:
            with self.assertRaises(WorkspaceError):
                self.d.review_mode(self.args() | {"enabled": False})
        finally:
            self.engine.release.set()
        self.wait()
        row = self.d.read()["shots"][0]
        self.files.path(row["take"]["url"]).write_bytes(b"tampered")
        with self.assertRaises(WorkspaceError):
            self.review(0)

    def test_review_race_cannot_start_job_and_history_is_immutable(self):
        self.save(self.plan())
        self.render()
        self.enable()
        before = self.d.read()
        self.review(0, "rejected")
        self.review(0)
        with self.assertRaises(Conflict):
            self.files.create_job({"id": uuid4().hex, "state": "running", "reviewRevision": before["review"]["revision"]},
                before["revision"], {row["id"]: row["take"]["id"] for row in before["shots"]})
        history = self.files.review_history(before["shots"][0]["take"]["id"])
        self.assertEqual([r["verdict"] for r in history], ["approved", "rejected"])
        self.assertEqual(history[0]["sha256"], before["shots"][0]["take"]["sha256"])
        with self.assertRaises(WorkspaceError):
            self.other.review_history(before["shots"][0]["take"]["id"])

    def test_external_batch_retry_is_rejected_before_prepare(self):
        self.save(self.plan())
        self.render()
        self.enable()
        self.review(0, "rejected")
        stages = SimpleNamespace(settings={"video": {"enabled": True, "template": "ltx-api"}},
            shot_signature=lambda shot, style, value: value, export_signature=lambda: None, prepare=Mock())
        self.d.stages = stages
        with self.assertRaises(WorkspaceError) as caught:
            self.d.start(self.args(), "retry-rejected")
        self.assertEqual(caught.exception.code, "director_review_local")
        stages.prepare.assert_not_called()
        self.assertEqual(len(self.engine.calls), 3)

    def test_approval_is_bound_to_the_exact_take_digest(self):
        self.save(self.plan())
        self.render()
        self.enable()
        approved = self.review(0)["shots"][0]
        take, record = approved["take"], approved["quality"]["record"]
        self.assertEqual(record["sha256"], take["sha256"])
        records = {take["id"]: record}
        self.assertEqual(quality(take, take["signature"], records)["state"], "approved")
        changed_digest = {**take, "sha256": "0" * 64}
        self.assertEqual(quality(changed_digest, take["signature"], records)["state"], "pending")
        legacy_record = {key: value for key, value in record.items() if key != "sha256"}
        self.assertEqual(quality(take, take["signature"], {take["id"]: legacy_record})["state"], "pending")

    def test_failed_retry_preserves_take_review_export_and_other_project(self):
        self.save(self.plan())
        self.render()
        self.enable()
        self.review(0)
        self.review(1, "rejected")
        before = self.review(2)
        other = self.other.snapshot()
        self.engine.fail = True
        with patch("director.traceback.print_exc"):
            self.d.start(self.args(), "retry-rejected")
            failed = self.wait()
        self.assertEqual(failed["run"]["state"], "error")
        self.assertEqual(failed["shots"], before["shots"])
        self.assertEqual(failed["export"], before["export"])
        self.assertEqual(failed["review"], before["review"])
        self.assertFalse(failed["exportCurrent"])
        self.assertEqual(self.other.snapshot(), other)
        self.assertEqual([call[0] for call in self.engine.calls[3:]], [self.shots[1]["id"]])

    def test_pause_and_recovery_retry_only_remaining_rejected_takes(self):
        self.save(self.plan())
        self.render()
        self.enable()
        self.review(0, "rejected")
        self.review(1, "rejected")
        before = self.review(2)
        other = self.other.snapshot()
        self.engine.stall = True
        running = self.d.start(self.args(), "retry-rejected")
        self.assertTrue(self.engine.entered.wait(2))
        try:
            self.d.pause({"run": running["run"]["id"]})
        finally:
            self.engine.stall = False
            self.engine.release.set()
        paused = self.wait()
        self.assertEqual(paused["run"]["state"], "paused")
        self.assertEqual([row["quality"]["state"] for row in paused["shots"]], ["pending", "rejected", "approved"])
        self.assertEqual([call[0] for call in self.engine.calls[3:]], [self.shots[0]["id"]])
        self.assertEqual(paused["shots"][1]["take"], before["shots"][1]["take"])
        self.assertEqual(paused["shots"][2]["take"], before["shots"][2]["take"])

        # A persisted running row models process loss after queue creation and
        # before another render. No real process or model is terminated here.
        self.files.create_job({"id": uuid4().hex, "state": "running", "done": 0,
            "reviewRevision": paused["review"]["revision"], "selection": [self.shots[1]["id"]]},
            paused["revision"], {row["id"]: row["take"]["id"] for row in paused["shots"]})
        self.d = Director("one", DirectorFiles(self.files.store), self.engine, fixtures.Media(self.engine), None, DirectorLane())
        self.lane = self.d.lane
        recovered = self.d.read()
        self.assertEqual(recovered["run"]["state"], "paused")
        self.assertEqual(recovered["shots"], paused["shots"])
        self.d.start(self.args(), "retry-rejected")
        retried = self.wait()
        self.assertEqual(retried["run"]["selection"], [self.shots[1]["id"]])
        self.assertEqual([call[0] for call in self.engine.calls[3:]], [self.shots[0]["id"], self.shots[1]["id"]])
        self.assertEqual(retried["shots"][0]["take"], paused["shots"][0]["take"])
        self.assertEqual(retried["shots"][2]["take"], before["shots"][2]["take"])
        self.assertEqual(retried["export"], before["export"])
        self.assertEqual(self.other.snapshot(), other)
        with self.assertRaises(WorkspaceError):
            self.d.start(self.args(), "export")


if __name__ == "__main__":
    unittest.main()

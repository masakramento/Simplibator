"""Draft review keeps paid assembly consent separate; network calls are forbidden."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import stage_commercial_test as fixtures
from project_core import WorkspaceError
from stage_pipeline import StagePipeline


class ReviewStageTest(unittest.TestCase):
    setUp = fixtures.ReviewAuthorityTest.setUp
    enable = fixtures.ReviewAuthorityTest.enable

    def test_draft_consent_covers_video_only_and_cannot_authorize_assembly(self):
        self.enable("video", "ltx-api")
        self.enable("voice", "azure-api")
        self.repo.update_review(self.rev, None, enabled=True)
        pipeline = StagePipeline(self.project, self.repo)
        preview = pipeline.preview(fixtures.Pending(), {"operation": "render", "request": self.options})
        self.assertEqual([row["stage"] for row in preview["stages"]], ["video"])
        self.assertEqual(preview["stages"][0]["calls"], 2)
        export = pipeline.preview(fixtures.Pending(), {"operation": "export", "request": self.options})
        self.assertEqual([row["stage"] for row in export["stages"]], ["voice"])
        with self.assertRaises(WorkspaceError):
            pipeline.authorize(fixtures.Pending(), "export", self.options | {
                "consent": {"token": preview["token"], "transfer": True, "costs": True}})
        pipeline.authorize(fixtures.Pending(), "export", self.options | {
            "consent": {"token": export["token"], "transfer": True, "costs": True}})
        self.assertEqual(pipeline.allowance, {"voice": 1})
        self.offline.assert_not_called()

    def test_post_inputs_are_checked_only_when_assembly_will_run(self):
        self.repo.update_review(self.rev, None, enabled=True)
        state, _ = self.repo.snapshot()
        pipeline = StagePipeline(self.project, self.repo)
        director = fixtures.Pending()
        director.media = SimpleNamespace(film=object())
        with patch("stage_pipeline.check_stage_inputs") as check:
            pipeline.prepare(director, self.options, "render", self.plan, state, None, False)
            check.assert_not_called()
            pipeline.prepare(director, self.options, "export", self.plan, state, None, False)
            check.assert_called_once()
        self.offline.assert_not_called()

    def test_disabling_review_restores_legacy_video_and_assembly_preflight(self):
        self.enable("video", "ltx-api")
        self.enable("voice", "azure-api")
        self.repo.update_review(self.rev, None, enabled=True)
        state, _ = self.repo.snapshot()
        self.repo.update_review(self.rev, state["review"]["revision"], enabled=False)
        preview = StagePipeline(self.project, self.repo).preview(fixtures.Pending(), {
            "operation": "render", "request": self.options})
        self.assertEqual({row["stage"] for row in preview["stages"]}, {"video", "voice"})
        self.offline.assert_not_called()


if __name__ == "__main__":
    unittest.main()

"""Local character adapter data stays in local LTX jobs across review and generation."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from project_core import WorkspaceError
from stage_pipeline import READY, StagePipeline


class LocalAdapterStages(unittest.TestCase):
    def test_scope_applies_to_pending_shots_only_before_review_and_prepare(self):
        stage=object.__new__(StagePipeline)
        stage.settings={"video":{"template":"ltx-api"}}
        actor=SimpleNamespace(id="actor",adapter={"id":"private"})
        plain=SimpleNamespace(id="plain")
        plan=SimpleNamespace(shots=(actor,plain))
        state=[{"state":"pending"},{"state":"pending"}]
        director=SimpleNamespace(shot_rows=lambda plan,state:state)
        with self.assertRaisesRegex(WorkspaceError,"local LTX character adapter"):
            stage.affected(director,"generate",plan,state,None)
        self.assertEqual(stage.affected(director,"generate",plan,state,"plain"),[plain])
        state[0]={"state":next(iter(READY))}
        self.assertEqual(stage.affected(director,"generate",plan,state,None),[plain])
        with self.assertRaises(WorkspaceError):
            stage.affected(director,"generate",plan,state,"actor")
        self.assertEqual(stage.affected(director,"export",plan,state,None),[])
        for template in ("ltx-default","ltx-custom"):
            stage.settings["video"]["template"]=template
            self.assertEqual(stage.affected(director,"generate",plan,state,"actor"),[actor])


if __name__=="__main__":
    unittest.main()

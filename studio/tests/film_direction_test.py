"""Production modes preserve existing projects, render bindings and approval scope."""
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from director_core import Plan, Shot, stable_hash, timed_script
from director_storage import DirectorFiles
from film_direction_routes import get_direction, post_direction
from film_clip_master import timestamp
from project_core import WorkspaceError
from stage_pipeline import StagePipeline
from store import Store


class DirectingTest(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root=Path(temp.name)
        self.films=[]
        for name in ("one","two"):
            repo=DirectorFiles(Store(root/name, root, seed_examples=False))
            self.films.append(SimpleNamespace(scope=name, repo=repo, stages=StagePipeline(name,repo)))
        self.a,self.b=self.films

    def test_mode_preferences_isolation_stale_writes_and_reopening(self):
        self.assertEqual(get_direction(self.a)["selected"],"cartoon")
        updated=post_direction(self.a,"/settings",{"selected":"film","expectedRevision":None,"profile":{"provider":"ollama"}})
        self.assertEqual(updated["profiles"]["film"]["provider"],"ollama")
        with self.assertRaises(WorkspaceError):
            post_direction(self.a,"/settings",{"selected":"clip","expectedRevision":None})
        self.assertIsNone(get_direction(self.b)["revision"])
        later=post_direction(self.a,"/settings",{"selected":"clip","expectedRevision":updated["revision"]})
        self.assertEqual(later["profiles"]["film"]["provider"],"ollama")
        self.assertEqual(get_direction(self.a)["selected"],"clip")
        self.assertIsNone(self.a.repo.snapshot()[0]["revision"])

    def test_legacy_take_and_override_keys_match_old_contract(self):
        old=Shot.parse(timed_script("0-2 | Lift the cup.")[0])
        self.assertEqual(old.key("day"),stable_hash(["ltx25-director-576-v1","day",2,old.prompt,None,None,None]))
        self.assertFalse({"direction","treatment","clipAudio"} & old.dto().keys())
        override=Shot.parse({**old.dto(),"promptOverride":[stable_hash(["day",old.prompt,2]),"native"]})
        self.assertEqual(override.bound_prompt("day"),"native")
        self.assertIsNone(override.bound_prompt("night"))
        directed=Shot.parse({**old.dto(),"treatment":"film","direction":{"contact":"Right thumb supports the rim.",
            "beats":[{"frame":9,"action":"Index finger closes."}]}})
        self.assertIn("Index finger",directed.action_text())
        self.assertNotEqual(directed.key("day"),old.key("day"))
        with self.assertRaises(WorkspaceError):
            Shot.parse({**directed.dto(),"direction":{"beats":[{"frame":48,"action":"Too late"}]}})

    def test_timed_draft_and_cinematic_treatment(self):
        saved=post_direction(self.a,"/settings",{"expectedRevision":None,"selected":"cartoon","profile":{"provider":"builtin"}})
        request={"mode":"timed","script":"0-2 | The baker grabs the cake tray.","style":"","expectedRevision":saved["revision"]}
        draft=post_direction(self.a,"/draft",request)
        p=Plan.parse({"title":"Bakery",**draft})
        self.assertEqual(p.frames,48)
        self.assertEqual(p.shots[0].treatment,"cartoon")
        self.assertTrue(p.shots[0].direction.beats)
        film=post_direction(self.a,"/settings",{"expectedRevision":saved["revision"],"selected":"film","profile":{"provider":"builtin"}})
        other=post_direction(self.a,"/draft",{**request,"expectedRevision":film["revision"]})
        self.assertEqual(other["treatment"],"film")
        self.assertNotEqual(other["shots"][0]["direction"]["performance"],draft["shots"][0]["direction"]["performance"])

    def test_external_writer_approval_is_exact_one_use_and_project_bound(self):
        rev=post_direction(self.a,"/settings",{"selected":"film","profile":{"provider":"codex"},"expectedRevision":None})
        req={"mode":"timed","script":"0-2 | The baker picks up a bowl.","expectedRevision":rev["revision"]}
        with patch("film_choreography.draft_shots") as send:
            with self.assertRaises(WorkspaceError):
                post_direction(self.a,"/draft",req)
            preview=post_direction(self.a,"/preview",req)
            self.assertIn("baker",preview["parts"][0]["input"])
            grant={"token":preview["token"],"transfer":True,"costs":True}
            with self.assertRaises(WorkspaceError):
                post_direction(self.a,"/draft",{**req,"style":"change","consent":grant})
            send.assert_not_called()
            rev_b=post_direction(self.b,"/settings",{"selected":"film","profile":{"provider":"codex"},"expectedRevision":None})
            preview=post_direction(self.a,"/preview",req)
            with self.assertRaises(WorkspaceError):
                post_direction(self.b,"/draft",{**req,"expectedRevision":rev_b["revision"],
                    "consent":{**grant,"token":preview["token"]}})
            preview=post_direction(self.a,"/preview",req)
            grant["token"]=preview["token"]
            send.return_value=timed_script("0-2 | Wave.")
            self.assertEqual(post_direction(self.a,"/draft",{**req,"consent":grant})["treatment"],"film")
            self.assertEqual(send.call_args.kwargs["consent"],preview["sha256"])
            with self.assertRaises(WorkspaceError):
                post_direction(self.a,"/draft",{**req,"consent":grant})
            self.assertEqual(send.call_count,1)

    def test_master_frame_clock_contiguity_and_subtitles(self):
        ref={"asset":uuid4().hex,"revision":uuid4().hex}
        rows=timed_script("0-2 | First.\n2-4 | Last.")
        for row,start,end in zip(rows,(750,2750),(2750,4120)):
            row.update(treatment="clip",caption="Generated words are separate from the original lyrics.",
                       clipAudio={"asset":ref,"sha256":"7"*64,"preset":"performance","startMs":start,"endMs":end})
        raw={"title":"Clip","shots":rows,"treatment":"clip","audioRevision":uuid4().hex,"soundtrack":ref,"soundtrackGain":100}
        plan=Plan.parse(raw);self.assertEqual(plan.frames,81)
        cut=plan.cut({s.id:{"id":uuid4().hex} for s in plan.shots})
        self.assertEqual(cut.frames,81);self.assertTrue(all(not s.subtitle and s.start==0 for s in cut.scenes))
        self.assertEqual(timestamp(62503),"00:01:02,503")
        with self.assertRaises(WorkspaceError):
            Shot.parse({**rows[-1],"direction":{"beats":[{"frame":33,"action":"Outside visible audio."}]}})
        rows[-1]["clipAudio"]["startMs"]+=1
        with self.assertRaises(WorkspaceError):
            Plan.parse(raw)

    def test_worker_receives_only_effective_native_conditioning(self):
        pipeline=self.a.stages
        template="cog-api"
        pipeline.settings["video"]={"template":template,"endpointId":"stub"}
        pipeline.film=None
        shot=Shot.parse({**timed_script("0-2 | Confidential discarded scene.")[0],"treatment":"film"})
        shot=Shot.parse({**shot.dto(),"promptOverride":[shot.prompt_key("Private old look"),"A camera holds on the lake."]})
        with tempfile.TemporaryDirectory() as work, patch.object(pipeline,"dispatch",return_value={
                "files":{"video":b"fixture"},"data":{}}) as dispatch, patch("stage_pipeline.check_content"):
            pipeline.render_shot(None,Path(work),"take",shot,"Private old look",None,None)
        self.assertEqual(dispatch.call_args.args[1]["data"],{"prompt":"A camera holds on the lake.",
                         "verbatim":True,"style":"","seconds":2,"seed":None})

    def test_quoted_dialogue_survives_native_english_conditioning(self):
        from director_engine import english_prompt
        with patch("bridges.llm",side_effect=AssertionError("Only dialogue uses Cyrillic")):
            prompt=english_prompt("", "The fox says «Зараз!» and dashes towards the door.", 96,"cartoon")
        self.assertIn("«Зараз!»",prompt)

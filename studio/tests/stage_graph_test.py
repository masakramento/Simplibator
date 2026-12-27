"""Regression tests for graph provenance, safe native edits, versioning and selection scope."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from director import Director, DirectorLane
from director_core import Plan
from director_engine import LtxDirector, directed_graph
from director_storage import DirectorFiles
from project_core import WorkspaceError
from stage_graph import graph_action, graph_library
from stage_graph_rules import EMPTY, apply, clean_layout, derive
from store import Conflict, Store


class NativeWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.weights = {name: name + ".safetensors" for name in ("transformer", "encoder", "video_vae", "audio_vae", "upscaler")}
        for target, opts in [
            ("bridges.ltx_files", {"return_value": self.weights}),
            ("stage_graph.ensure_native_bridge", {"return_value": None}),
            ("director_engine.LtxDirector.available", {"return_value": None}),
        ]:
            mocked = patch(target, **opts)
            mocked.start()
            self.addCleanup(mocked.stop)
        self.d = Director("film-a", DirectorFiles(Store(root/"a", root, seed_examples=False)), LtxDirector(), None, None, DirectorLane())
        self.other = Director("film-b", DirectorFiles(Store(root/"b", root, seed_examples=False)), LtxDirector(), None, None, DirectorLane())
        self.shots = [{"id": uuid4().hex, "seconds": 2, "prompt": s, "seed": 55} for s in ("A paper boat.", "The boat sails.")]
        for director in (self.d, self.other):
            self.state = director.save({"expectedRevision":None, "plan":{"title":"Boat","shots":self.shots}})
        self.state = self.d.read()

    def request(self, i=0, director=None):
        d = director or self.d
        return {"expectedRevision": d.read()["revision"], "shot": self.shots[i]["id"]}

    def open(self, i=0):
        return graph_action(self.d, "open", self.request(i))

    def test_version_round_trip_scope_and_semantic_invalidation(self):
        initial = self.open()
        graph = deepcopy(initial["graph"])
        graph["373"]["inputs"]["text"] = "low contrast"
        graph["364"]["inputs"]["text"] = "A vivid gold paper boat."
        graph["339"]["inputs"]["noise_seed"] = 900
        graph["601"] = {"class_type":"ImageInvert", "inputs":{"image":["374", 0]}}
        graph["370"]["inputs"]["images"] = ["601", 0]
        payload = self.request() | {"session":initial["session"],"graph":graph,"layout":{"339":[2,5]},"mode":"copy","name":"Boat in gold"}
        saved = graph_action(self.d,"save",payload)
        key = saved["workflow"]
        plan = Plan.parse(saved["state"]["plan"])
        self.assertEqual(plan.shots[0].workflow, key)
        self.assertEqual(plan.shots[0].seed, 900)
        self.assertEqual(plan.shots[0].secondary_seed, 55)
        self.assertEqual(plan.shots[0].bound_prompt(""), "A vivid gold paper boat.")
        self.assertIsNone(plan.shots[0].bound_prompt("new style"))
        self.assertIsNone(plan.shots[1].workflow)
        self.assertNotEqual(self.d.shot_signature(plan.shots[0], ""), plan.shots[0].key(""))
        item = self.d.repo.graph_revision(key)
        base, applied, prompt, seed, uploads = self.d.engine.prepare_graph(
            uuid4().hex, plan.shots[0], "", None, None, item)
        self.assertEqual(applied["373"]["inputs"]["text"], "low contrast")
        self.assertEqual(applied["370"]["inputs"]["images"], ["601", 0])
        self.assertEqual(prompt, "A vivid gold paper boat.")
        second = self.open(1)
        self.assertTrue(second["deferredFirst"])
        self.assertNotIn("601", second["graph"])
        attach = graph_action(self.d,"select",self.request(1)|{"workflow":key})
        second = self.open(1)
        self.assertEqual(second["graph"]["373"]["inputs"]["text"],"low contrast")
        self.assertIn("The boat sails.", second["graph"]["364"]["inputs"]["text"])
        self.assertEqual(second["graph"]["339"]["inputs"]["noise_seed"],55)
        self.assertNotEqual(second["graph"]["501"]["inputs"]["image"], uploads[0])
        with self.assertRaises(WorkspaceError):
            graph_action(self.other,"select",self.request(0,self.other)|{"workflow":key})
        with self.assertRaises(WorkspaceError):
            self.other.repo.save_plan(plan, self.other.read()["revision"])
        self.assertEqual(graph_library(self.other)["workflows"],[])
        with self.assertRaises((WorkspaceError, Conflict)):
            graph_action(self.d,"save",payload)
        v2 = graph_action(self.d,"save",self.request(1)|{"session":second["session"], "graph":second["graph"],
                        "layout":{}, "mode":"save"})
        self.assertNotEqual(key, v2["workflow"])
        self.assertEqual(self.d.repo.graph_revision(v2["workflow"])["parent"], key)
        self.assertEqual(self.d.repo.graph_revision(v2["workflow"])["digest"], item["digest"])
        self.assertEqual(self.d.read()["plan"]["shots"][0]["workflow"], key)

    def test_layout_only_preserves_stock_take_signature(self):
        original = Plan.parse(self.d.read()["plan"]).shots[0]
        opened = self.open()
        graph_action(self.d,"save",self.request()|{"session":opened["session"],"graph":opened["graph"],"layout":{"339":[42,0]},"mode":"save"})
        changed = Plan.parse(self.d.read()["plan"]).shots[0]
        self.assertEqual(self.d.shot_signature(changed,""),original.key(""))
        self.assertEqual(self.open()["layout"]["339"], [42,0])
        restored=graph_action(self.d,"select",self.request()|{"workflow":None})
        self.assertNotIn("workflow",restored["state"]["plan"]["shots"][0])

    def test_native_preview_defers_external_guides_without_running_stages(self):
        payload = self.request()
        stages = Mock()
        stages.native_first_pending.return_value = True
        self.d.stages = stages
        opened = graph_action(self.d, "open", payload)
        self.assertTrue(opened["deferredFirst"])
        self.assertEqual(opened["graph"]["501"]["inputs"]["image"], "studio-next-shot-first-frame.png")
        stages.guides.assert_not_called()
        stages.dispatch.assert_not_called()

    def test_reject_protected_edits_and_cycles_before_storing(self):
        base=directed_graph("Shot",123,"StudioDirector/test",48,"start.png","end.png")
        rejected = [
            ("75","filename_prefix","other"),("501","image","other.png"),("384","unet_name","other.safetensors"),
            ("356","batch_size",8),("356","length",97),("344","noise",["338",0]),("530","frame_idx",4),
            ("352","sampler_name","x"),("404","sigmas","1,nan,0"),("520","strength",17)
        ]
        for key, name, v in rejected:
            bad=deepcopy(base)
            bad[key]["inputs"][name]=v
            with self.subTest(node=key,field=name), self.assertRaises(WorkspaceError):
                derive(base,bad)
        for kind,inputs in [
            ("ImageSharpen",{"image":["600",0],"sharpen_radius":2,"sigma":1,"alpha":1}),
            ("SaveImage",{"images":["374",0],"filename_prefix":"bad"}),
            ("CustomFileLoader",{"image":["374",0]})
        ]:
            bad=deepcopy(base)
            bad["600"]={"class_type":kind,"inputs":inputs}
            bad["370"]["inputs"]["images"]=["600",0]
            with self.subTest(node=kind), self.assertRaises(WorkspaceError):
                derive(base,bad)
        invalid=deepcopy(base)
        invalid.pop("384")
        with self.assertRaises(WorkspaceError): derive(base,invalid)
        with self.assertRaises(WorkspaceError): clean_layout({"666":[0,0]},base.keys())
        good=deepcopy(base)
        good["520"]["inputs"]["strength"]=0.85
        good["395"]["inputs"]["sigmas"]="0.85, 0.4, 0.0"
        patch=derive(base,good)
        self.assertEqual(apply(base,patch),good)
        next_base=directed_graph("Next",64,"StudioDirector/next",24)
        self.assertEqual(derive(next_base,apply(next_base,patch),patch),patch)

if __name__ == "__main__":
    unittest.main()

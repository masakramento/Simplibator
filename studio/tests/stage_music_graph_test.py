"""Music graph versions are scoped, safely rebound and cache-sensitive across Film edits."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from director import Director, DirectorLane
from director_storage import DirectorFiles
from project_core import WorkspaceError
from stage_music_graph import MusicVersions, music_graph_action, music_graph_library, resolved_options
from stage_settings import StageSettings
from store import Conflict, Store


class MusicGraphTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.films = []
        for folder in ("a", "b"):
            repo = DirectorFiles(Store(Path(root.name)/folder, Path(root.name), seed_examples=False))
            d = Director(folder, repo, None, None, None, DirectorLane())
            d.save({"expectedRevision": None, "plan": {"title": "Waltz", "shots": [
                {"id": uuid4().hex, "seconds": 8, "prompt": "Paper lanterns float."} for _ in range(10)]}})
            settings = StageSettings(repo)
            settings.update({"expectedRevision": None, "stage":"music", "template":"ace-step",
                             "options":{"mood":"upbeat","tempo":120,"seed":880}}, {})
            def localized(settings=settings,repo=repo):
                music=settings.read()[1]["music"]
                return {"music": {"options": resolved_options(repo,music)}}
            d.stages = SimpleNamespace(store=settings,localized=localized)
            self.films.append(d)
        self.d, self.other = self.films
        for name, result in (("stage_music_graph.ace.comfy_json", {"TextEncodeAceStepAudio1.5":{}}),
                             ("stage_music_graph.ace.package.available",False),("stage_music_graph.ensure_native_bridge",None)):
            replacement = patch(name, return_value=result)
            replacement.start()
            self.addCleanup(replacement.stop)

    def call(self, action, d=None, **extra):
        d = d or self.d
        return music_graph_action(d,action,{"planRevision":d.repo.snapshot()[0]["revision"],
                                           "expectedRevision":d.stages.store.read()[0],**extra})

    def test_selected_project_immutable_save_rebind_section_and_reject_foreign(self):
        library = music_graph_library(self.d)
        self.assertGreater(library["nextSections"], 1)
        first = self.call("open",section=0)
        second = self.call("open",section=1)
        self.assertNotEqual(first["graph"]["2"]["inputs"]["seed"],second["graph"]["2"]["inputs"]["seed"])
        changed=deepcopy(first["graph"])
        changed["6"]["inputs"]["steps"]=11
        with self.assertRaises(WorkspaceError):
            self.call("save",self.other,mode="copy",name="Foreign",session=first["session"],graph=changed)
        saved=self.call("save",mode="copy",name="Faster waltz",session=first["session"],graph=changed,layout={"6":[13,17]})
        key=saved["workflow"]
        patch=MusicVersions(self.d.repo).revision(key)
        self.assertEqual(patch["patch"],{"6":{"steps":11}})
        row=self.d.stages.store.read()[1]["music"]
        self.assertEqual(resolved_options(self.d.repo,row)["workflowSettings"],patch["patch"])
        self.assertTrue(row["workflowDigest"])
        with self.assertRaises((Conflict,WorkspaceError)):
            self.call("save",mode="save",session=first["session"],graph=changed)
        with self.assertRaises(WorkspaceError):
            self.call("select",self.other,workflow=key)
        self.assertFalse(music_graph_library(self.other)["workflows"])
        self.assertEqual(8,self.call("open",self.other)["graph"]["6"]["inputs"]["steps"])
        again=self.call("open",section=1)
        self.assertEqual(11,again["graph"]["6"]["inputs"]["steps"])
        self.assertEqual({"6":[13,17]},again["layout"])
        # Selecting the stock recipe leaves the original named version available.
        self.call("select",workflow=None)
        self.assertEqual(8,self.call("open")["graph"]["6"]["inputs"]["steps"])
        self.assertEqual(1,len(music_graph_library(self.d)["workflows"]))

    def test_reject_locked_model_links_duration_and_nonfinite_widgets(self):
        session=self.call("open")
        edits=(("1","ckpt_name","other"),("8","filename_prefix","alternate"),
               ("7","vae",["2",0]),("5","seconds",100.0),("6","cfg",float("nan")))
        for node,field,value in edits:
            candidate=deepcopy(session["graph"])
            candidate[node]["inputs"][field]=value
            with self.subTest(field=field),self.assertRaises(WorkspaceError):
                self.call("save",mode="save",session=session["session"],graph=candidate)
        with self.assertRaises(WorkspaceError):
            self.call("open",section=999)
        self.assertFalse(music_graph_library(self.d)["workflows"])

    def test_preview_receives_exact_export_variant_seed(self):
        self.d.stages.localized = lambda: {"music":{"options":{"tempo":120,"mood":"upbeat","seed":901234}}}
        self.assertEqual(901234,self.call("open")["graph"]["6"]["inputs"]["seed"])

    def test_exact_recorded_section_preserves_original_and_stale_plan(self):
        preview=self.call("open",section=1)
        export_id=uuid4().hex
        graph=deepcopy(preview["graph"])
        graph["8"]["inputs"]["filename_prefix"]="audio/Studio-ACE-"+uuid4().hex
        graph["6"]["inputs"]["cfg"]=1.45
        part={"workflow":graph,"graphSha256":hashlib.sha256(json.dumps(graph,sort_keys=True).encode()).hexdigest(),
              "seed":graph["2"]["inputs"]["seed"],"generatedSeconds":int(graph["5"]["inputs"]["seconds"])}
        with self.d.repo.store.connection() as con:
            state=self.d.repo.load(con)
            state["export"]={"id":export_id,"stageReceipts":{"music":{"template":"ace-step","mood":"upbeat",
                             "tempo":120,"musicPrompt":"","sections":[part]}}}
            self.d.repo.save(con,state)
        recorded=self.call("open",export=export_id)
        self.assertEqual(recorded["graph"],graph)
        result=self.call("save",mode="copy",name="Recorded Waltz",session=recorded["session"],graph=graph)
        self.assertEqual({"6":{"cfg":1.45}},MusicVersions(self.d.repo).revision(result["workflow"])["patch"])
        self.assertEqual(graph,self.d.repo.snapshot()[0]["export"]["stageReceipts"]["music"]["sections"][0]["workflow"])
        # Even a receipt with a recomputed hash cannot redirect native Comfy into a foreign output path.
        with self.d.repo.store.connection() as con:
            state=self.d.repo.load(con)
            part=state["export"]["stageReceipts"]["music"]["sections"][0]
            part["workflow"]["8"]["inputs"]["filename_prefix"]="../outside"
            part["graphSha256"]=hashlib.sha256(json.dumps(part["workflow"],sort_keys=True).encode()).hexdigest()
            self.d.repo.save(con,state)
        with self.assertRaises(WorkspaceError):
            self.call("open",export=export_id)
        with self.assertRaises(WorkspaceError):
            self.call("open",export=uuid4().hex)
        with self.assertRaises(Conflict):
            self.call("open",planRevision=uuid4().hex)


if __name__=="__main__":
    unittest.main()

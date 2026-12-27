"""Film-scoped controls, saved translations and paid-result reuse."""
import hashlib
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from director import Director, DirectorLane
from director_core import Plan
from director_storage import DirectorFiles
from film_dialogue import translate_preview
from film_languages import LANGUAGES
from project_core import WorkspaceError
from stage_cache import StageCache
from stage_pipeline import StagePipeline
from stage_routes import get_stage, post_stage
from stage_settings import StageSettings
from store import Conflict, Store

class FilmStagesTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name)
        self.dirs=[DirectorFiles(Store(root/id,root)) for id in ("a","b")]
        self.scope=uuid4().hex
        self.engine=SimpleNamespace()
        self.lane=DirectorLane()
        self.shot=uuid4().hex
        self.shots=[{"id":self.shot,"seconds":2,"prompt":"A bird waves.","caption":"Hello!"}]

    def director(self,index=0):
        repo=self.dirs[index]
        return Director(self.scope,repo,self.engine,None,None,self.lane,StagePipeline(self.scope,repo))

    def test_language_and_translated_revision_only_affect_the_selected_film(self):
        self.assertEqual(len(LANGUAGES),25)
        d=self.director()
        same=d.save({"expectedRevision":None,"plan":{"title":"hello","shots":self.shots}})
        post_stage(d,"/language",{"language":"de","expectedRevision":None})
        d=self.director()
        dto=get_stage(d,"")
        self.assertEqual(dto["language"],"de")
        self.assertEqual(len(dto["stages"]),11)
        self.assertTrue(all(sum(t["mode"]!="local" for t in stage["templates"])==2 for stage in dto["stages"]))
        opts=next(s for s in dto["stages"] if s["id"]=="voice")["templates"]
        self.assertFalse(next(t for t in opts if t["id"]=="holos")["compatible"])
        self.assertIn("de-DE-KatjaNeural",next(t for t in opts if t["id"]=="azure-api")["fields"]["speaker"]["values"])
        source_key=d.shot_signature(Plan.parse(same["plan"]).shots[0],"")
        request={"stageRevision":dto["revision"],"expectedRevision":same["revision"],"language":"de"}
        with patch("film_dialogue.bridges.read_json",return_value={"message":{"content":'{"lines":["Hallo!"]}'}}):
            result=translate_preview(d,request)
        self.assertEqual(result["lines"][0]["text"],"Hallo!")
        self.assertEqual(d.read()["plan"]["shots"][0]["caption"],"Hello!")
        saved=post_stage(d,"/apply-translation",{**request,"lines":{self.shot:"Hallo!"}})
        self.assertNotEqual(saved["revision"],same["revision"])
        self.assertEqual(source_key,d.shot_signature(Plan.parse(saved["plan"]).shots[0],""))
        self.assertEqual(StageSettings(self.dirs[1]).read(),(None,{}))
        with self.assertRaises(WorkspaceError):
            post_stage(d,"/apply-translation",{**request,"lines":{self.shot:"Stale"}})

    def test_optimistic_profile_and_independent_local_stems(self):
        d=self.director(); repo=d.repo
        post_stage(d,"/save",{"stage":"music","template":"original-score","options":{"tempo":120},"expectedRevision":None})
        d=self.director()
        self.assertEqual(d.stages.settings["mix"]["template"],"mix-stems")
        with self.assertRaises(Conflict):
            post_stage(d,"/save",{"stage":"music","template":"original-score","options":{},"expectedRevision":None})
        cache=StageCache(repo); seq=[]
        cfg=d.stages.settings["music"]
        with repo.staging() as temp:
            target=temp/"stem.wav"
            def generate():
                seq.append(1)
                with wave.open(str(target),"wb") as dest:
                    dest.setparams((1,2,8000,0,"NONE",""));dest.writeframes(bytes(16000))
                return {"tempo":120}
            args=("music",cfg,{"seconds":1},target,generate)
            self.assertEqual(cache.local_stem(*args)["artifactSource"],"generated")
            self.assertEqual(cache.local_stem(*args)["artifactSource"],"cached")
            cache.local_stem("music",cfg|{"variant":1},{"seconds":1},target,generate)
            self.assertEqual(len(seq),2)
            self.assertFalse((self.dirs[1].store.root/"film-stage-cache").exists())

    def test_suggested_voice_follows_language_and_manual_casting_is_preserved(self):
        d = self.director()
        def change(code):
            current = d.stages.store.read()[0]
            post_stage(d, "/language", {"language": code, "expectedRevision": current})
            return d.stages.store.read()[1]["voice"]
        self.assertEqual(change("uk")["template"], "holos")
        self.assertEqual(change("fr")["options"]["speaker"], "F3")
        self.assertEqual(change("ga")["template"], "piper")
        change("de")
        d = self.director()
        post_stage(d, "/save", {"stage": "voice", "template": "supertonic", "enabled": True,
                                "options": {"speaker": "M4"}, "expectedRevision": d.stages.revision})
        self.assertEqual(change("pl")["options"]["speaker"], "M4")
        self.assertEqual(self.dirs[1].snapshot()[0]["revision"], None)

    def test_changed_stage_revision_rejects_a_prepared_job(self):
        d = self.director()
        saved = d.save({"expectedRevision": None, "plan": {"title": "Test", "shots": self.shots}})
        job = {"id": uuid4().hex, "state": "running", "stages": d.stages.job_receipt()}
        post_stage(d, "/language", {"language": "fr", "expectedRevision": None})
        with self.assertRaises(Conflict):
            d.repo.create_job(job, saved["revision"], {})
        self.assertIsNone(d.repo.snapshot()[1])

    def test_reuse_pinned_api_artifact_without_provider_account(self):
        repo=self.dirs[0];cache=StageCache(repo)
        cfg={"template":"bento-api","endpointId":"tested"}
        raw=b"1\n00:00:00,000 --> 00:00:01,000\nHello\n"
        args=("captions",cfg,{"data":{"seconds":1},"files":{}})
        response=lambda:{"data":{},"files":{"captions":raw}}
        self.assertEqual(cache.use(*args,response)["data"]["reuse"],"generated")
        result=cache.use(*args,lambda:self.fail("an unchanged stage called its provider twice"))
        self.assertEqual(result["files"]["captions"],raw)
        file=cache.entry(result["data"]["resultKey"]);file.write_bytes(b"changed")
        with self.assertRaises(WorkspaceError):
            cache.use(*args,lambda:self.fail("a corrupt cache caused an unapproved retry"))

if __name__=="__main__":
    unittest.main()

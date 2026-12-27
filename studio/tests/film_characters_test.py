"""Character capture groups, source integrity, immutable revision and Film isolation."""
import io
import struct
import sys
import tempfile
import time
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from director_storage import DirectorFiles
from film_character_capture import CaptureJobs, owner_alive, PROCESS
from film_character_plan import catalogue, directions, group_values
from film_characters import CharacterLibrary
from film_planner_models import inventory, resolved_choice
from film_core import film_error
from project_core import MediaService,WorkspaceError
from store import Store, Conflict

def png(rgb):
    def chunk(kind, data):
        return struct.pack(">I",len(data))+kind+data+struct.pack(">I",zlib.crc32(kind+data))
    return (b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">2I5B",1,1,8,2,0,0,0))+
            chunk(b"IDAT",zlib.compress(b"\0"+rgb))+chunk(b"IEND",b""))

class CharacterTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root=Path(temp.name)
        self.a,self.b=[DirectorFiles(Store(root/key,root,seed_examples=False)) for key in ("a","b")]
        self.lib=CharacterLibrary(self.a)
        self.char=self.lib.create({"name":"Orbit","trigger":"smpOrbit","description":"An amber felt bird"})

    def asset(self,color,repo=None):
        data=png(bytes(color))
        item=MediaService((repo or self.a).media).import_file(io.BytesIO(data),len(data),"Orbit.png")
        return {"asset":item["id"],"revision":item["revision"]}

    def attach(self,ref):
        self.char=self.lib.attach(self.char["id"],self.char["revision"],ref,
                {"category":"neutral","angle":"front","caption":"neutral face, front view"})

    def test_immutable_train_validation_pending_and_isolation(self):
        first,second=self.asset([255,102,0]),self.asset([255,85,0])
        other=self.asset([25,85,0],self.b)
        self.attach(first)
        previous=self.char["revision"]
        self.assertEqual([],self.lib.dataset(self.char["id"],previous)["items"])
        with self.assertRaises(WorkspaceError): self.attach(other)
        with self.assertRaises(Conflict): self.attach(first)
        self.char=self.lib.review({"characterId":self.char["id"],"revision":previous,"sample":self.char["items"][0]["id"],
                                  "state":"accepted","caption":"amber bird, front view"})
        self.attach(second)
        held=self.lib.review({"characterId":self.char["id"],"revision":self.char["revision"],"sample":self.char["items"][1]["id"],
                             "state":"validation","caption":"amber bird, left profile"})
        dataset=self.lib.dataset(self.char["id"],held["revision"])
        self.assertEqual(1,len(dataset["items"]))
        self.assertEqual(1,len(dataset["validationItems"]))
        self.assertTrue(dataset["items"][0]["caption"].startswith("smpOrbit,"))
        with self.assertRaises(Conflict): self.lib.edit({"characterId":self.char["id"],"revision":previous,"name":"Stale"})
        self.assertFalse(CharacterLibrary(self.b).list())
        with self.assertRaises(WorkspaceError): CharacterLibrary(self.b).get(self.char["id"],previous)
        self.assertEqual(1,len(CharacterLibrary(self.a).get(self.char["id"],previous)["items"]))
        dataset["items"][0]["path"].write_bytes(png(bytes([45,1,29])))
        with self.assertRaises(WorkspaceError): self.lib.dataset(self.char["id"],held["revision"])

    def test_view_coverage_and_custom_mouth_and_emotion(self):
        self.assertEqual(self.lib.mentioned("Orbit waves."),[{"name":"Orbit","appearance":"An amber felt bird"}])
        self.assertFalse(self.lib.mentioned("Orbital flight"))
        self.assertFalse(CharacterLibrary(self.b).mentioned("Orbit waves."))
        self.assertEqual(len({directions(self.char,"body","",i)["angle"] for i in range(10)}),10)
        self.assertTrue({"neutral","emotion-joy","mouth-aa","mouth-oh","mouth-custom","motion"} <= {g["id"] for g in catalogue()["groups"]})
        self.assertIn("frustration",directions(self.char,"emotion-custom","frustration",1)["caption"])
        self.assertIn("Щ",directions(self.char,"mouth-custom","Щ",2)["prompt"])
        with self.assertRaises(WorkspaceError): group_values("mouth-custom","")
        self.assertTrue(owner_alive(PROCESS))

    def test_generated_set_publishes_real_project_files_and_keeps_first_image_as_guide(self):
        jobs=CaptureJobs(SimpleNamespace(repo=self.a))
        anchors=[]
        def render(repo,prompt,seed,prefix,source,adapter,strength,target,denoise):
            anchors.append(source.read_bytes() if source else None)
            target.write_bytes(png(bytes([seed % 255,12,76])))
            return {"type":"generation","seed":seed}
        with patch("film_character_capture.render_picture",side_effect=render):
            row=jobs.start({"characterId":self.char["id"],"revision":self.char["revision"],
                            "category":"neutral","count":2,"seed":15})
            limit=time.monotonic()+5
            while row["state"] in ("queued","running") and time.monotonic()<limit:
                time.sleep(.01)
                row=jobs.state(row["id"])
        self.assertEqual((row["state"],row["done"]),("completed",2),row["detail"])
        first,second=self.lib.get(self.char["id"])["items"]
        self.assertEqual(anchors,[None,png(bytes([15,12,76]))])
        self.assertEqual(second["origin"]["referenceSha256"],first["sha256"])
        self.assertEqual(second["state"],"pending")
        self.assertFalse(CharacterLibrary(self.b).list())

    def test_local_model_picker_rejects_cloud_aliases_and_changed_digest(self):
        digest="a"*64
        good={"name":"qwen:test","digest":digest,"size":42,"details":{"format":"gguf","family":"qwen2"}}
        cloud={**good,"name":"qwen:cloud","remote_host":"https://example.invalid"}
        with patch("film_planner_models.bridges.read_json",side_effect=[{"models":[good,cloud]},{"models":[good]},{"capabilities":["completion"]},
                                                                       {"models":[dict(good,digest="b"*64)]}]):
            self.assertEqual([r["name"] for r in inventory()],["qwen:test"])
            selection={"name":"qwen:test","digest":digest}
            self.assertEqual(resolved_choice(selection),"qwen:test")
            with self.assertRaises(WorkspaceError): resolved_choice(selection)

if __name__=="__main__": unittest.main()

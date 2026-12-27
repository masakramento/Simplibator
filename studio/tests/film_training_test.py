"""Offline regression tests for Film character training ownership, isolation, cancellation and provenance."""
from contextlib import ExitStack, nullcontext
import hashlib
from io import BytesIO
import json
from math import prod
import os
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from PIL import Image

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from director_storage import DirectorFiles
from film_characters import CharacterLibrary
import film_training as training
from film_training_ltx_configure import configure
from film_training_models import adapter_info, metadata, SD_HASH
from film_training_nf4_worker import options as native_options
from film_training_data import prepare_video_samples
from film_training_routes import get_training, post_training
from project_core import MediaService, WorkspaceError
from store import Store


def write_layout(path,meta,shapes,dtype):
    state={"__metadata__":meta}
    offset=0
    for key,shape in shapes.items():
        end=offset+2*prod(shape)
        state[key]={"dtype":dtype,"shape":shape,"data_offsets":[offset,end]}
        offset=end
    head=json.dumps(state).encode()
    with path.open("wb") as output:
        output.write(struct.pack("<Q",len(head))+head)
        output.truncate(output.tell()+offset)


def write_weights(path,meta,rank=8):
    key="diffusion_model.input_blocks.1.0.in_layers.2"
    write_layout(path,meta,{key+".lora_down.weight":[rank,2880],key+".lora_up.weight":[320,rank]},"F16")


class TrainingServiceTest(unittest.TestCase):
    def setUp(self):
        self.stack=ExitStack()
        self.addCleanup(self.stack.close)
        self.base=Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.repo=DirectorFiles(Store(self.base/"a",self.base,seed_examples=False))
        self.other=DirectorFiles(Store(self.base/"b",self.base,seed_examples=False))
        self.director=SimpleNamespace(repo=self.repo)
        self.lib=CharacterLibrary(self.repo)
        self.character=self.lib.create({"name":"Paper subject","trigger":"subject_a"})
        self.stack.enter_context(patch("film_training.check_sd",return_value=self.base/"test-checkpoint"))
        self.stack.enter_context(patch("film_training.native_device",return_value={"available":True}))
        self.stack.enter_context(patch("film_training.gpu_slot",side_effect=lambda *a:nullcontext()))

    def add(self,color,state):
        output=BytesIO()
        Image.new("RGB",(16,24),color).save(output,"PNG")
        output.seek(0)
        asset=MediaService(self.repo.media).import_file(output,len(output.getvalue()),"cartoon.png")
        ch=self.lib.attach(self.character["id"],self.character["revision"],{"asset":asset["id"],"revision":asset["revision"]},
                           {"category":"body","angle":"left","caption":"a flat paper character"})
        self.character=self.lib.review({"characterId":ch["id"],"revision":ch["revision"],"sample":ch["items"][-1]["id"],
                                        "state":state,"caption":"a flat paper character"})
        return self.character["items"][-1]

    def payload(self,**changes):
        return {"characterId":self.character["id"],"revision":self.character["revision"],"model":"sd15","steps":3,**changes}

    def wait(self,key):
        deadline=time.monotonic()+8
        while time.monotonic()<deadline:
            job=get_training(self.director,"/jobs/"+key)["job"]
            if job["state"] in training.TERMINAL:
                return job
            time.sleep(.025)
        self.fail("The test job did not finish.")

    def test_immutable_artifact_receipt_and_character_model_project_checks(self):
        a=self.add("red","accepted")
        hold=self.add("blue","validation")
        refused=self.add("green","rejected")
        def native(repo,item,work,spec):
            self.assertEqual(len(spec["samples"]),1)
            self.assertIn("subject_a",spec["samples"][0]["caption"])
            write_weights(work/"adapter.safetensors",spec["metadata"])
            (work/"result.json").write_text(json.dumps({"steps":3,"losses":[.1,.03,.01],"tensors":2,"gpu":"test",
                                                 "torchVersion":"fixture","peakMemoryBytes":4096}),encoding="utf8")
        with patch("film_training.run_native",native):
            job=post_training(self.director,"/start",self.payload())["job"]
            finished=self.wait(job["id"])
        self.assertEqual((finished["state"],finished["step"],finished["loss"]),("completed",3,.01))
        aid=finished["adapterId"]
        verified=training.resolve_adapter(self.repo,aid,"sd15",self.character["id"])
        proof=json.loads(self.repo.path(verified["receiptUrl"]).read_text("utf8"))
        self.assertEqual([x["id"] for x in proof["sampleManifest"]],[a["id"]])
        self.assertEqual([x["id"] for x in proof["validationItems"]],[hold["id"]])
        self.assertNotIn(refused["id"],json.dumps(proof))
        self.assertEqual(verified["sha256"],hashlib.sha256(verified["path"].read_bytes()).hexdigest())
        for repo,model,cid in ((self.other,"sd15",None),(self.repo,"ltx25",None),(self.repo,"sd15",uuid4().hex)):
            with self.assertRaises(WorkspaceError):
                training.resolve_adapter(repo,aid,model,cid)
        with patch.dict(os.environ,STUDIO_TRAINING_COMFY=str(self.base/"comfy")):
            with training.comfy_adapter(self.repo,aid,"sd15",self.character["id"]) as selected:
                copy=self.base/"comfy/models/loras"/selected["comfyName"]
                self.assertEqual(copy.read_bytes(),verified["path"].read_bytes())
            self.assertFalse(copy.exists())
            self.assertTrue(verified["path"].is_file())
        with self.repo.store.connection() as db:
            row=db.execute("SELECT body FROM film_trained_adapters WHERE id=?",(aid,)).fetchone()["body"]
            db.execute("UPDATE film_trained_adapters SET body=? WHERE id=?",(json.dumps(json.loads(row)|{"rank":4}),aid))
        with self.assertRaises(WorkspaceError):
            training.resolve_adapter(self.repo,aid)
        with self.repo.store.connection() as db:
            db.execute("UPDATE film_trained_adapters SET body=? WHERE id=?",(row,aid))
        blob=verified["path"].read_bytes()
        verified["path"].write_bytes(blob[:-1]+b"X")
        with self.assertRaises(WorkspaceError):
            training.resolve_adapter(self.repo,aid)

    def test_worker_with_an_incorrect_rank_cannot_publish(self):
        self.add("red","accepted")
        def mismatched(repo,item,work,spec):
            write_weights(work/"adapter.safetensors",spec["metadata"],rank=4)
            (work/"result.json").write_text(json.dumps({"steps":3,"tensors":2}),encoding="utf8")
        with patch("film_training.run_native",mismatched):
            started=training.start(self.repo,self.payload(rank=8))
            self.assertEqual(self.wait(started["id"])["state"],"failed")
        with self.repo.store.connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM film_trained_adapters").fetchone()[0],0)

    def test_duplicate_start_cross_film_cancel_and_no_partial_publication(self):
        self.add("red","accepted")
        active=threading.Event()
        def native(repo,item,work,spec):
            active.set()
            while True:
                training.check_cancel(repo,item["id"])
                time.sleep(.02)
        with patch("film_training.run_native",native):
            first=training.start(self.repo,self.payload())
            self.assertTrue(active.wait(3))
            self.assertEqual(training.start(self.repo,self.payload())["id"],first["id"])
            with self.assertRaises(WorkspaceError):
                training.cancel(self.other,first["id"])
            self.assertTrue(post_training(self.director,"/cancel",{"jobId":first["id"]})["job"]["cancelRequested"])
            self.assertEqual(self.wait(first["id"])["state"],"cancelled")
        with self.repo.store.connection() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM film_trained_adapters").fetchone()[0],0)
        self.assertEqual(training.cancel(self.repo,first["id"])["state"],"cancelled")

    def test_unaccepted_invalid_inputs_and_orphaned_instance(self):
        self.add("red","validation")
        for changes in ({"steps":True},{"rank":11},{"resolution":64},{"extra":1},{"seed":-1},
                        {"learningRate":float("nan")},{"model":"ltx25"},{}):
            with self.assertRaises(WorkspaceError):
                training.start(self.repo,self.payload(**changes))
        for tail in ("/jobs/../secret","/jobs/"+uuid4().hex+"/file","/admin"):
            with self.assertRaises(WorkspaceError):
                get_training(self.director,tail)
        training.tables(self.repo)
        key=uuid4().hex
        with self.repo.store.connection() as db:
            fake={"id":key,"state":"running","phase":"training"}
            db.execute("INSERT INTO film_training_jobs VALUES (?,?,?,?,?)",(key,self.character["id"],self.character["revision"],
                                                                           "t",json.dumps(fake)))
        self.assertEqual(training.job(self.repo,key)["state"],"interrupted")

    def test_offline_ltx_kit_keeps_heldout_separate_and_original_sha(self):
        a=self.add("red","accepted")
        hold=self.add("blue","validation")
        rejected=self.add("green","rejected")
        request=self.payload(model="ltx25");del request["steps"]
        pack=post_training(self.director,"/prepare",request)["package"]
        self.assertEqual(pack["acceptedSamples"],1)
        with ZipFile(self.repo.path(pack["url"])) as archive:
            self.assertIsNone(archive.testzip())
            readme=archive.read("README.md").decode("utf8")
            self.assertIn("Apache-2.0",readme)
            self.assertIn("https://huggingface.co/google/gemma-4-12B",readme)
            self.assertIn("https://gemma.ai/resources/apache-2/",readme)
            manifest=json.loads(archive.read("manifest.json"))
            dataset=json.loads(archive.read("dataset.json"))
            self.assertEqual([r["id"] for r in manifest["accepted"]],[a["id"]])
            self.assertEqual([r["id"] for r in manifest["validation"]],[hold["id"]])
            self.assertEqual([r["video"] for r in dataset],[manifest["accepted"][0]["file"]])
            self.assertNotIn(rejected["id"],str(archive.namelist()))
            for row in manifest["accepted"]+manifest["validation"]:
                self.assertEqual(hashlib.sha256(archive.read(row["file"])).hexdigest(),row["sha256"])
            config={"training_strategy":{"model":{},"lora":{},"audio":{},"data":{},"validation":{}},
                    "optimization":{},"validation":{},"wandb":{}}
            cfg=configure(config,self.base,self.base/"models",manifest)
            strategy=cfg["training_strategy"]
            self.assertEqual(strategy["data"]["resolution_buckets"],[[512,512,1]])
            self.assertNotIn("audio",strategy)
            self.assertEqual(strategy["validation"]["samples"],[{"prompt":manifest["validation"][0]["caption"]}])
            self.assertFalse(cfg["wandb"]["enabled"])
        with self.assertRaises(WorkspaceError):
            self.other.path(pack["url"])

    def test_unsafe_tensor_headers_and_mixed_base(self):
        path=self.base/"adapter.safetensors"
        meta=metadata(self.character["id"],self.character["revision"],"subject_a",3)
        write_weights(path,meta)
        self.assertEqual(adapter_info(path,meta,8)["projections"],1)
        with self.assertRaises(WorkspaceError):
            adapter_info(path,meta|{"studio.base_sha256":"0"*64},8)
        with path.open("r+b") as inp:
            inp.write(struct.pack("<Q",2**40))
        with self.assertRaises(WorkspaceError):
            adapter_info(path,meta,8)

    def test_native_ltx_gated_projections_and_separate_training_bases(self):
        import film_training_distilled as distilled
        from film_training_nf4 import MANIFEST
        meta=metadata(self.character["id"],self.character["revision"],"subject_a",3,"ltx25",distilled.MODEL)
        self.assertEqual(meta["studio.base_sha256"],distilled.BASE)
        self.assertEqual(metadata("c","r","t",3,"ltx25","ltx25-nf4")["studio.base_sha256"],MANIFEST)
        self.assertEqual(training.parameters({"model":distilled.MODEL})["learningRate"],.0001)
        rank=2
        shapes={}
        for block in range(48):
            for attention in ("attn1","attn2"):
                for target in ("q","k","v","out.0","gate_logits"):
                    layer=f"diffusion_model.transformer_blocks.{block}.{attention}.to_{target}"
                    shapes[layer+".lora_A.weight"]=[rank,4096]
                    shapes[layer+".lora_B.weight"]=[32 if target=="gate_logits" else 4096,rank]
        base="diffusion_model.transformer_blocks.7.attn2.to_gate_logits"
        file=self.base/"video.safetensors"
        write_layout(file,meta,shapes,"BF16")
        self.assertEqual(adapter_info(file,meta,rank)["projections"],480)
        a,b=base+".lora_A.weight",base+".lora_B.weight"
        for label,changes in (("input width",{a:[rank,2048]}),("gate width",{b:[4096,rank]}),
                             ("A rank",{a:[4,4096]}),("B rank",{b:[32,4]}),
                             ("regular width",{b.replace("gate_logits","q"):[32,rank]}),
                             ("unknown block",{a:None,a.replace(".7.",".57."):[rank,4096]}),
                             ("missing pair",{a:None,b:None})):
            with self.subTest(label=label):
                layout={key:shape for key,shape in (shapes|changes).items() if shape is not None}
                write_layout(file,meta,layout,"BF16")
                with self.assertRaises(WorkspaceError):
                    adapter_info(file,meta,rank)
        pre,train=native_options({"options":training.parameters({"model":distilled.MODEL}),"nf4":str(self.base),"distilled":True},self.base)
        self.assertEqual(pre["model_id"],str(self.base/"distilled"))
        self.assertFalse(pre["use_audio"])
        self.assertEqual((train["park_mode"],train["grad_accum_steps"],train["activation_offload"]),("auto",1,True))
        self.assertEqual(train["lora_key_prefix"],"diffusion_model.")

    def test_native_process_never_inherits_server_credentials(self):
        tests={"STUDIO_TEST_PRIVATE_KEY":"sentinel","OPENAI_API_KEY":"sentinel","HF_TOKEN":"sentinel",
               "AWS_SECRET_ACCESS_KEY":"sentinel","PYTHONPATH":"malicious-site","STUDIO_TRAINING_COMFY":"local-test-host"}
        with patch.dict(os.environ,tests):
            env=training.worker_environment()
        for key in tests.keys()-{"STUDIO_TRAINING_COMFY"}:
            self.assertNotIn(key,env)
        self.assertEqual(env["STUDIO_TRAINING_COMFY"],"local-test-host")
        self.assertEqual((env["HF_HUB_OFFLINE"],env["WANDB_MODE"],env["HF_HUB_DISABLE_IMPLICIT_TOKEN"]),("1","disabled","1"))

    def test_motion_windows_encode_the_actual_reviewed_video(self):
        from film_ffmpeg import FFmpegFilm,run
        import bridges
        ffmpeg=bridges.executable("FFmpeg","ffmpeg.exe") or shutil.which("ffmpeg")
        if not ffmpeg:
            self.skipTest("FFmpeg unavailable.")
        video=self.base/"motion.mp4"
        run([ffmpeg,"-v","error","-nostdin","-f","lavfi","-i","testsrc2=size=64x64:rate=24","-frames:v","49",
             "-an","-c:v","libx264","-threads","1","-pix_fmt","yuv420p",video],self.base,20,"Synthetic clip failed.")
        with video.open("rb") as source:
            asset=MediaService(self.repo.media).import_file(source,video.stat().st_size,"move.mp4")
        ch=self.lib.attach(self.character["id"],self.character["revision"],{"asset":asset["id"],"revision":asset["revision"]},
                           {"category":"motion","caption":"Paper acting"})
        ch=self.lib.review({"characterId":ch["id"],"revision":ch["revision"],"sample":ch["items"][-1]["id"],"state":"accepted",
                            "caption":"Paper acting"})
        dataset=self.lib.dataset(ch["id"],ch["revision"])
        out=self.base/"cut";out.mkdir()
        samples,manifest=prepare_video_samples(dataset,out,256,ffmpeg,lambda:None)
        self.assertEqual([s["frames"] for s in samples],[25,25])
        self.assertEqual([r["sourceSeconds"] for r in manifest[0]["frames"]],[0.,1.])
        self.assertNotEqual(manifest[0]["frames"][0]["sha256"],manifest[0]["frames"][1]["sha256"])
        for sample in samples:
            file=out/"dataset"/sample["file"]
            self.assertEqual(file.with_suffix(".txt").read_text("utf8"),"subject_a, Paper acting")
            stream=FFmpegFilm(ffmpeg).inspect(file,out)["streams"][0]
            self.assertEqual((stream["nb_frames"],stream["width"],stream["height"]),("25",256,256))


if __name__=="__main__":
    unittest.main()

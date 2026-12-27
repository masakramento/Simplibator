"""Offline review of the official-provider adapters and per-run transfer authority."""
from array import array
import base64
from io import BytesIO
import json
from pathlib import Path
import struct
import zlib
import shutil
import sys
import tempfile
from time import monotonic, sleep
import unittest
from unittest.mock import patch
from uuid import uuid4
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from director import Director, DirectorLane
from director_core import Plan, timed_script
from director_media import DirectorMedia
from director_storage import DirectorFiles
from film_ffmpeg import FFmpegFilm, run
from project_core import WorkspaceError
from stage_commercial import CommercialAccounts, MODELS
from stage_pipeline import RunConsents, StagePipeline
from stage_settings import StageSettings
from store import Store


PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


def available_ffmpeg():
    from bridges import executable
    return executable("FFmpeg", "ffmpeg.exe") or shutil.which("ffmpeg")


class Pending:
    @staticmethod
    def shot_rows(plan, state):
        return [{"state": "pending"} for _ in plan.shots]


class ReviewAuthorityTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.accounts = CommercialAccounts()
        guard = patch.object(self.accounts, "call", side_effect=AssertionError("Unexpected network call"))
        self.offline = guard.start()
        self.addCleanup(guard.stop)
        for target, obj in (("stage_pipeline.COMMERCIAL", self.accounts), ("stage_pipeline.CONSENTS", RunConsents())):
            handle = patch(target, obj)
            handle.start()
            self.addCleanup(handle.stop)
        self.project, self.other = uuid4().hex, uuid4().hex
        self.repo = DirectorFiles(Store(self.directory / "one", self.directory, seed_examples=False))
        self.other_repo = DirectorFiles(Store(self.directory / "two", self.directory, seed_examples=False))
        shots = timed_script("0-6 | Ring the bell.\n6-12 | Pause and listen.")
        shots[0]["caption"] = "Раз!"
        self.plan = Plan.parse({"title":"Review", "shots":shots, "style":"PRIVATE-FILM-STYLE"})
        self.repo.save_plan(self.plan, None)
        self.rev = self.repo.snapshot()[0]["revision"]
        self.options = {"expectedRevision":self.rev}

    def enable(self, stage, template, *, project=None, repo=None):
        project, repo = project or self.project, repo or self.repo
        binding = self.accounts.bind(project, stage, template, "example-test-key")
        settings = StageSettings(repo)
        old, _ = settings.read()
        settings.update({"stage":stage, "template":template, "expectedRevision":old},binding)
        return binding

    def test_preview_units_counts_unvoiced_lines_bindings_and_isolation(self):
        video_bind = self.enable("video", "ltx-api")
        self.enable("voice", "azure-api")
        worker = StagePipeline(self.project, self.repo)
        preview = worker.preview(Pending(), {"operation":"render", "request":self.options})
        rows = {row["stage"]:row for row in preview["stages"]}
        self.assertEqual(rows["video"]["calls"], 2)
        self.assertEqual(rows["video"]["units"]["videoSeconds"], 12)
        self.assertAlmostEqual(rows["video"]["estimateUSD"], 1.44)
        self.assertEqual(rows["voice"]["calls"], 1)
        self.assertEqual(rows["voice"]["units"]["characters"], len("Раз!"))
        self.assertTrue(rows["voice"]["destination"].startswith("https://westeurope."))
        self.assertNotIn("PRIVATE-FILM-STYLE", json.dumps(rows))
        self.assertNotIn("example-test-key", json.dumps(video_bind))
        self.assertFalse(self.accounts.status(self.other, "video", "ltx-api")["bound"])
        self.assertEqual(StageSettings(self.other_repo).read(), (None, {}))
        self.assertFalse(self.offline.called)
        single = worker.preview(Pending(), {"operation":"render","request":self.options | {"shot":self.plan.shots[0].id}})
        self.assertEqual([r["stage"] for r in single["stages"]], ["video"])
        self.assertAlmostEqual(single["stages"][0]["estimateUSD"], .72)

    def test_fresh_plan_grants_exact_work_and_one_use(self):
        self.enable("voice", "azure-api")
        worker = StagePipeline(self.project,self.repo)
        preview = lambda: worker.preview(Pending(), {"operation":"export","request":self.options})["token"]
        def grant(token, transfer=True, costs=True):
            return {"consent":{"token":token,"transfer":transfer,"costs":costs}, **self.options}
        with self.assertRaises(WorkspaceError):
            worker.authorize(Pending(),"export",grant(preview(),costs=False))
        with self.assertRaises(WorkspaceError):
            worker.authorize(Pending(),"export",grant(preview(),transfer=False))
        token = preview()
        with self.assertRaises(WorkspaceError):
            worker.authorize(Pending(),"render",grant(token))
        token = preview()
        worker.authorize(Pending(),"export",grant(token))
        worker.debit("voice")
        with self.assertRaises(WorkspaceError):
            worker.debit("voice")
        with self.assertRaises(WorkspaceError):
            worker.authorize(Pending(),"export",grant(token))
        old = preview()
        self.accounts.bind(self.project,"voice","azure-api","rotated-test-key")
        with self.assertRaises(WorkspaceError):
            StagePipeline(self.project,self.repo).authorize(Pending(),"export",grant(old))
        self.assertFalse(self.offline.called)

    def test_changed_script_and_other_film_cannot_consume_a_grant(self):
        self.enable("script","claude-api")
        self.enable("script","claude-api",project=self.other,repo=self.other_repo)
        args = {"mode":"story","seconds":4,"shotSeconds":2,"script":"A sees B.","style":"Flat drawing."}
        def fresh():
            pipeline = StagePipeline(self.project,self.repo)
            token = pipeline.preview(Pending(),{"operation":"script","request":args})["token"]
            return pipeline, {"token":token,"transfer":True,"costs":True}
        pipeline, grant = fresh()
        with self.assertRaises(WorkspaceError):
            pipeline.authorize(Pending(),"script",{**args,"script":"Changed story.","consent":grant})
        _, grant = fresh()
        with self.assertRaises(WorkspaceError):
            StagePipeline(self.other,self.other_repo).authorize(Pending(),"script",{**args,"consent":grant})
        self.assertFalse(self.offline.called)

    def test_self_hosted_dispatch_pins_the_actual_worker(self):
        expected="bound-account-A"
        selection={"template":"cog-api","enabled":True,"options":{},"instruction":"","endpointId":expected}
        pipeline=StagePipeline(self.project,self.repo)
        pipeline.settings["script"]=selection
        pipeline.allowance={"script":1}
        dummy={"data":{"story":"Example","spans":[[0,2]]},"files":{}}
        with (patch("stage_pipeline.connection",return_value={"bound":True,"endpointId":expected}),
              patch("stage_pipeline.STAGE_APIS.run",return_value={"data":{},"files":{}}) as target):
            pipeline.dispatch("script",dummy,None)
        self.assertEqual(target.call_args.kwargs.get("expected_endpoint_id"),expected)
        self.assertTrue(target.call_args.kwargs["consent"])
        self.assertEqual(pipeline.allowance["script"],0)

    @unittest.skipUnless(available_ffmpeg(),"Requires the local FFmpeg/FFprobe")
    def test_dispatch_reencodes_guide_pixels_before_any_transfer(self):
        film = FFmpegFilm(available_ffmpeg())
        pic = self.directory / "approved.png"
        run([film.encoder,"-v","error","-f","lavfi","-i","color=green:s=32x32",
             "-frames:v","1","-threads","1",pic],self.directory,15,"fixture")
        raw=pic.read_bytes()
        sentinel=b"unrelated-persistent-workflow-tag"
        chunk=b"tEXt"+b"workflow\x00"+sentinel
        put=struct.pack(">I",len(chunk)-4)+chunk+struct.pack(">I",zlib.crc32(chunk))
        pic.write_bytes(raw[:-12]+put+raw[-12:])
        original=pic.read_bytes()
        def rgba(path):
            return run([film.encoder,"-v","error","-nostdin",*film.input_options(path),"-i",path,"-map","0:v",
                        "-frames:v","1","-threads","1","-pix_fmt","rgba","-f","rawvideo","-"],
                       self.directory,15,"fixture")
        pixels=rgba(pic)
        self.assertEqual(len(pixels),32*32*4)
        transient=[]
        def observe(stage,payload,engine):
            for name in ("first","last"):
                path=payload["files"][name]
                self.assertNotEqual(path,pic)
                self.assertNotIn(sentinel,path.read_bytes())
                self.assertEqual(rgba(path),pixels)
                transient.append(path)
            return {"data":{},"files":{}}
        pipeline=StagePipeline(self.project,self.repo)
        with patch.object(pipeline,"_dispatch",side_effect=observe):
            pipeline.dispatch("video",{"data":{},"files":{"first":pic,"last":pic}},film)
        self.assertEqual(pic.read_bytes(),original)
        self.assertTrue(all(not p.exists() for p in transient))
        broken=self.directory/"missing-pixels.png"
        broken.write_bytes(original[:20])
        with patch.object(pipeline,"_dispatch") as submit, self.assertRaises(WorkspaceError):
            pipeline.dispatch("guides",{"data":{},"files":{"frame":broken}},film)
        self.assertFalse(submit.called)

    @unittest.skipUnless(available_ffmpeg(),"Requires the local FFmpeg/FFprobe")
    def test_director_jobs_apply_paid_voice_once_and_reuse_finished_exports(self):
        self.enable("voice","azure-api")
        pipeline=StagePipeline(self.project,self.repo)
        ff=FFmpegFilm(available_ffmpeg())
        fixture=self.directory/"take-fixture.mp4"
        run([ff.encoder,"-v","error","-nostdin","-f","lavfi","-i","color=red:r=24:s=576x320",
             "-f","lavfi","-i","anullsrc=r=48000:cl=stereo","-t","6.041667","-c:v","libx264",
             "-threads","2","-pix_fmt","yuv420p","-c:a","aac",fixture],self.directory,25,"fixture")
        class LocalClip:
            def available(self):
                pass
            def render(self,directory,take,shot,style,first,last,**options):
                shutil.copyfile(fixture,directory/"clip.mp4")
                return {"seed":1,"elapsedSeconds":.01}
        director=Director(self.project,self.repo,LocalClip(),DirectorMedia(ff),None,DirectorLane(),pipeline)
        with self.assertRaises(WorkspaceError):
            director.start(self.options,"render")
        self.assertFalse(self.offline.called)
        token=pipeline.preview(director,{"operation":"render","request":self.options})["token"]
        sound=BytesIO()
        with wave.open(sound,"wb") as wav:
            wav.setparams((1,2,24000,0,"NONE","not compressed"))
            wav.writeframes(bytes([0,0,0,8,0,0,0,248])*6000)
        self.offline.side_effect=None
        self.offline.return_value=sound.getvalue()
        def wait():
            deadline=monotonic()+60
            while director.lane.active and monotonic()<deadline:
                sleep(.02)
            state=director.read()
            self.assertEqual(state["run"]["state"],"completed",state["run"].get("error"))
            return state
        director.start(self.options|{"consent":{"token":token,"transfer":True,"costs":True}},"render")
        finished=wait()
        self.assertEqual(self.offline.call_count,1)
        receipt=finished["export"]
        self.assertTrue(finished["exportCurrent"])
        self.assertEqual(receipt["frames"],288)
        self.assertEqual(receipt["stageReceipts"]["voice"]["template"],"azure-api")
        for audio in receipt["audioExports"]:
            self.assertTrue(self.repo.verified(audio["sha256"],audio["url"]).is_file())
        self.assertIsNone(self.other_repo.snapshot()[0]["export"])
        same=pipeline.preview(director,{"operation":"export","request":self.options})
        self.assertEqual(same["stages"],[])
        director.start(self.options,"export")
        self.assertEqual(wait()["export"]["id"],receipt["id"])
        self.assertEqual(self.offline.call_count,1)
        controls=StageSettings(self.repo)
        rev,_=controls.read()
        controls.update({"stage":"qc","template":"full-decode","expectedRevision":rev},{})
        changed=StagePipeline(self.project,self.repo)
        director=Director(self.project,self.repo,LocalClip(),DirectorMedia(ff),None,DirectorLane(),changed)
        review=changed.preview(director,{"operation":"export","request":self.options})
        self.assertEqual(review["stages"],[])
        self.assertIsNone(review["token"])
        director.start(self.options,"export")
        remastered=wait()["export"]
        self.assertNotEqual(remastered["id"],receipt["id"])
        self.assertEqual(remastered["stageReceipts"]["voice"]["artifactSource"],"cached")
        self.assertEqual(remastered["stageReceipts"]["voice"]["sha256"],receipt["stageReceipts"]["voice"]["sha256"])
        self.assertTrue(remastered["stageReceipts"]["qc"]["decodedAll"])
        self.assertTrue(self.repo.verified(remastered["stageArtifacts"][0]["sha256"],
                                           remastered["stageArtifacts"][0]["url"]).is_file())
        self.assertEqual(self.offline.call_count,1)

    def test_local_defaults_legacy_export_signature_and_no_grant(self):
        pipeline = StagePipeline(self.project,self.repo)
        self.assertIsNone(pipeline.export_signature())
        preview = pipeline.preview(Pending(), {"operation":"render","request":self.options})
        self.assertEqual(preview, {"stages":[],"token":None})
        pipeline.authorize(Pending(),"render",self.options)
        self.assertEqual(pipeline.allowance,{})
        self.assertFalse(self.offline.called)


class ProviderShapeTest(unittest.TestCase):
    def setUp(self):
        self.accounts, self.project = CommercialAccounts(), uuid4().hex
        self.billed = []
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def enable(self, stage, template):
        return self.accounts.bind(self.project, stage, template, "provider-fixture-key")["endpointId"]

    def test_structured_anthropic_turn_and_invalid_content(self):
        binding = self.enable("script","claude-api")
        payload = {"data":{"story":"A character hops.","spans":[[0,2]]},"files":{}}
        answer = {"content":[{"type":"text", "text":json.dumps({"shots":[{"prompt":"Hop.","caption":""}]})}]}
        with patch.object(self.accounts,"call",return_value=answer) as post:
            output = self.accounts.run(self.project,"script","claude-api",binding,payload,None,self.billed.append)
        self.assertEqual(output["data"]["shots"][0]["prompt"], "Hop.")
        url,headers,body=post.call_args.args
        self.assertEqual(url, "https://api.anthropic.com/v1/messages")
        self.assertIn("x-api-key",headers)
        self.assertEqual(body["model"],MODELS["claude-api"])
        self.assertEqual(json.loads(body["messages"][0]["content"]),payload["data"])
        with patch.object(self.accounts,"call",return_value={"content":[]}), self.assertRaises(WorkspaceError):
            self.accounts.run(self.project,"script","claude-api",binding,payload,None,self.billed.append)
        with patch.object(self.accounts,"call") as invalid, self.assertRaises(WorkspaceError):
            self.accounts.run(uuid4().hex,"script","claude-api",binding,payload,None,self.billed.append)
        self.assertFalse(invalid.called)

    def test_image_text_and_reference_requests_and_invalid_base64(self):
        binding = self.enable("guides","image-api")
        data = {"prompt":"A squirrel on stage.","style":"Flat drawing."}
        reply = {"data":[{"b64_json":base64.b64encode(PNG).decode("ascii")}]}
        with patch.object(self.accounts,"call",return_value=reply) as post:
            result = self.accounts.run(self.project,"guides","image-api",binding,{"data":data},None,self.billed.append)
            self.assertEqual(result["files"]["frame"],PNG)
            url, _, body = post.call_args.args
            self.assertTrue(url.endswith("/v1/images/generations"))
            w,h=map(int,body["size"].split("x"))
            self.assertEqual(w*9,h*16)
            img=self.root / "not-an-external-id.png"
            img.write_bytes(PNG)
            self.accounts.run(self.project,"guides","image-api",binding,{"data":data,"files":{"frame":img}},
                              None,self.billed.append)
            url,_,body=post.call_args.args
            self.assertTrue(url.endswith("/v1/images/edits"))
            self.assertIn(PNG,body)
            self.assertNotIn(str(img).encode(),body)
        with patch.object(self.accounts,"call",return_value={"data":[{"b64_json":"broken!"}]}), self.assertRaises(WorkspaceError):
            self.accounts.run(self.project,"guides","image-api",binding,{"data":data},None,self.billed.append)

    def test_ltx_job_identity_and_guides_checked_before_request(self):
        binding=self.enable("video","ltx-api")
        data={"prompt":"motion","style":"bright","seconds":6}
        with patch("stage_commercial.time.sleep"), patch.object(self.accounts,"call",side_effect=[
                {"id":"actual-job-id"}, {"id":"different-id","status":"completed","result":{"video_url":"https://storage.googleapis.com/bucket/clip.mp4"}}
        ]) as remote, self.assertRaises(WorkspaceError):
            self.accounts.run(self.project,"video","ltx-api",binding,{"data":data},None,self.billed.append)
        self.assertEqual(self.billed,["video"])
        self.assertEqual(remote.call_count,2)
        frame=self.root/"large.png"
        frame.write_bytes(PNG[:-12]+bytes(5_500_000)+PNG[-12:])
        with patch.object(self.accounts,"call") as remote, self.assertRaises(WorkspaceError):
            self.accounts.run(self.project,"video","ltx-api",binding,{"data":data,"files":{"first":frame}},None,self.billed.append)
        self.assertFalse(remote.called)
        self.assertEqual(self.billed,["video"])

    def test_accepted_ltx_job_id_survives_status_and_download_failures_without_another_charge(self):
        binding=self.enable("video","ltx-api")
        data={"prompt":"motion","style":"bright","seconds":6}
        job="captured-LTX-4826"
        accepted={"id":job}
        completed={"id":job,"status":"completed","result":{"video_url":"https://storage.googleapis.com/studio/finished.mp4"}}
        cases=([accepted,OSError("status offline")],[accepted,completed,OSError("download offline")])
        for sequence in cases:
            bills=[]
            with (patch("stage_commercial.time.sleep"),patch.object(self.accounts,"call",side_effect=sequence) as remote,
                  self.assertRaisesRegex(WorkspaceError,job)):
                self.accounts.run(self.project,"video","ltx-api",binding,{"data":data},None,bills.append)
            self.assertEqual(bills,["video"])
            self.assertEqual(remote.call_count,len(sequence))

    @unittest.skipUnless(available_ffmpeg(),"Requires the local FFmpeg/FFprobe")
    def test_azure_escapes_ssml_and_aligns_voice_and_silence_before_elevenlabs_audio(self):
        film = FFmpegFilm(available_ffmpeg())
        raw=self.root/"line.wav"
        run([film.encoder,"-v","error","-f","lavfi","-i","sine=frequency=350:sample_rate=24000:duration=0.9",
             "-ac","1","-c:a","pcm_s16le",raw],self.root,15,"fixture")
        mp3=self.root/"line.mp3"
        run([film.encoder,"-v","error",*film.input_options(raw),"-i",raw,"-c:a","libmp3lame",mp3],self.root,15,"fixture")
        for tid,stage,body in (("azure-api","voice",raw.read_bytes()),("eleven-voice-api","voice",mp3.read_bytes()),
                               ("eleven-effects-api","effects",mp3.read_bytes()),("eleven-music-api","music",mp3.read_bytes())):
            with self.subTest(tid=tid):
                binding=self.enable(stage,tid)
                payload={"data":{"shots":[{"seconds":1,"caption":"A & B <C>","prompt":"A bell."},
                                         {"seconds":1,"caption":"","prompt":""}],
                                 "seconds":2,"frames":48,"fps":24,"options":{}},"files":{}}
                self.billed.clear()
                with patch.object(self.accounts,"call",return_value=body) as fake:
                    result=self.accounts.run(self.project,stage,tid,binding,payload,film,self.billed.append)
                self.assertEqual(self.billed,[stage])
                with wave.open(BytesIO(result["files"]["audio"]),"rb") as w:
                    self.assertEqual((w.getnchannels(),w.getframerate(),w.getnframes()),(2,48000,96000))
                    self.assertGreater(max(array("h",w.readframes(48000))),500)
                    self.assertEqual(set(w.readframes(48000)),{0})
                url,headers,message=fake.call_args.args
                if tid=="azure-api":
                    self.assertEqual(headers["X-Microsoft-OutputFormat"],"riff-24khz-16bit-mono-pcm")
                    self.assertIn(b"A &amp; B &lt;C&gt;",message)
                    self.assertEqual(url,"https://westeurope.tts.speech.microsoft.com/cognitiveservices/v1")
                else:
                    self.assertTrue(url.startswith("https://api.elevenlabs.io/"))
                    self.assertEqual(message["model_id"], MODELS[tid])
                    if stage=="music":
                        self.assertEqual(message["music_length_ms"],3000)

    @unittest.skipUnless(available_ffmpeg(),"Requires the local FFmpeg/FFprobe")
    def test_ltx_single_billed_submit_download_has_no_api_key(self):
        binding = self.enable("video","ltx-api")
        film=FFmpegFilm(available_ffmpeg())
        clip=self.root/"hosted.mp4"
        run([film.encoder,"-v","error","-f","lavfi","-i","color=blue:s=256x144:r=24:d=6",
             "-f","lavfi","-i","sine=frequency=300:duration=6","-c:v","libx264","-threads","2","-c:a","aac",
             "-ac","2","-ar","48000",clip],self.root,25,"fixture")
        url="https://storage.googleapis.com/example/a.mp4"
        job="abcd1234"
        data={"prompt":"wind.","style":"cartoon","seconds":6}
        img=self.root/"guide.png"
        img.write_bytes(PNG)
        with patch("stage_commercial.time.sleep"),patch.object(self.accounts,"call",side_effect=[
                {"id":job,"status":"pending"},{"id":job,"status":"processing"},
                {"id":job,"status":"completed","result":{"video_url":url}},clip.read_bytes()
        ]) as remote:
            result=self.accounts.run(self.project,"video","ltx-api",binding,{"data":data,"files":{"first":img,"last":img}},
                                     film,self.billed.append)
        self.assertEqual(self.billed,["video"])
        self.assertEqual(remote.call_args_list[-1].args,(url,{}))
        self.assertTrue(remote.call_args_list[0].args[0].endswith("/v2/image-to-video"))
        message=remote.call_args_list[0].args[2]
        self.assertTrue(message["last_frame_uri"].startswith("data:image/png;base64,"))
        self.assertNotIn(str(img),json.dumps(message))
        self.assertEqual(result["data"]["jobId"],job)
        take=self.root/"clip.mp4"
        take.write_bytes(result["files"]["video"])
        actual=DirectorMedia(film).inspect_take(take,144,self.root)
        self.assertEqual(actual["sourceFrames"],145)


if __name__ == "__main__":
    unittest.main()

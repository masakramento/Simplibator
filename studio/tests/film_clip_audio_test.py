"""Film-scoped original audio, immutable ASR revisions, rounded master intervals and local-only job gates."""
from array import array
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase,main
from unittest.mock import patch
from uuid import uuid4
import wave

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import bridges
from director_core import MediaRef
from director_storage import DirectorFiles
from film_clip_audio import ClipAudio, interval_asset, render_bound_interval, render_interval, timeline
from film_clip_audio_engine import descriptor,install
from film_clip_audio_routes import get_clip_audio,post_clip_audio
from film_clip_transcript import clean_result,current_job,start_job
from film_ffmpeg import FFmpegFilm
from project_core import MediaService,WorkspaceError
from store import Store,Conflict


def audio_bytes(seconds=4,value=1):
    out=BytesIO()
    with wave.open(out,"wb") as f:
        f.setparams((2,2,48000,0,"NONE",""))
        samples=array("h")
        for i in range(seconds*48000):
            item=(i%375-187)*42*value
            samples.extend((item,-item))
        f.writeframes(samples)
    return out.getvalue()


class ClipAudioTests(TestCase):
    def setUp(self):
        t=TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name)
        private_locks=patch("film_clip_transcript.HOST_LOCK_DIR",self.root)
        private_locks.start()
        self.addCleanup(private_locks.stop)
        self.repo=DirectorFiles(Store(self.root/"a",self.root,seed_examples=False))
        self.other=DirectorFiles(Store(self.root/"b",self.root,seed_examples=False))
        ff=bridges.executable("FFmpeg","ffmpeg.exe") or shutil.which("ffmpeg")
        if not ff:
            self.skipTest("The studio audio editor requires FFmpeg.")
        self.d=SimpleNamespace(repo=self.repo,scope=uuid4().hex,media=SimpleNamespace(film=FFmpegFilm(ff)))
        self.alt=SimpleNamespace(repo=self.other,scope=uuid4().hex,media=self.d.media)
        self.original=audio_bytes()
        self.asset=self.upload(self.repo,self.original)
        self.store=ClipAudio(self.repo)

    def upload(self,repo,data):
        a=MediaService(repo.media).import_file(BytesIO(data),len(data),"track.wav")
        return {"asset":a["id"],"revision":a["revision"]}

    def select(self,**kw):
        req={"expectedRevision":self.store.read()["revision"],"asset":self.asset,**kw}
        return post_clip_audio(self.d,"/select",req)

    def test_absolute_selection_and_riff_are_sample_exact_across_projects_and_history(self):
        src=self.select(startMs=230,endMs=3600)
        self.assertEqual(src["selected"]["durationMs"],4000)
        live=timeline(self.repo)
        self.assertEqual(live["durationMs"],3370)
        path=self.root/"excerpt.wav"
        rec=render_interval(self.repo,self.d.media.film,path,expected_revision=src["revision"])
        self.assertEqual(rec["samples"],161760)
        with wave.open(str(path),"rb") as cut,wave.open(BytesIO(self.original),"rb") as source:
            source.setpos(230*48)
            self.assertEqual(cut.readframes(cut.getnframes()),source.readframes(3370*48))
        with self.assertRaises(WorkspaceError):
            render_interval(self.repo,self.d.media.film,path,expected_revision=src["revision"])
        post_clip_audio(self.d,"/range",{"expectedRevision":src["revision"],"startMs":0,"endMs":2000})
        native=render_bound_interval(self.repo,self.d.media.film,self.root/"bound.wav",SimpleNamespace(
                        asset=MediaRef.parse(self.asset),sha256=live["sha256"],start_ms=230,end_ms=3600))
        self.assertEqual(native["sha256"],rec["sha256"])
        self.assertEqual(timeline(self.repo,src["revision"]),live)
        with self.assertRaises(WorkspaceError):
            timeline(self.other,src["revision"])
        with self.assertRaises(WorkspaceError):
            post_clip_audio(self.alt,"/select",{"expectedRevision":None,"asset":self.asset})
        self.assertEqual(self.repo.pin(MediaRef.parse(self.asset),"audio/wav",128*1024**2,True)[0].path.read_bytes(),self.original)

    def test_only_final_video_frame_can_pad_and_it_never_spills_into_unselected_audio(self):
        src=self.select(startMs=500,endMs=2155)
        target=self.root/"padded.wav"
        receipt=render_interval(self.repo,self.d.media.film,target,expected_revision=src["revision"],start_ms=500,end_ms=1690)
        self.assertEqual(receipt["paddedSamples"],35*48)
        with wave.open(str(target),"rb") as f:
            f.setpos(f.getnframes()-35*48)
            self.assertEqual(f.readframes(35*48),bytes(35*48*4))
        with self.assertRaises(WorkspaceError):
            render_interval(self.repo,self.d.media.film,self.root/"long.wav",expected_revision=src["revision"],end_ms=1700)

    def test_same_rendered_master_is_published_once_under_concurrent_calls(self):
        src=self.select(startMs=100,endMs=3750)
        with ThreadPoolExecutor(max_workers=3) as pool:
            refs=list(pool.map(lambda n:interval_asset(self.d,src["revision"]),range(3)))
        self.assertEqual(len(set(refs)),1)
        self.assertEqual(len(self.repo.media.list()),2)
        self.assertEqual(len(self.other.media.list()),0)
        with self.assertRaises(WorkspaceError):
            interval_asset(self.alt,src["revision"])

    def test_edited_timestamps_and_restored_original_are_immutable(self):
        src=self.select(startMs=100,endMs=3200)
        a={"language":"uk","outcome":"speech","segments":[{"startMs":150,"endMs":1800,"text":"Привіт!"}]}
        evidence={"format":"whisper.cpp-json","clock":"selection-start-ms","outputSha256":"a"*64,
                  "segments":[{"startMs":50,"endMs":1700,"text":" Привіт!"}]}
        recognized=self.store.save_transcript(src["revision"],{**a,"$sourceEvidence":evidence},machine={"id":"fixture"},cache_key="asr-1")
        first=get_clip_audio(self.d,"/transcripts/"+recognized["transcriptRevision"])
        change={**a,"segments":[{"startMs":250,"endMs":1900,"text":"Привіт усім!"}],"expectedRevision":recognized["revision"]}
        edited=post_clip_audio(self.d,"/lyrics",change)
        self.assertEqual(edited["transcript"]["sourceRevision"],first["revision"])
        self.assertNotEqual(edited["transcript"]["revision"],first["revision"])
        current=post_clip_audio(self.d,"/range",{"expectedRevision":edited["revision"],"startMs":500,"endMs":1400})
        self.assertEqual(timeline(self.repo)["segments"][0],{"startMs":0,"endMs":900,"sourceStartMs":250,"sourceEndMs":1900,"text":"Привіт усім!"})
        self.assertEqual(self.store.transcript_at(first["revision"]),first)
        self.assertEqual(first["sourceEvidence"],evidence)
        self.assertNotIn("sourceEvidence",get_clip_audio(self.d,"")["transcript"])
        with self.assertRaises(Conflict):
            post_clip_audio(self.d,"/lyrics",change)
        with self.assertRaises(WorkspaceError):
            get_clip_audio(self.alt,"/transcripts/"+first["revision"])
        detached=post_clip_audio(self.d,"/detach",{"expectedRevision":current["revision"]})
        self.assertIsNone(timeline(self.repo))
        restored=post_clip_audio(self.d,"/restore",{"expectedRevision":detached["revision"],"targetRevision":recognized["revision"]})
        self.assertEqual(restored["transcript"],{k:v for k,v in first.items() if k!="sourceEvidence"})
        self.assertNotEqual(restored["revision"],recognized["revision"])

    def test_track_switch_restores_cues_and_manual_instrumental_classification(self):
        original=self.select(startMs=100,endMs=3050)
        saved=post_clip_audio(self.d,"/lyrics",{"expectedRevision":original["revision"],"language":None,"outcome":"instrumental","segments":[]})
        other=self.upload(self.repo,audio_bytes(value=2))
        new=self.select(asset=other)
        self.assertIsNone(new["transcript"])
        old=self.select()
        self.assertEqual(old["transcript"],saved["transcript"])
        self.assertEqual((old["selected"]["startMs"],old["selected"]["endMs"]),(100,3050))

    def test_silence_and_nonlexical_music_tags_have_no_invented_lyrics(self):
        raw={"result":{"language":"en"},"transcription":[{"offsets":{"from":0,"to":250},"text":"[Music]"},
             {"offsets":{"from":240,"to":1000},"text":"♪"}]}
        self.assertEqual(clean_result(raw,{"startMs":600,"endMs":1600},"auto"),{"language":None,"outcome":"no-speech","segments":[]})
        raw["transcription"].append({"offsets":{"from":850,"to":1200},"text":"Touch the sky!"})
        self.assertEqual(clean_result(raw,{"startMs":600,"endMs":1600},"auto")["segments"],
                         [{"startMs":1450,"endMs":1600,"text":"Touch the sky!"}])
        with self.assertRaises(WorkspaceError):
            clean_result({"transcription":[{"text":"Bad result","offsets":{"from":False,"to":900}}]},
                         {"startMs":0,"endMs":1000},"uk")

    def test_permission_and_payload_validation(self):
        self.select()
        for args in ({"expectedRevision":self.store.read()["revision"],"startMs":False,"endMs":400},
                     {"expectedRevision":self.store.read()["revision"],"startMs":500,"endMs":200}):
            with self.assertRaises(WorkspaceError):
                post_clip_audio(self.d,"/range",args)
        with self.assertRaises(Conflict):
            post_clip_audio(self.d,"/range",{"startMs":0,"endMs":500})
        with self.assertRaises(WorkspaceError):
            post_clip_audio(self.d,"/transcribe",{"expectedRevision":self.store.read()["revision"],"language":["ga"]})
        with self.assertRaises(WorkspaceError):
            install(descriptor()["manifestSha256"],False)
        bad=b"RIFF"+bytes(4)+b"WAVE"+bytes(81)
        malformed=self.upload(self.repo,bad)
        with self.assertRaises(WorkspaceError):
            self.select(asset=malformed)
        row=self.store.read()
        with self.assertRaises(WorkspaceError):
            self.store.save_transcript(row["revision"],{"language":"en","outcome":"instrumental","segments":[{"startMs":100,"endMs":300,"text":"text"}]})

    def test_running_asr_cannot_overwrite_manual_edit_and_job_is_scoped(self):
        import time
        src=self.select()
        started,released=Event(),Event()
        def worker():
            started.set();released.wait(5)
            return self.store.save_transcript(src["revision"],{"language":"en","outcome":"speech","segments":[{"startMs":0,"endMs":150,"text":"old"}]},machine={"id":"test"})
        job=start_job(self.d,"transcribe","fixture",worker)
        self.assertTrue(started.wait(4))
        try:
            self.assertEqual(start_job(self.d,"transcribe","fixture",worker)["id"],job["id"])
            self.assertIsNone(get_clip_audio(self.alt,"/job")["job"])
            with self.assertRaises(WorkspaceError):
                start_job(self.alt,"transcribe","different",lambda:{})
            manual=post_clip_audio(self.d,"/lyrics",{"expectedRevision":src["revision"],"language":"en","outcome":"speech",
                                                    "segments":[{"startMs":0,"endMs":300,"text":"user edit"}]})
        finally:
            released.set()
        for _ in range(100):
            if current_job(self.repo)["state"]!="running":
                break
            time.sleep(.02)
        self.assertEqual(current_job(self.repo)["state"],"failed")
        self.assertEqual(self.store.read()["revision"],manual["revision"])

    def test_dead_worker_is_marked_interrupted_and_source_cannot_be_replaced(self):
        from film_clip_transcript import write_job
        fake={"id":uuid4().hex,"state":"running","kind":"transcribe"}
        write_job(self.repo,fake)
        self.assertEqual(current_job(self.repo)["state"],"interrupted")
        src=self.select()
        local,_=self.repo.pin(MediaRef.parse(self.asset),"audio/wav",128*1024**2,True)
        local.path.write_bytes(audio_bytes(value=2))
        with self.assertRaises(WorkspaceError):
            render_interval(self.repo,self.d.media.film,self.root/"wrong.wav",expected_revision=src["revision"])


if __name__=="__main__":
    main()


"""Exercise stage substitutions on real local media in independent Film workspaces."""
from io import BytesIO
from pathlib import Path
import json
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from director_core import Plan, timed_script
from director_media import DirectorMedia
from director_storage import DirectorFiles
from film_ffmpeg import FFmpegFilm, run
from project_core import MediaService, WorkspaceError
from project_storage import ProjectMedia
from stage_runners import check_stage_inputs, parse_srt, render_stages, settings, story_data, verify_wav
from stage_runners_audio import digest, piper_status, score
from store import Store


def selected(name, **options):
    return {"template": name, "options": options}


def plan():
    shots = timed_script("0-3 | Nesik takes three playful footsteps and rings the bell.")
    shots[0]["caption"] = "Привіт, Несік!"
    return Plan.parse({"title": "Cue", "style": "Cheerful", "shots": shots})


def encoder():
    from bridges import executable
    return executable("FFmpeg", "ffmpeg.exe") or shutil.which("ffmpeg")


class StageContractsTest(unittest.TestCase):
    def test_auto_preserves_provider_detection_and_explicit_language_is_sent_separately(self):
        script=plan()
        self.assertNotIn("language", story_data(script,"voice",{}))
        data=story_data(script,"voice",{"filmLanguage":"uk","pace":110})
        self.assertEqual(data["language"],"uk")
        self.assertEqual(data["options"],{"pace":110})

    def test_default_and_project_isolation(self):
        script = plan()
        self.assertFalse(settings({})["voice"][1])
        with self.assertRaises(WorkspaceError):
            check_stage_inputs(script, {"voice": "piper"})
        with self.assertRaises(WorkspaceError):
            settings({"qc": {"template": "ffprobe", "enabled": False}})
        with self.assertRaises(WorkspaceError):
            settings({"mix": "made-up"})
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            one = Store(base / "one", base, seed_examples=False)
            two = Store(base / "two", base, seed_examples=False)
            voice = BytesIO()
            with wave.open(voice, "wb") as w:
                w.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
                w.writeframes(bytes(16000))
            data = voice.getvalue()
            asset = MediaService(ProjectMedia(one)).import_file(BytesIO(data), len(data), "reading.wav")
            options = {"voice": selected("import-voice", asset={"asset": asset["id"], "revision": asset["revision"]}),
                       "mix": "mix-stems"}
            check_stage_inputs(script, options, DirectorFiles(one))
            with self.assertRaises(WorkspaceError):
                check_stage_inputs(script, options, DirectorFiles(two))
            with self.assertRaises(WorkspaceError):
                check_stage_inputs(script, {"mix": "mix-stems", "music": selected("original-score", tempo=600)})

    def test_returned_subtitle_validation(self):
        cue = "1\n00:00:00,100 --> 00:00:01,000\nПривіт!\n"
        self.assertEqual(parse_srt(cue.encode(), 2), cue)
        for payload in (b"not subtitles", b"\xff", cue.replace("01,000", "03,000").encode(), b"1\n00:00:01,000 --> 00:00:00,100\nBackwards"):
            with self.assertRaises(WorkspaceError):
                parse_srt(payload, 2)


@unittest.skipUnless(encoder(), "Local FFmpeg required")
class StageMediaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.film = FFmpegFilm(encoder())
        cls.media = DirectorMedia(cls.film)
        cls.clip = cls.root / "fixture.mp4"
        run([cls.film.encoder, "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=24",
             "-f", "lavfi", "-i", "sine=frequency=420:sample_rate=48000", "-t", "3.2", "-c:v", "libx264",
             "-threads", "2", "-pix_fmt", "yuv420p", "-c:a", "aac", cls.clip], cls.root, 30, "fixture")
        cls.wave = cls.root / "source.wav"
        score(cls.wave, 3, 120, "upbeat")

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.script = plan()
        shot = self.script.shots[0]
        take = uuid4().hex
        self.cut = self.script.cut({shot.id: {"id": take}})
        self.paths = {take: (self.clip, "video")}
        self.work = Path(tempfile.mkdtemp(dir=self.root))
        self.output = self.work / "output"
        self.output.mkdir()
        self.store = Store(self.work / "film-project", self.root, seed_examples=False)
        self.repo = DirectorFiles(self.store)

    def render(self, stages, callback=None):
        return render_stages(self.media, self.repo, self.script, self.cut, self.paths,
                             self.work, self.output, stages, callback)

    def test_switchable_captions_audio_files_full_decode_and_jpeg(self):
        result = self.render({"music": selected("original-score", mood="curious", tempo=134),
                              "effects": "synth-foley", "captions": "embedded-srt",
                              "mix": selected("mix-stems", sourceGain=20), "qc": "full-decode", "export": "mp4-hq"})
        target = self.output / "film.mp4"
        self.assertEqual((result["width"], result["height"], result["frames"]), (1920, 1080, 72))
        self.assertIn("mov_text", {s["codec_name"] for s in self.film.inspect(target, self.work)["streams"]})
        self.assertIn("Несік", (self.output / "subtitles.srt").read_text(encoding="utf-8"))
        self.assertEqual([0, 71], [result["stageArtifacts"][0]["frameIndexes"][i] for i in (0,-1)])
        self.assertEqual((self.output / "frames.jpg").read_bytes()[:2], b"\xff\xd8")
        self.assertTrue(result["stageReceipts"]["qc"]["decodedAll"])
        self.assertEqual(result["stageReceipts"]["music"]["mood"], "curious")
        self.assertEqual(result["stageReceipts"]["effects"]["events"][0]["cue"], "steps")
        self.assertEqual(result["stageReceipts"]["voice"]["state"], "skipped")
        self.assertEqual({f["file"] for f in result["audioExports"]}, {"soundtrack.wav", "soundtrack.mp3"})
        for record in [*result["audioExports"], *result["stageArtifacts"]]:
            self.assertEqual(digest(self.output / record["file"]),record["sha256"])
        verify_wav(self.output / "soundtrack.wav", 3)
        self.assertGreater(self.film.inspect(self.output / "soundtrack.mp3", self.work)["format"]["duration"], "0")

    def test_defaults_preserve_legacy_film_and_audio_bytes(self):
        legacy_work = self.work / "legacy"
        legacy_out = legacy_work / "out"
        legacy_out.mkdir(parents=True)
        self.media.render(self.cut, self.paths, legacy_work, legacy_out)
        result = self.render({"mix":"source-audio", "qc":"ffprobe", "captions":"timed-srt", "export":"mp4"})
        self.assertEqual(digest(legacy_out / "film.mp4"), digest(self.output / "film.mp4"))
        self.assertEqual(digest(legacy_out / "subtitles.srt"), digest(self.output / "subtitles.srt"))
        self.assertEqual(result["audioExports"], [])
        self.assertEqual(result["stageArtifacts"], [])

    def test_remote_finisher_cannot_hide_extra_frames_behind_local_trim(self):
        def longer(stage, payload):
            self.assertEqual(stage, "export")
            source = payload["files"]["video"]
            long = self.work / "longer.mp4"
            run([self.film.encoder, "-v", "error", "-nostdin", "-stream_loop", "1",
                 *self.film.input_options(source), "-i", source, "-t", "4", "-map", "0:v:0",
                 "-map", "0:a:0", "-c", "copy", long], self.work, 20, "fixture")
            return {"files":{"video":long.read_bytes()}}
        with self.assertRaises(WorkspaceError):
            self.render({"export":"bento-api"}, longer)
        self.assertIsNone(self.repo.snapshot()[0]["export"])

    def test_imported_dry_voice_and_sound_with_off_subtitles(self):
        body = self.wave.read_bytes()
        media = MediaService(ProjectMedia(self.store)).import_file(BytesIO(body), len(body), "recording.wav")
        ref = {"asset": media["id"], "revision": media["revision"]}
        result = self.render({"voice": selected("import-voice", asset=ref), "music": selected("import-music", asset=ref),
                              "effects": selected("import-effects", asset=ref), "mix": selected("mix-stems", audioFormat="wav"),
                              "captions": {"template": "timed-srt", "enabled": False}})
        self.assertEqual(result["stageReceipts"]["voice"]["sha256"], media["sha256"])
        self.assertEqual(result["stageReceipts"]["mix"]["sources"], ["source","voice","music","effects"])
        self.assertFalse((self.output / "subtitles.srt").exists())
        self.assertFalse((self.output / "soundtrack.mp3").exists())
        self.assertEqual(len(self.film.inspect(self.output / "film.mp4", self.work)["streams"]), 2)

    def test_keyed_adapters_are_called_with_minimal_scoped_inputs(self):
        calls = {}
        def callback(stage, payload):
            calls[stage] = payload
            self.assertEqual(payload["data"]["frames"], 72)
            if stage in ("voice","music","effects","mix"):
                if stage == "voice":
                    self.assertNotIn("prompt", payload["data"]["shots"][0])
                    self.assertNotIn("style", payload["data"])
                if stage == "mix":
                    self.assertEqual(set(payload["files"]), {"source","voice","music","effects"})
                return {"files": {"audio": self.wave.read_bytes()}}
            if stage == "captions":
                return {"files": {"captions": b"1\n00:00:00,250 --> 00:00:01,500\nYes!\n"}}
            if stage == "export":
                self.assertTrue(payload["files"]["captions"].is_file())
                return {"files": {"video": payload["files"]["video"].read_bytes()}}
            if stage == "qc":
                return {"data": {"passed":True, "frames":72}, "files": {}}
            raise AssertionError(stage)
        result = self.render({stage:"bento-api" for stage in ("voice","music","effects","mix","captions","qc","export")}, callback)
        self.assertEqual(len(calls), 7)
        self.assertEqual(result["stageReceipts"]["qc"]["template"], "bento-api")
        self.assertIn("Yes!", (self.output / "subtitles.srt").read_text(encoding="utf-8"))
        self.assertIn("mov_text", {s["codec_name"] for s in self.film.inspect(self.output / "film.mp4", self.work)["streams"]})

    def test_api_mixer_receives_selected_intervals_and_strips_source_metadata(self):
        long_mp3 = self.work / "long.mp3"
        run([self.film.encoder, "-v", "error", "-f", "lavfi", "-i",
             "sine=frequency=370:sample_rate=44100:duration=8", "-metadata", "comment=outside-cut-private",
             "-c:a", "libmp3lame", long_mp3], self.work, 20, "fixture")
        blob = long_mp3.read_bytes()
        self.assertIn(b"outside-cut-private", blob)
        media = MediaService(ProjectMedia(self.store)).import_file(BytesIO(blob), len(blob), "long.mp3")
        ref = {"asset": media["id"], "revision": media["revision"]}
        def callback(stage, payload):
            self.assertEqual(stage, "mix")
            audio = payload["files"]["voice"]
            self.assertEqual(audio.suffix, ".wav")
            verify_wav(audio, 3)
            self.assertNotIn(b"outside-cut-private", audio.read_bytes())
            return {"files":{"audio":self.wave.read_bytes()}}
        out = self.render({"voice":selected("import-voice", asset=ref), "mix":"cog-api"}, callback)
        self.assertEqual(out["stageReceipts"]["mix"]["transferSampleRate"], 48000)

    def test_bad_remote_audio_and_qc_do_not_publish(self):
        selected_stages = {"music":"cog-api","mix":"mix-stems"}
        with self.assertRaises(WorkspaceError):
            self.render(selected_stages, lambda stage, payload: {"files":{"audio": b"RIFFBAD"}})
        self.assertFalse((self.output / "film.mp4").exists())
        with self.assertRaises(WorkspaceError):
            self.render({"qc":"fixture-api"}, lambda stage, payload: {"data":{"passed": True,"frames":6}})
        self.assertIsNone(self.repo.snapshot()[0]["export"])

    def test_holos_contract_checks_installation_and_fits_24khz_lines(self):
        stages = {"voice":selected("holos", speaker="fixture", pace=108),
                  "mix":selected("mix-stems", audioFormat="wav", sourceGain=0)}
        with patch("stage_runners.holos_status", return_value={"installed":False, "speakers":[]}):
            with self.assertRaises(WorkspaceError):
                check_stage_inputs(self.script, stages, self.repo)
        def generate(directory, lines, speaker, pace):
            self.assertEqual((lines,speaker,pace), (["Привіт, Несік!"],"fixture",108))
            with wave.open(str(directory / "line-0.wav"),"wb") as track:
                track.setparams((1,2,24000,0,"NONE","not compressed"))
                track.writeframes(bytes([0,10,0,0,0,246,0,0]) * 6000)
            return {"engineVersion":"fixture"}
        status={"installed":True,"speakers":["fixture"],"sampleRate":24000}
        with (patch("stage_runners.holos_status",return_value=status),
              patch("stage_runners_audio.holos_status",return_value=status),
              patch("stage_runners_audio.holos_render_lines",side_effect=generate)):
            result=self.render(stages)
        verify_wav(self.output / "soundtrack.wav",3)
        receipt=result["stageReceipts"]["voice"]
        self.assertEqual((receipt["template"],receipt["sampleRate"],receipt["cues"][0]["spokenSeconds"]),
                         ("holos",24000,1.0))

    def test_film_language_drives_local_speech_and_real_caption_track(self):
        data = self.script.dto()
        data["shots"][0]["caption"] = "Guten Morgen!"
        self.script = Plan.parse(data)
        self.cut = self.script.cut({self.script.shots[0].id: {"id": next(iter(self.paths))}})
        lang = SimpleNamespace(language=lambda code: {"id":"de","bcp47":"de-DE","iso639_2":"deu"})
        def say(directory, lines, speaker, pace, language):
            self.assertEqual((lines,speaker,pace,language),(["Guten Morgen!"],"de-thorsten",110,"de"))
            with wave.open(str(directory/"line-0.wav"), "wb") as track:
                track.setparams((1,2,22050,0,"NONE","not compressed"))
                track.writeframes(bytes([0,0,0,20])*11025)
            return {"sampleRate":22050,"engine":"piper","voice":speaker}
        packs = SimpleNamespace(selected_voice=lambda code,speaker:{"id":"de-thorsten","installed":True},
                                render_lines=say)
        config = {"voice":selected("piper",filmLanguage="de",pace=110), "mix":"mix-stems",
                  "captions":selected("embedded-srt",filmLanguage="de")}
        with patch.dict(sys.modules,{"film_languages":lang,"film_voice_packs":packs}):
            with self.assertRaises(WorkspaceError):
                check_stage_inputs(self.script,dict(config,voice=selected("holos",filmLanguage="de")))
            result=self.render(config)
        self.assertEqual(result["stageReceipts"]["voice"]["language"],"de-DE")
        self.assertEqual(result["stageReceipts"]["voice"]["speaker"],"de-thorsten")
        output=self.output/"film.mp4"
        info=run([self.film.probe,"-v","error",*self.film.input_options(output),"-select_streams","s:0",
                  "-show_entries","stream_tags=language","-of","json",output],self.work,10,"test")
        self.assertEqual(json.loads(info)["streams"][0]["tags"]["language"],"deu")

    def test_supertonic_expression_and_film_dialogue_use_the_actual_selected_language(self):
        lang = SimpleNamespace(language=lambda code: {"id":"pl","bcp47":"pl-PL","iso639_2":"pol"})
        data = self.script.dto()
        data["shots"][0]["caption"] = "Dzień dobry!"
        self.script=Plan.parse(data)
        self.cut=self.script.cut({self.script.shots[0].id: {"id": next(iter(self.paths))}})
        def say(directory,lines,speaker,pace,language,expression):
            self.assertEqual((lines,speaker,language,expression),(["Dzień dobry!"],"F3","pl","laugh"))
            with wave.open(str(directory/"line-0.wav"), "wb") as track:
                track.setparams((1,2,44100,0,"NONE","not compressed"))
                track.writeframes(bytes([0,0,0,20])*22050)
            return {"sampleRate":44100,"engine":"Supertonic","expression":expression}
        status={"installed":True,"languages":["pl","uk"],"speakers":["F1","F3"]}
        native=SimpleNamespace(render_lines=say,status=lambda:status)
        with patch.dict(sys.modules,{"film_languages":lang,"stage_multilingual_voice":native}):
            result=self.render({"voice":selected("supertonic",filmLanguage="pl",expression="laugh",speaker="F3"),
                                "mix":selected("mix-stems",audioFormat="mp3")})
        receipt=result["stageReceipts"]["voice"]
        self.assertEqual((receipt["language"],receipt["sampleRate"],receipt["expression"]),("pl-PL",44100,"laugh"))

    def test_only_local_generators_use_project_stem_cache(self):
        stages={"music":selected("original-score",tempo=124),"effects":"synth-foley","mix":"mix-stems"}
        calls=[]
        cache={}
        def stem_cache(stage, template, options, output, generate):
            calls.append((stage,template))
            if stage in cache:
                data, details=cache[stage]
                output.write_bytes(data)
                return details
            details=generate()
            cache[stage]=(output.read_bytes(),details)
            return details
        first=render_stages(self.media,self.repo,self.script,self.cut,self.paths,
                            self.work,self.output,stages,stem_cache=stem_cache)
        work=self.work/"second"
        out=work/"out"
        out.mkdir(parents=True)
        with patch("stage_runners.generate_stem",side_effect=AssertionError("cache missed on repeated export")):
            repeated=render_stages(self.media,self.repo,self.script,self.cut,self.paths,work,out,stages,
                                   stem_cache=stem_cache)
        self.assertEqual(calls,[("music","original-score"),("effects","synth-foley")]*2)
        self.assertEqual(first["stageReceipts"],repeated["stageReceipts"])

    @unittest.skipUnless("lada" in piper_status()["speakers"], "Local pinned Ukrainian Piper required")
    def test_installed_piper_generates_real_timed_dialogue(self):
        result = self.render({"voice":selected("piper", speaker="lada", pace=104),
                              "mix":selected("mix-stems", audioFormat="wav", sourceGain=0)})
        receipt = result["stageReceipts"]["voice"]
        self.assertEqual(receipt["language"], "uk-UA")
        self.assertEqual(receipt["speaker"], "lada")
        self.assertEqual(receipt["pace"], 104)
        self.assertGreater(receipt["cues"][0]["spokenSeconds"], .15)
        with wave.open(str(self.output / "soundtrack.wav"), "rb") as w:
            self.assertGreater(len(set(w.readframes(w.getnframes()))), 35)


if __name__ == "__main__":
    unittest.main()

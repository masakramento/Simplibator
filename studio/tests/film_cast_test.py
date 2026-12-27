"""Project isolation, casting history, performance rights and provider consent for mixed dialogue."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
import math
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4
import wave

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from director_core import Plan, Shot, stable_hash
from director_media import DirectorMedia
from director_storage import DirectorFiles
from film_cast import Casting, line_slots, resolve
from film_cast_audio import batches, inputs, render
from film_cast_routes import get_cast, post_cast
from film_cast_voices import catalog
from film_characters import CharacterLibrary
from film_ffmpeg import FFmpegFilm
from project_core import MediaService, WorkspaceError
from stage_pipeline import StagePipeline
from stage_settings import StageSettings
from store import Conflict,Store


def wave_bytes(seconds,rate=16000):
    from array import array
    file=BytesIO()
    with wave.open(file,"wb") as f:
        f.setparams((1,2,rate,0,"NONE",""))
        cycle=[round(2500*math.sin(i*2*math.pi/40)) for i in range(40)]
        count=round(seconds*rate)
        f.writeframes(array("h",(cycle*(count//len(cycle)+1))[:count]).tobytes())
    return file.getvalue()


class CastingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.repo=DirectorFiles(Store(self.root/"one",self.root,seed_examples=False))
        self.other=DirectorFiles(Store(self.root/"two",self.root,seed_examples=False))
        self.cast=Casting(self.repo)
        self.actor=CharacterLibrary(self.repo).create({"name":"Private role"})["id"]
        self.second=CharacterLibrary(self.repo).create({"name":"Stage role"})["id"]
        self.project=uuid4().hex
        self.shot=Shot(uuid4().hex,8,"A private visual.", "Private sentence.\nPublic words.")
        self.plan=Plan.parse({"title":"Test","style":"Private style","shots":[self.shot.dto()]})
        self.repo.save_plan(self.plan,None)
        self.settings=StageSettings(self.repo)
        self.settings.set_language({"expectedRevision":self.settings.read()[0],"language":"en"})

    def change(self,action,**params):
        revision,cfg=self.settings.read()
        state=self.repo.snapshot()[0]
        return self.cast.save(action,{"expectedRevision":cfg.get("$cast",{}).get("revision"),"stageRevision":revision,
                                      "language":cfg["$language"],"planRevision":state["revision"],**params})

    def configure(self):
        self.change("profile",actor=self.actor,profile={"voice":"child-bright"})
        self.change("profile",actor=self.second,profile={"voice":"stage"})
        self.change("assign",shot=self.shot.id,actor=self.actor)
        self.change("assign",shot=self.shot.id,line=line_slots(self.shot)[1]["line"],actor=self.second)
        self.change("enable",enabled=True)

    def test_roles_and_performance_rights_are_scoped_and_revisions_recoverable(self):
        previous=self.change("profile",actor=self.actor,profile={"voice":"child-gentle"})["revision"]
        original=CharacterLibrary(self.other).create({"name":"Other Film"})["id"]
        with self.assertRaises(WorkspaceError):
            self.change("profile",actor=original,profile={"voice":"child-bright"})
        self.configure()
        with self.assertRaises(WorkspaceError):
            Casting(self.other).at(previous)
        self.assertEqual(self.cast.at(previous)["profiles"][self.actor]["en"]["voice"],"child-gentle")
        after=self.change("restore",targetRevision=previous)
        self.assertEqual(self.cast.at(after["revision"])["profiles"][self.actor]["en"]["voice"],"child-gentle")
        self.assertTrue(self.cast.history()[0]["parent"])
        self.assertFalse(Casting(self.other).history())
        raw=wave_bytes(.6)
        local=MediaService(self.repo.media).import_file(BytesIO(raw),len(raw),"original.wav")
        foreign=MediaService(self.other.media).import_file(BytesIO(raw),len(raw),"same.wav")
        line=line_slots(self.shot)[0]["line"]
        fields={"shot":self.shot.id,"line":line}
        with self.assertRaises(WorkspaceError):
            self.change("recording",**fields,asset={"asset":local["id"],"revision":local["revision"]})
        with self.assertRaises(WorkspaceError):
            self.change("recording",**fields,asset={"asset":foreign["id"],"revision":foreign["revision"]},authorized=True)
        self.change("recording",**fields,asset={"asset":local["id"],"revision":local["revision"]},authorized=True)
        cast=self.settings.read()[1]["$cast"]
        self.assertEqual(resolve(self.plan,cast,"en")[0]["recording"]["sha256"],local["sha256"])
        rewritten=Plan.parse({"title":"Edited","shots":[{**self.shot.dto(),"caption":"Different words."}]})
        self.assertIsNone(resolve(rewritten,cast,"en")[0]["recording"])
        self.assertIsNone(resolve(self.plan,cast,"de")[0]["recording"])

    def test_concurrent_cast_edits_and_changed_lines_require_a_fresh_revision(self):
        stage_revision=self.settings.read()[0]
        req={"language":"en","expectedRevision":None,"stageRevision":stage_revision,"actor":self.actor}
        def write(voice):
            try:
                self.cast.save("profile",{**req,"profile":{"voice":voice}})
                return "saved"
            except Conflict:
                return "conflict"
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(write,("child-gentle","child-bright")),("saved","conflict"))
        with self.assertRaises(Conflict):
            self.cast.save("enable",{**req,"enabled":True})
        with self.assertRaises(Conflict):
            self.change("assign",shot=self.shot.id,line="removed-line",actor=self.actor)
        repeated=Shot(uuid4().hex,3,"Talk.","Yes!\nYes!\nLet's go.")
        local=line_slots(repeated)
        self.assertNotEqual(local[0]["line"],local[1]["line"])
        self.assertEqual([entry["start"] for entry in local],[0]+[entry["end"] for entry in local[:-1]])
        self.assertEqual(local[-1]["end"],72)

    def test_adult_child_and_language_compatible_voices(self):
        rows=catalog("uk")
        teen=next(v for v in rows if v["id"]=="holos-child-boy-mid-warm")
        self.assertEqual(teen["group"],"youth")
        self.assertIn("teen",teen["name"]["en"].lower())
        for lang in ("uk","en","de","fr","pl","mt","ga"):
            for voice in [r for r in catalog(lang) if r["group"]=="child"]:
                self.assertIn("Fictional",voice["name"]["en"])
                self.assertEqual(voice["processing"],"local-pitch-v1")
                self.assertTrue(voice["notice"])
        self.configure()
        key=inputs(self.plan,self.settings.read()[1]["$cast"],"en","supertonic",{},lambda t,o:[t,o["speaker"]])
        self.settings.set_language({"expectedRevision":self.settings.read()[0],"language":"de"})
        self.change("profile",actor=self.actor,profile={"voice":"child-gentle"})
        german=self.settings.read()[1]["$cast"]
        self.assertEqual(key,inputs(self.plan,german,"en","supertonic",{},lambda t,o:[t,o["speaker"]]))
        self.assertEqual(resolve(self.plan,german,"de")[0]["choice"]["contour"],"gentle")
        self.assertEqual(resolve(self.plan,german,"en")[0]["choice"]["contour"],"bright")

    def test_only_stage_inherited_lines_appear_in_a_provider_quote_and_transfer(self):
        self.configure()
        self.settings.update({"stage":"voice","template":"azure-api","enabled":True,"options":{},
                              "expectedRevision":self.settings.read()[0]}, {"bound":True,"endpointId":"fixture"})
        self.change("profile",actor=self.second,profile={"voice":"stage","providerTemplate":"azure-api",
                                                        "providerVoice":"en-GB-RyanNeural"})
        pipeline=StagePipeline(self.project,self.repo)
        payload={"expectedRevision":self.repo.snapshot()[0]["revision"]}
        director=SimpleNamespace(repo=self.repo,stages=pipeline,shot_rows=lambda plan,state:[])
        with patch("stage_pipeline.connection", return_value={"bound":True,"endpointId":"fixture","endpoint":"https://example.test"}):
            quote=pipeline.preview(director,{"operation":"export","request":payload})
            self.assertEqual(len(quote["stages"]),1)
            self.assertEqual(quote["stages"][0]["units"],{"characters":len("Public words.")})
            self.assertEqual(quote["stages"][0]["calls"],1)
            with self.assertRaises(WorkspaceError):
                pipeline.authorize(director,"export",payload)
            pipeline.authorize(director,"export",{**payload,"consent":{"transfer":True,"costs":True,"token":quote["token"]}})
        options=pipeline.localized()["voice"]["options"]
        _,data=next(batches(resolve(self.plan,pipeline.cast,"en"),options,"azure-api"))
        wire=json.dumps(data)
        for secret in ("Private","Stage role",self.actor,self.second,self.shot.id,"$cast"):
            self.assertNotIn(secret,wire)
        self.assertEqual(data["shots"][0]["caption"],"Public words.")
        self.assertEqual(data["options"]["speaker"],"en-GB-RyanNeural")
        with self.assertRaises(WorkspaceError):
            list(batches(resolve(self.plan,pipeline.cast,"en"),options,"eleven-voice-api"))
        self.change("assign",shot=self.shot.id,line=line_slots(self.shot)[1]["line"],actor=self.actor)
        pipeline=StagePipeline(self.project,self.repo)
        self.assertEqual(pipeline.preview(director,{"operation":"export","request":payload})["stages"],[])

    def test_fully_local_cast_ignores_unused_global_provider_and_previews_never_send_dialogue(self):
        self.configure()
        self.change("assign",shot=self.shot.id,line=line_slots(self.shot)[1]["line"],actor=self.actor)
        before=StagePipeline(self.project,self.repo).export_signature()
        self.settings.update({"stage":"voice","template":"azure-api","enabled":True,"options":{},
                              "expectedRevision":self.settings.read()[0]}, {"bound":True,"endpointId":"fixture"})
        pipeline=StagePipeline(self.project,self.repo)
        self.assertEqual(before,pipeline.export_signature())
        mocked=SimpleNamespace(repo=self.repo,stages=pipeline)
        with patch("stage_pipeline.COMMERCIAL.run",side_effect=AssertionError):
            with self.assertRaisesRegex(WorkspaceError,"local synthesis"):
                post_cast(mocked,"/preview",{"stageRevision":pipeline.revision,"language":"en",
                                            "profile":{"voice":"stage"},"text":"Private audition."})
        self.change("profile",actor=self.actor,profile={"voice":"child-gentle"})
        self.assertNotEqual(before,StagePipeline(self.project,self.repo).export_signature())

    def test_reassigning_a_recorded_character_requires_a_new_line_permission(self):
        self.configure()
        raw=wave_bytes(.6)
        clip=MediaService(self.repo.media).import_file(BytesIO(raw),len(raw),"line.wav")
        ref={"asset":clip["id"],"revision":clip["revision"]}
        line=line_slots(self.shot)[0]["line"]
        self.change("recording",shot=self.shot.id,line=line,asset=ref,authorized=True)
        self.change("assign",shot=self.shot.id,line=line,actor=self.second)
        with self.assertRaisesRegex(WorkspaceError,"Reconfirm"):
            resolve(self.plan,self.settings.read()[1]["$cast"],"en")
        self.change("recording",shot=self.shot.id,line=line,asset=ref,authorized=True)
        recorded=resolve(self.plan,self.settings.read()[1]["$cast"],"en")[0]["recording"]
        self.assertEqual(recorded["actor"],self.second)
        self.assertTrue(recorded["authorizedAt"])

    def test_published_child_voices_use_regional_ssml_and_provider_consent(self):
        from xml.etree import ElementTree
        from film_cast import validate_profile
        from film_cast_azure import CHILD_VOICES, voice_locale
        from stage_commercial import CommercialAccounts
        from stage_settings import spec_options

        class Captured(Exception):
            pass

        recorded=[]
        def capture(url, headers, body, **options):
            recorded.append((url,ElementTree.fromstring(body),options["mime"]))
            raise Captured()

        self.assertEqual(sum(map(len,CHILD_VOICES.values())),7)
        line="Look & listen <now>!"
        for lang,names in CHILD_VOICES.items():
            choices={row["providerVoice"]:row for row in catalog(lang) if row["group"]=="cloud-child"}
            self.assertCountEqual(choices,names)
            for name in names:
                with self.subTest(voice=name):
                    locale=name.rsplit("-",1)[0]
                    self.assertEqual(voice_locale(lang,name),locale)
                    self.assertIn(name,spec_options("voice","azure-api",lang)["speaker"]["values"])
                    profile={"voice":choices[name]["id"]}
                    self.assertEqual(validate_profile(profile,lang,"azure-api")["providerVoice"],name)
                    with self.assertRaises(WorkspaceError):
                        validate_profile(profile,lang,"piper")
                    data={"language":lang,"seconds":2,"options":{"speaker":name},"shots":[{"seconds":2,"caption":line}]}
                    with self.assertRaises(Captured):
                        CommercialAccounts().sound("azure-api","fixture",data,None,capture)
                    url,xml,mime=recorded[-1]
                    self.assertEqual(xml.get("{http://www.w3.org/XML/1998/namespace}lang"),locale)
                    self.assertEqual((xml[0].get("name"),xml[0].text),(name,line))
                    self.assertTrue(url.startswith("https://westeurope.tts.speech.microsoft.com/"))
                    self.assertEqual(mime,"application/ssml+xml")
        self.assertIsNone(voice_locale("uk","en-US-AnaNeural"))
        self.assertFalse(any(row["group"]=="cloud-child" for row in catalog("pl")))
        self.settings.update({"stage":"voice","template":"azure-api","enabled":True,"options":{},
                              "expectedRevision":self.settings.read()[0]}, {"bound":True,"endpointId":"fixture"})
        self.change("profile",actor=self.actor,profile={"voice":"azure-child-en-US-AnaNeural"})
        self.change("assign",shot=self.shot.id,actor=self.actor)
        pipeline=StagePipeline(self.project,self.repo)
        saved=pipeline.cast["profiles"][self.actor]["en"]
        self.assertEqual((saved["providerTemplate"],saved["providerVoice"]),("azure-api","en-US-AnaNeural"))
        with patch("stage_pipeline.COMMERCIAL.run",side_effect=AssertionError):
            with self.assertRaisesRegex(WorkspaceError,"local synthesis"):
                post_cast(SimpleNamespace(repo=self.repo,stages=pipeline),"/preview",{"stageRevision":pipeline.revision,
                          "language":"en","profile":saved,"text":"Private."})
        batch=list(batches(resolve(self.plan,pipeline.cast,"en"),{"filmLanguage":"en"},"azure-api"))
        self.assertEqual(batch[0][1]["options"]["speaker"],"en-US-AnaNeural")
        self.assertEqual(len(recorded),7)

    def test_mixed_recording_and_provider_fixture_keep_order_duration_and_attribution(self):
        from bridges import executable
        encoder=executable("FFmpeg","ffmpeg.exe") or shutil.which("ffmpeg")
        if not encoder:
            self.skipTest("FFmpeg required for real audio transport")
        self.configure()
        original=wave_bytes(.9)
        media=MediaService(self.repo.media).import_file(BytesIO(original),len(original),"performance.wav")
        self.change("recording",shot=self.shot.id,line=line_slots(self.shot)[0]["line"],
                    asset={"asset":media["id"],"revision":media["revision"]},authorized=True)
        cast=self.settings.read()[1]["$cast"]
        calls=[]
        def callback(stage,payload):
            self.assertEqual(stage,"voice")
            calls.append(payload)
            return {"files":{"audio":wave_bytes(payload["data"]["seconds"])},"data":{"resultKey":"test"}}
        output=self.root/"voice.wav"
        receipt=render(output,FFmpegFilm(encoder),self.repo,self.plan,"azure-api",
                       {"filmLanguage":"en","$cast":cast,"$endpointId":"fixture"},callback)
        with wave.open(str(output),"rb") as file:
            self.assertEqual((file.getframerate(),file.getnframes()),(48000,8*48000))
        self.assertEqual(len(calls),1)
        self.assertEqual([c["engine"] for c in receipt["cues"]],["authorized-recording","azure-api"])
        self.assertEqual(receipt["cues"][0]["sha256"],media["sha256"])
        self.assertEqual(receipt["cues"][1]["endpointId"],"fixture")
        self.assertEqual(receipt["cues"][1]["speaker"],"en-GB-SoniaNeural")
        self.assertEqual(receipt["cues"][1]["speakerLocale"],"en-GB")
        self.assertEqual(receipt["cues"][1]["model"],"Azure Speech neural")
        self.assertNotIn("fixture",json.dumps(calls))
        self.assertNotIn("Private",json.dumps(calls))


if __name__=="__main__":
    unittest.main()

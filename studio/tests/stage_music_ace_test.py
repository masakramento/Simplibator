"""Exercise ACE-Step graph edits, install receipts and real offline timeline assembly."""
from array import array
from collections import Counter
from copy import deepcopy
import hashlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import shutil
import sys
import tempfile
import unittest
import wave

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

import bridges
from film_ffmpeg import FFmpegFilm, run
from project_core import WorkspaceError
import stage_music_ace as ace
import stage_music_ace_install as package


def encoder():
    return bridges.executable("FFmpeg","ffmpeg.exe") or shutil.which("ffmpeg")


class NativeMusicContractTest(unittest.TestCase):
    def test_six_hundred_second_limit_and_beat_aligned_overlaps(self):
        for bpm in (80,84,91,120,132,167,168):
            for seconds in (1,3,9,10,59,60,61,82,119,191,300,597,600):
                parts=ace.segment_plan(seconds,bpm)
                self.assertEqual(sum(p["samples"]-p["overlapSamples"] for p in parts), seconds*ace.RATE)
                self.assertEqual(parts[0]["startSample"],0)
                for p in parts:
                    self.assertLessEqual(p["generatedSeconds"],60)
                    self.assertGreaterEqual(p["generatedSeconds"],10)
                    self.assertLessEqual(p["samples"]-p["generatedSeconds"]*ace.RATE,1)
                    self.assertGreater(p["samples"],p["overlapSamples"])
                for before,after in zip(parts,parts[1:]):
                    self.assertEqual(before["startSample"]+before["samples"]-after["overlapSamples"],after["startSample"])
                    self.assertAlmostEqual(after["overlapSamples"],240*ace.RATE/bpm,delta=.5)
        for bad in (0,601,True,-1,3.5):
            with self.assertRaises(WorkspaceError):
                ace.segment_plan(bad,120)

    def test_native_edits_only_change_allowed_controls(self):
        options={"mood":"curious","tempo":138,"seed":17,"musicPrompt":"Bass clarinet answers the marimba."}
        graph=ace.build_graph(options,300,section=2,prefix="Studio-ACE-test")
        self.assertEqual(set(ace.NODES),{v["class_type"] for v in graph.values()})
        self.assertEqual(graph["2"]["inputs"]["duration"],graph["5"]["inputs"]["seconds"])
        self.assertEqual(graph["6"]["inputs"]["seed"],17+2*65537)
        self.assertIn("Bass clarinet",graph["2"]["inputs"]["tags"])
        edit=deepcopy(graph)
        edit["2"]["inputs"]["temperature"]=.69
        edit["6"]["inputs"]["steps"]=9
        edit["2"]["inputs"]["keyscale"]="E major"
        edit["4"]["inputs"]["shift"]=2.7
        saved=ace.editable_fields(graph,edit)
        final=ace.build_graph(dict(options,workflowSettings=saved),300,section=2,prefix="Studio-ACE-test")
        self.assertEqual(final,edit)
        other=ace.build_graph(dict(options,workflowSettings=saved),22,section=0,prefix="Studio-ACE-other")
        self.assertEqual(other["6"]["inputs"]["steps"],9)
        self.assertEqual(other["2"]["inputs"]["duration"],22.)
        self.assertIn("-other",other["8"]["inputs"]["filename_prefix"])
        for key,port,val in [("1","ckpt_name","other.safetensors"),("6","steps",6000),("6","steps",True),
                             ("6","seed",123),("6","positive",["2",False]),("2","duration",12),
                             ("2","tags","Edited private script"),("8","filename_prefix","other/name")]:
            edited=deepcopy(graph)
            edited[key]["inputs"][port]=val
            with self.assertRaises(WorkspaceError):
                ace.editable_fields(graph,edited)
        with self.assertRaises(WorkspaceError):
            ace.build_graph(dict(options,workflowSettings={"8":{"filename_prefix":"other/name"}}),9)
        with self.assertRaises(WorkspaceError):
            ace.build_graph(dict(options,musicPrompt="x"*1001),9)
        with self.assertRaises(WorkspaceError):
            ace.editable_fields(graph,dict(graph,**{"10":{"class_type":"Else","inputs":{}}}))

    def test_foreign_job_and_non_audio_output_never_open_a_url(self):
        with patch.object(ace.LOCAL_HTTP,"open",side_effect=AssertionError("must not contact another job")):
            for descriptor in ({"filename":"other_00001.flac","type":"output","subfolder":"audio"},
                               {"filename":"abc_00001.flac","type":"input","subfolder":"audio"},
                               {"filename":"abc_00001.flac","type":"output","subfolder":"other"}):
                with self.assertRaises(WorkspaceError):
                    ace.download_flac(descriptor,"abc",Path("never-created.flac"))

    def test_catalog_has_bounded_stat_reads_and_before_use_hash_rejects_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)/"package"
            folder.mkdir()
            data=b"reviewed fixture"
            with patch.object(package,"destination",return_value=folder), patch.object(
                    package,"FILES",(("audio.bin",len(data),hashlib.sha256(data).hexdigest(),"https://huggingface.co"),)):
                (folder/"audio.bin").write_bytes(data)
                self.assertFalse(package.available())
                self.assertTrue(package.verify_install())
                package.write_receipt(folder)
                with patch.object(package,"file_hash", side_effect=AssertionError("catalog rehashed the model")):
                    self.assertTrue(package.tool_catalog()[0]["installed"])
                (folder/"audio.bin").write_bytes(b"x"*len(data))
                self.assertFalse(package.verify_install())
                self.assertFalse(package.available())

    def test_resumable_pinned_ranges_and_recoverable_integrity_failure(self):
        payload=b"reviewed range sequence"*600
        expected=hashlib.sha256(payload).hexdigest()
        calls=[]
        class Reply:
            def __init__(self, start, end):
                self.status_code=206
                self.start,self.end=start,end
                self.headers={"Content-Range":f"bytes {start}-{end}/{len(payload)}"}
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def iter_content(self, size):
                yield payload[self.start:self.end+1]
        class LocalCDN:
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def get(self,uri,**kwargs):
                self_uri="https://test.invalid/reviewed"
                if uri!=self_uri or kwargs["allow_redirects"]:
                    raise AssertionError("unexpected transfer")
                start,end=map(int,kwargs["headers"]["Range"].removeprefix("bytes=").split("-"))
                calls.append(start)
                return Reply(start,end)
        origin=SimpleNamespace(location=lambda:"https://test.invalid/reviewed",renew=lambda:None)
        request_module=SimpleNamespace(Session=LocalCDN,RequestException=OSError)
        with (tempfile.TemporaryDirectory() as tmp, patch.object(package,"PublicCheckpoint",return_value=origin),
              patch.object(package,"BYTES",len(payload)),patch.object(package,"SHA256",expected),
              patch.dict(sys.modules,{"requests":request_module})):
            cache=Path(tmp)
            ranges=cache/"ranges"/expected
            ranges.mkdir(parents=True)
            (ranges/"0000.part").write_bytes(payload[:117])
            result=package.fetch_ranges(cache,cache/"first",None)
            self.assertEqual(calls,[117])
            self.assertEqual((cache/"first").read_bytes(),payload)
            self.assertEqual(result,[ranges/"0000.part"])
            (ranges/"0000.part").write_bytes(b"!"*len(payload))
            with self.assertRaisesRegex(ValueError,"SHA-256"):
                package.fetch_ranges(cache,cache/"corrupt",None)
            self.assertFalse(ranges.exists())
            self.assertTrue(any(folder.name.startswith(expected+"-mismatch-") for folder in ranges.parent.iterdir()))
            package.fetch_ranges(cache,cache/"resumed",None)
            self.assertEqual(calls,[117,0])
            self.assertEqual((cache/"resumed").read_bytes(),payload)

    def test_install_requires_approval_of_the_exact_manifest_before_contacting_the_network(self):
        for ident,consent,digest in ((package.TOOL,False,package.descriptor()["manifestSha256"]),
                                    (package.TOOL,True,"y"*64),("unlisted",True,package.descriptor()["manifestSha256"])):
            with self.assertRaises(WorkspaceError),patch.object(package,"fetch_ranges",side_effect=AssertionError()):
                package.install_tool(ident,consent=consent,expected_digest=digest)


@unittest.skipUnless(encoder(),"Local FFmpeg required")
class OfflineMusicAssemblyTest(unittest.TestCase):
    def test_five_minute_local_template_executes_all_sections_and_stitches_exact_samples(self):
        with tempfile.TemporaryDirectory() as tmp:
            work=Path(tmp)
            film=FFmpegFilm(encoder())
            outputs=[]
            def local_generate(graph,prefix,path):
                self.assertEqual(graph["8"]["inputs"]["filename_prefix"],"audio/"+prefix)
                hz=390+len(outputs)*27
                seconds=int(graph["2"]["inputs"]["duration"])
                run([film.encoder,"-v","error","-nostdin","-f","lavfi","-i",
                     f"sine=frequency={hz}:sample_rate=48000:duration={seconds}","-ac","2","-c:a","flac",path],
                    work,30,"fixture FLAC")
                outputs.append(path)
                return "fixture-" + str(len(outputs))
            with (patch.object(package,"available",return_value=True),patch.object(package,"verify_install",return_value=True),
                  patch.object(ace,"checkpoint_name",return_value=package.COMFY_NAME),
                  patch.object(ace,"run_section",side_effect=local_generate)):
                out=work/"music.wav"
                plan=SimpleNamespace(shots=[SimpleNamespace(seconds=300)])
                receipt=ace.render_score(out,plan,{"tempo":132,"mood":"upbeat","seed":7},film)
            self.assertEqual(receipt["samples"],14400000)
            self.assertGreater(receipt["peakPcm16"],1000)
            self.assertEqual(len(outputs),len(receipt["sections"]))
            self.assertGreater(len(outputs),1)
            self.assertTrue(all(p["peakPcm16"]>1000 for p in receipt["sections"]))
            self.assertEqual(len(set(p["graphSha256"] for p in receipt["sections"])),len(outputs))
            with wave.open(str(out),"rb") as stream:
                self.assertEqual((stream.getnchannels(),stream.getframerate(),stream.getnframes()),(2,48000,300*48000))
                for section in receipt["sections"][1:]:
                    stream.setpos(section["startSample"]+section["overlapSamples"]//2)
                    pcm=array("h")
                    pcm.frombytes(stream.readframes(1600))
                    self.assertGreater(max(pcm),500)
                    self.assertGreater(len(Counter(pcm)),100)
            with self.assertRaises(WorkspaceError):
                ace.inspect_flac(film,outputs[0],1,work)
            silent=work/"silent.flac"
            mid=len(outputs)//2
            seconds=receipt["sections"][mid]["generatedSeconds"]
            run([film.encoder,"-v","error","-nostdin","-f","lavfi","-i","anullsrc=cl=stereo:r=48000",
                 "-t",str(seconds),"-c:a","flac",silent],work,30,"fixture")
            swapped=list(outputs)
            swapped[mid]=silent
            with self.assertRaisesRegex(WorkspaceError,"section " + str(mid+1)):
                ace.assemble(film,swapped,receipt["sections"],work/"rejected.wav",300)


if __name__ == "__main__":
    unittest.main()

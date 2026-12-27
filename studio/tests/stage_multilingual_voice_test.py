"""Offline tests for the multilingual voice, its reviewed assets and bounded model transport."""
from array import array
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import stage_advisor as advisor
import stage_advisor_install as installer
import stage_model_download as download
import stage_multilingual_voice as voice
from project_core import WorkspaceError


class VoiceTests(unittest.TestCase):
    def test_model_license_and_complete_official_styles(self):
        descriptor = installer.manifest(voice.TOOL)
        self.assertEqual(descriptor["bytes"], 401317037)
        self.assertEqual(len(descriptor["files"]), 20)
        self.assertIn("Open RAIL-M", descriptor["license"])
        self.assertIn("MIT", descriptor["license"])
        self.assertEqual(len(voice.supported_languages()), 31)
        self.assertTrue({"uk", "en", "de", "fr", "pl"} <= set(voice.LANGUAGES))
        self.assertFalse(set(voice.LANGUAGES) & {"ga", "mt"})
        names = {f["name"] for f in descriptor["files"]}
        self.assertTrue({"LICENSE", "MODEL-CARD.md", "runtime/LICENSE"} <= names)
        self.assertTrue({f"voice_styles/{v}.json" for v in voice.SPEAKERS} <= names)
        for f in descriptor["files"]:
            self.assertRegex(f["sha256"], r"^[0-9a-f]{64}$")
            self.assertNotIn("..", Path(f["name"]).parts)
            self.assertNotIn("/main/", f["url"])
            self.assertNotRegex(f["url"], r"[.](bin|pt|pkl|pth)$")
        with patch.object(installer, "fetch_file", side_effect=AssertionError):
            with self.assertRaises(WorkspaceError):
                installer.install_tool(voice.TOOL, consent=True, expected_digest=installer.manifest()["manifestSha256"])

    def test_inference_loads_only_the_verified_source_from_the_package(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            runtime = root / "runtime"
            runtime.mkdir()
            source = b"MESSAGE = 'fixture'"
            target = runtime / "supertonic_inference.py"
            target.write_bytes(source)
            (runtime / "supertonic_inference.pyc").write_bytes(b"unreviewed companion")
            package = {"files": [{"name": "runtime/supertonic_inference.py", "bytes": len(source),
                                  "sha256": hashlib.sha256(source).hexdigest()}]}
            self.assertEqual(voice.load_inference(root, package).MESSAGE, "fixture")
            self.assertFalse((runtime / "__pycache__").exists())
            self.assertNotIn(str(runtime), sys.path)
            target.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "integrity"):
                voice.load_inference(root, package)

    def test_voice_expression_affects_only_spoken_text_and_validates_language(self):
        original = "Look! <breath> Our balloon!"
        self.assertEqual(voice.spoken_text(original, "laugh"), "<laugh> Look! <breath> Our balloon!")
        self.assertEqual(voice.spoken_text("<en> Дивись! </en>", "natural").strip(), "Дивись!")
        self.assertEqual(voice.spoken_text("<laugh> ???", "natural"), "")
        with tempfile.TemporaryDirectory() as temp, patch.object(voice, "status", side_effect=AssertionError):
            for bad in ((["Skocz!"], "F9", 100, "pl", "laugh"), (["Guten Tag!"], "F2", 100, "mt", "natural"),
                        (["Bonjour!"], "M1", 100, "fr", "unreviewed"), (["a"*421], "F1", 100, "en", "natural")):
                with self.subTest(bad=bad[1:]), self.assertRaises(ValueError):
                    voice.render_lines(temp, *bad)
            self.assertEqual(list(Path(temp).iterdir()), [])

    def test_missing_model_and_planner_never_launch_inference_or_install(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(voice, "multilingual_destination", return_value=Path(temp)), patch.object(
                voice, "find_cpu_runtime", return_value=Path(temp)), patch.object(voice.subprocess, "run", side_effect=AssertionError):
            state = voice.status()
            self.assertTrue(state["runtimeInstalled"])
            self.assertFalse(state["modelInstalled"])
            self.assertEqual(state["speakers"], [])
            with self.assertRaisesRegex(ValueError, "Install"):
                voice.render_lines(temp, ["Guten Morgen!"], "F2", 100, "de")
            self.assertEqual(list(Path(temp).iterdir()), [])
        template = {"id": "supertonic", "name": "Supertonic", "description": "31 local voices/languages", "mode": "local",
                    "toolId": voice.TOOL, "options": {"speaker": list(voice.SPEAKERS), "expression": list(voice.EXPRESSIONS),
                                                    "pace": [90, 100, 110]}}
        selected = advisor.propose("voice", "Supertonic M3, сміх, швидше.", [template], provider="local")
        self.assertEqual(selected["options"], {"speaker": "M3", "expression": "laugh", "pace": 110})
        self.assertEqual(selected["toolId"], voice.TOOL)

    def test_selected_film_language_and_preset_reach_child_only_as_bounded_data(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(voice, "status", return_value={"installed": True}), patch.object(
                voice.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as invoke:
            with patch.dict(os.environ, {"OPENAI_API_KEY": "fixture", "STUDIO_STAGE_WORKER_KEY": "fixture",
                                         "STUDIO_SUPERTONIC_RUNTIME": "configured-local-library"}):
                result = voice.render_lines(temp, ["Cześć, baloniku!"], "M4", 110, "pl", "sigh")
            args = invoke.call_args
            self.assertNotIn("Cześć", " ".join(args.args[0]))
            self.assertIn("-I", args.args[0])
            self.assertNotIn("OPENAI_API_KEY", args.kwargs["env"])
            self.assertNotIn("STUDIO_STAGE_WORKER_KEY", args.kwargs["env"])
            self.assertEqual(args.kwargs["env"]["STUDIO_SUPERTONIC_RUNTIME"], "configured-local-library")
            self.assertEqual(args.kwargs["env"]["HF_HUB_OFFLINE"], "1")
            self.assertNotIn("shell", args.kwargs)
            self.assertEqual(json.loads(args.kwargs["input"]), [["Cześć, baloniku!"], "M4", 110, "pl", "sigh"])
            self.assertEqual((result["language"], result["speaker"], result["sampleRate"]), ("pl", "M4", 44100))


@unittest.skipUnless(os.getenv("STUDIO_TEST_LOCAL_SUPERTONIC") == "1", "Opt-in installed voice integration test")
class InstalledVoiceTests(unittest.TestCase):
    def test_real_multilingual_pcm_and_empty_cues(self):
        self.assertTrue(voice.status()["installed"], "Install the reviewed Supertonic bundle and CPU runtime first.")
        lines = {"en": "The red balloon is flying!", "de": "Der rote Ballon fliegt!",
                 "fr": "Le ballon rouge s’envole !", "pl": "Czerwony balon leci!", "uk": "Червона кулька летить!"}
        with tempfile.TemporaryDirectory() as scratch:
            for lang, dialogue in lines.items():
                with self.subTest(lang=lang):
                    out = Path(scratch) / lang
                    receipt = voice.render_lines(out, ["", dialogue], "F3", 100, lang, "breath")
                    self.assertEqual(receipt["language"], lang)
                    self.assertFalse((out / "line-0.wav").exists())
                    with wave.open(str(out / "line-1.wav"), "rb") as stream:
                        self.assertEqual((stream.getframerate(), stream.getsampwidth(), stream.getnchannels()),
                                         (44100, 2, 1))
                        samples = array("h", stream.readframes(stream.getnframes()))
                        self.assertTrue(44100 // 4 < len(samples) < 44100 * 15)
                        self.assertGreater(sum(abs(sample) > 100 for sample in samples), 44100 // 5)


class RangeTests(unittest.TestCase):
    DATA = bytes(range(251)) * 3

    def client(self, bad_range=False):
        class Client:
            def open(_, req, timeout):
                match = re.fullmatch(r"bytes=(\d+)-(\d+)", req.get_header("Range"))
                start, end = map(int, match.groups())
                stream = io.BytesIO(self.DATA[start:end+1])
                stream.status = 206
                stream.headers = {"Content-Range": f"bytes {start}-{end}/{len(self.DATA) + int(bad_range)}"}
                return stream
        return Client

    def test_parallel_reads_match_verified_original(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(download, "CHUNK", 100):
            result = Path(temp) / "model.onnx"
            download.ranges(result, "https://huggingface.co/fixture", len(self.DATA),
                            hashlib.sha256(self.DATA).hexdigest(), self.client())
            self.assertEqual(result.read_bytes(), self.DATA)

    def test_wrong_total_or_sha_cannot_be_published(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(download, "CHUNK", 100):
            for k, wrong_range in enumerate((True, False)):
                digest = hashlib.sha256(self.DATA if wrong_range else b"untrusted").hexdigest()
                with self.subTest(wrong_range=wrong_range), self.assertRaises(WorkspaceError):
                    download.ranges(Path(temp)/str(k), "https://huggingface.co/fixture", len(self.DATA),
                                    digest, self.client(wrong_range))


if __name__ == "__main__":
    unittest.main()

"""Portable release checks for film locale routing and reviewed voice installation."""
import hashlib
import json
from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import film_languages
import film_voice_install as installer
import film_voice_packs as packs
from film_voice_worker import unpack
from project_core import WorkspaceError


class LanguageCatalogTest(unittest.TestCase):
    def test_all_eu_plus_ukrainian_and_exact_model_capabilities(self):
        codes = set("uk en de fr pl bg hr cs da nl et fi el hu ga it lv lt mt pt ro sk sl es sv".split())
        self.assertEqual(codes, set(film_languages.LANGUAGES))
        for code in codes:
            l = film_languages.language(code)
            self.assertEqual(film_languages.language(l["bcp47"]), l)
            self.assertEqual(3, len(l["iso639_2"]))
            self.assertTrue(all(name.startswith(l["bcp47"] + "-") for name in l["azureVoices"]))
        self.assertEqual({code for code in codes if not film_languages.language(code)["elevenV2"]},
                         {"et", "ga", "hu", "lt", "lv", "mt", "sl"})
        for unsupported in (None, {}, "uk-ZZ", "fr-GB", "en-US-any", "../de", "ar"):
            with self.assertRaises(WorkspaceError):
                film_languages.language(unsupported)

    def test_named_voices_are_scoped_and_fallback_is_visible(self):
        with patch.object(packs, "runtime", return_value={}), patch.object(packs, "espeak_runtime", return_value={}):
            for locale in film_languages.LANGUAGES:
                options = packs.voice_options(locale)
                self.assertTrue(options)
                self.assertTrue(all(v["language"] == locale and not v["installed"] for v in options))
                self.assertEqual(options[0], packs.selected_voice(locale))
            self.assertEqual("de-kerstin", packs.selected_voice("de", "de-kerstin")["id"])
            self.assertEqual("formant", packs.selected_voice("mt")["quality"])
            with self.assertRaises(WorkspaceError):
                packs.selected_voice("fr", "de-kerstin")
            with self.assertRaises(WorkspaceError):
                packs.selected_voice("ga", "en-cori")

    def test_pinned_models_match_rights_and_exact_file_metadata(self):
        for row in installer.VOICES.values():
            record = installer.descriptor("film-voice-" + row["id"])
            self.assertEqual(3, len(record["files"]))
            self.assertTrue(record["files"][-1]["name"] == "MODEL_CARD")
            self.assertTrue(record["attribution"]["source"].startswith("https://"))
            self.assertEqual(record["bytes"], sum(f["bytes"] for f in record["files"]))
            for f in record["files"]:
                self.assertIn("/" + installer.REVISION + "/", f["url"])
                self.assertRegex(f["sha256"], "^[a-f0-9]{64}$")
        self.assertIn("CC-BY-4.0", installer.descriptor("film-voice-fr-siwis")["attribution"]["base"])
        self.assertEqual("CC0", installer.descriptor("film-voice-pl-darkman")["datasetLicense"])


class VoiceInstallationTest(unittest.TestCase):
    def test_displayed_manifest_consent_is_atomic_and_tamper_evident(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"STUDIO_FILM_VOICES":temp}):
            tool = "film-voice-fr-siwis"
            data = b"local-model"
            dest = installer.destination(tool)
            spec = {**installer.descriptor(tool), "files":[{"name":"model.onnx", "bytes":len(data),
                                                           "sha256":hashlib.sha256(data).hexdigest()}],
                    "bytes":len(data), "compatible":True}
            approval = {"consent":True, "expected_digest":spec["manifestSha256"]}
            with patch.object(installer, "descriptor", return_value=spec):
                with patch.object(installer, "fetch_file") as fetch:
                    for proposal in ({}, {"consent":True, "expected_digest":"old"}, {"consent":1, "expected_digest":spec["manifestSha256"]}):
                        with self.assertRaises(WorkspaceError):
                            installer.install_pack(tool, **proposal)
                    fetch.assert_not_called()
                with patch.object(installer, "fetch_file", side_effect=lambda root, f: (root/f["name"]).write_bytes(b"bad")):
                    with self.assertRaises(WorkspaceError):
                        installer.install_pack(tool, **approval)
                    self.assertFalse(dest.exists())
                with patch.object(installer, "fetch_file", side_effect=lambda root, f: (root/f["name"]).write_bytes(data)) as fetch:
                    self.assertEqual(len(data), installer.install_pack(tool, **approval)["downloadedBytes"])
                    self.assertEqual(0, installer.install_pack(tool, **approval)["downloadedBytes"])
                    self.assertEqual(fetch.call_count, 1)
                    (dest/"model.onnx").write_bytes(b"unexpected")
                    with self.assertRaises(WorkspaceError):
                        installer.install_pack(tool, **approval)
                    self.assertEqual(b"unexpected", (dest/"model.onnx").read_bytes())

    def test_wheel_paths_are_bounded(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            for name in ("../escape.py", "/escape.py", "C:/escape.py"):
                with zipfile.ZipFile(root/"wheel", "w") as z:
                    z.writestr(name, b"rejected")
                with self.assertRaises(ValueError):
                    unpack([root/"wheel"],root/"data")

    def test_render_checks_all_cues_before_publishing(self):
        voice={"engine":"espeak-ng","language":"ga","locale":"ga-IE","id":"ga-espeak","quality":"formant",
               "installed":True, "notice":"test", "datasetLicense":"Rule-based synthesis"}
        def simulated(args, **kwargs):
            payload=json.loads(kwargs["input"])
            self.assertFalse(Path(payload["scratch"]).is_relative_to(target))
            for i,line in enumerate(payload["lines"]):
                if line:
                    with wave.open(str(Path(payload["directory"])/f"line-{i}.wav"),"wb") as f:
                        f.setparams((1,2,22050,0,"NONE","not compressed"))
                        f.writeframes(b"\x10\x00" * 300)
            return type("Result", (), {"returncode":0, "stdout":b'{"sampleRate":22050,"engineVersion":"1.52"}'})()
        with tempfile.TemporaryDirectory() as temp, patch.object(packs, "selected_voice", return_value=voice), \
             patch.object(packs, "espeak_runtime", return_value={"command":"safe"}), \
             patch.object(packs.subprocess, "run", side_effect=simulated) as child:
            target=Path(temp)
            result=packs.render_lines(target, ["Dia", " ", "duit"], "ga-espeak", 100, "ga")
            self.assertTrue(result["fallback"])
            self.assertFalse((target/"line-1.wav").exists())
            self.assertTrue((target/"line-2.wav").is_file())
            with self.assertRaises(WorkspaceError):
                packs.render_lines(target, ["another take"], "ga-espeak", 100, "ga")
            child.assert_called_once()


if __name__ == "__main__":
    unittest.main()

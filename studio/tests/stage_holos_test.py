"""Rights-controlled voice catalog, native Ukrainian accents and safe missing-model handling."""
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import stage_advisor as advisor
import stage_advisor_install as installer
import stage_holos as holos


class HolosTests(unittest.TestCase):
    def test_voice_manifest_and_reviewed_sources(self):
        entry = installer.manifest(holos.TOOL)
        self.assertEqual(entry["bytes"], 330433838)
        self.assertEqual(len(entry["files"]), 14)
        self.assertTrue(all(not Path(f["name"]).is_absolute() and ".." not in Path(f["name"]).parts
                            and re.fullmatch("[a-f0-9]{64}", f["sha256"]) for f in entry["files"]))
        speakers = next(f for f in entry["files"] if f["name"] == "model/voices.npz")
        self.assertIn("datasets/Morkon/holos-voices-uk-cc0/resolve/0cb7c4e", speakers["url"])
        self.assertFalse(any(f["name"].endswith((".pt", ".pth", ".pkl")) for f in entry["files"]))
        with patch.object(installer, "fetch_file", side_effect=AssertionError):
            with self.assertRaises(ValueError):
                installer.install_tool(holos.TOOL, consent=True, expected_digest=installer.manifest()["manifestSha256"])

    def test_dictionary_marks_ambiguous_or_explicit_stress_and_long_dialogue(self):
        trie = {"малювати": [bytes([6])], "замок": [bytes([2,254,5,255,4,254,6])]}
        def stress(s):
            return holos.WORDS.sub(lambda m: holos.dictionary_accent(m, trie), s)
        self.assertEqual(stress("малювати"), "малюва́ти")
        self.assertEqual(stress("Малювати"), "Малюва́ти")
        self.assertEqual(stress("замок"), "замок")
        self.assertEqual(stress("за́мок"), "за́мок")
        text = "разом " * 100
        pieces = holos.frontend_parts(text, {}, lambda s:s.strip())
        self.assertGreater(len(pieces), 1)
        self.assertTrue(all(len(p) <= 470 for p in pieces))
        self.assertEqual(" ".join(pieces).split(), text.split())

    def test_preflight_and_advisor_never_trigger_downloads(self):
        template = {"id":"holos", "name":"Holos", "description":"Local voice", "mode":"local",
                    "toolId":holos.TOOL, "options":{"speaker":list(holos.SPEAKERS), "pace":[90, 100, 110]}}
        pick = advisor.propose("voice", "Holos, 110", [template], provider="local")
        self.assertEqual(pick["templateId"], "holos")
        self.assertEqual(pick["options"]["pace"], 110)
        self.assertEqual(pick["toolId"], holos.TOOL)
        with tempfile.TemporaryDirectory() as tmp, patch.object(holos, "holos_destination", return_value=Path(tmp)), patch.object(
                holos, "runtime_library", return_value=Path(tmp)), patch.object(holos.subprocess, "run", side_effect=AssertionError):
            present = holos.holos_status()
            self.assertFalse(present["installed"])
            self.assertEqual(present["speakers"], [])
            with self.assertRaisesRegex(ValueError, "Install"):
                holos.render_lines(Path(tmp), ["Привіт!"], holos.SPEAKERS[0], 100)
            self.assertEqual(list(Path(tmp).iterdir()), [])


if __name__ == "__main__":
    unittest.main()

"""No-inference graph, request scoping and adapter integrity checks."""
import hashlib
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bridges
from director_engine import directed_graph
from film_action_engine import select_engine
from film_action_workflows import Adapter, Recipe, h3_graph
from film_clip_engine import condition
from project_core import WorkspaceError


def fixture(project):
    return SimpleNamespace(scope=project, repo=object(), engine=object(),
                           stages=SimpleNamespace(settings={"video": {"template": "ltx-default"}}))


class ActionTests(unittest.TestCase):
    def test_isolated_take_and_saved_default(self):
        target, other = fixture("a"), fixture("b")
        original, unrelated = target.engine, other.engine
        select_engine(target, {"shot": "x"}, "render")
        self.assertIs(target.engine, original)
        for key in ("h3", "ltx"):
            select_engine(target, {"shot": "x", "takeWorkflow": {"model": key, "preset": "combined"}}, "render")
            self.assertEqual(target.engine.shot_id, "x")
            self.assertEqual(target.engine.project, "a")
            self.assertEqual(target.engine.recipe.model, key)
            if key == "ltx":
                self.assertEqual(target.engine.ltx.profile.quantization, "int8")
                self.assertEqual(target.engine.ltx.profile.encoder, "gemma-int8")
            with self.assertRaises(WorkspaceError):
                target.engine.render(None, None, SimpleNamespace(id="y"), "", None, None)
            self.assertIs(other.engine, unrelated)
            self.assertEqual(target.stages.settings, other.stages.settings)

    def test_invalid_inputs_and_remote_mode(self):
        for value in (None, {}, [], {"model": [], "preset": "motion"},
                      {"model": "ltx", "preset": "custom.safetensors"},
                      {"model": "ltx", "preset": "base", "url": "http://example.invalid"}):
            with self.assertRaises(WorkspaceError):
                Recipe.parse(value)
        d = fixture("a")
        req = {"takeWorkflow": {"model": "h3", "preset": "cyber"}}
        for payload, mode in ((req, "render"), (dict(req, shot="x"), "export"),
                              (dict(req, shot="x", nightMode=True), "render")):
            with self.assertRaises(WorkspaceError):
                select_engine(d, payload, mode)
        d.stages.settings["video"]["template"] = "ltx-api"
        with self.assertRaises(WorkspaceError):
            select_engine(d, dict(req, shot="x"), "render")

    def test_digest_gate(self):
        with tempfile.TemporaryDirectory() as folder, patch("film_action_workflows.root", return_value=Path(folder)):
            a = Adapter("fixture", "Test", hashlib.sha256(b"test").hexdigest(), "")
            p = Path(folder) / "loras" / a.filename
            p.parent.mkdir(parents=True)
            with self.assertRaises(WorkspaceError):
                a.verify()
            p.write_bytes(b"test")
            a.verify()
            p.write_bytes(b"fail")
            with self.assertRaises(WorkspaceError):
                a.verify()

    def test_ltx_both_passes_and_audio(self):
        for preset, count in (("base", 0), ("cyber", 1), ("motion", 1), ("combined", 2)):
            recipe = Recipe("ltx", preset)
            g = directed_graph("Run.", 12, "one", 48, "start", "end",
                               weights={k:k for k in bridges.LTX_MANIFEST["roles"]})
            condition(g, {"masterUpload": "track.wav", "conditioningUpload": "track.wav"})
            recipe.attach(g)
            self.assertEqual(len([v for v in g.values() if v["class_type"] == "LoraLoaderModelOnly"]), count)
            for k in ("344", "368"):
                key = g[k]["inputs"]["guider"][0]
                self.assertEqual(g[key]["inputs"]["model"], [str(809+count) if count else "384", 0])
            self.assertEqual(g["370"]["inputs"]["audio"], ["601", 0])
            self.assertEqual(g["377"]["inputs"]["audio_latent"], g["340"]["inputs"]["audio_latent"])
            self.assertTrue(all(a.key.startswith("ltx-") for a, _ in recipe.adapters))

    def test_h3_modes_and_guard(self):
        for preset, count in (("base", 0), ("cyber", 1), ("motion", 1), ("combined", 2)):
            recipe = Recipe("h3", preset)
            for frames in (24, 144, 192):
                for audio in (None, dict(masterUpload="source.wav", conditioningUpload="song.wav", lastVisibleFrame=20)):
                    g = h3_graph(recipe, "Move.", 42, "film", frames, (576, 320), "one", "two", audio)
                    self.assertEqual(g["15"]["inputs"]["length"], frames + 1)
                    self.assertGreaterEqual(g["7"]["inputs"]["length"], frames + 1)
                    self.assertEqual(g["7"]["inputs"]["length"] % 17, 5)
                    self.assertEqual(g["21"]["inputs"]["frame_idx"], 20 if audio else frames)
                    self.assertEqual(g["9"]["inputs"]["model"], [str(809+count) if count else "1", 0])
                    self.assertTrue(all(a.key.startswith("h3-") for a, _ in recipe.adapters))
                    self.assertEqual("23" in g, bool(audio))
                    self.assertEqual("24" in g, not audio)


if __name__ == "__main__":
    unittest.main()

"""Film and shot isolation, strict native bindings, checked model aliases and take currency."""

from contextlib import ExitStack
from copy import deepcopy
import hashlib
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from director import Director, DirectorLane
from director_core import CharacterAdapter, Plan
from director_engine import LtxDirector, directed_graph
from director_storage import DirectorFiles
from film_shot_lora import alias, apply, options, reap_abandoned, save, with_trigger
from project_core import WorkspaceError
from stage_graph import shot_inputs
from stage_graph_rules import derive, EMPTY
from store import Store, Conflict


class ShotAdapterTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.a = self.film("A")
        self.b = self.film("B")
        self.weights = {
            k: k + ".safetensors" for k in ("transformer", "encoder", "upscaler", "video_vae", "audio_vae")
        }
        path = self.root / "adapter.safetensors"
        path.write_bytes(b"reviewed test model")
        self.raw = {
            "id": uuid4().hex,
            "characterId": uuid4().hex,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "strength": 0.7,
        }
        self.item = {
            **self.raw,
            "path": path,
            "trigger": "char_toy",
            "model": "ltx25",
            "revision": uuid4().hex,
            "baseSha256": "a" * 64,
            "name": "Duck",
        }
        self.shots = [
            {"id": uuid4().hex, "seconds": 1, "prompt": "A toy duck."},
            {"id": uuid4().hex, "seconds": 1, "prompt": "A paper boat."},
        ]
        for d in self.a, self.b:
            d.save({"expectedRevision": None, "plan": {"title": "Shot-specific adapter", "shots": self.shots}})

        def lookup(repo, id, model, character_id):
            if (
                repo is not self.a.repo
                or model != "ltx25"
                or character_id != self.item["characterId"]
                or id != self.item["id"]
            ):
                raise WorkspaceError("Wrong Film, family or character", "scope", 409)
            return self.item

        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(
            patch.dict(sys.modules, {"film_training": SimpleNamespace(resolve_adapter=lookup)})
        )
        self.stack.enter_context(patch("film_shot_lora.models_root", return_value=self.root / "models"))
        self.stack.enter_context(patch("film_shot_lora.host_dir", return_value=self.root / "native"))
        self.stack.enter_context(patch("bridges.ltx_files", return_value=self.weights))

    def film(self, key):
        repo = DirectorFiles(Store(self.root / key, self.root, seed_examples=False))
        return Director(key, repo, LtxDirector(repo=repo), None, None, DirectorLane())

    def request(self, d, binding, shot=None):
        return {
            "expectedPlanRevision": d.read()["revision"],
            "shot": shot or self.shots[0]["id"],
            "binding": binding,
        }

    def test_only_target_shot_becomes_stale_and_store_isolation(self):
        old = [s.key("") for s in Plan.parse(self.a.read()["plan"]).shots]
        body = self.request(self.a, self.raw)
        first = save(self.a, body)
        self.assertEqual(first["shots"][0]["binding"], self.raw)
        self.assertIsNone(first["shots"][1]["binding"])
        after = Plan.parse(self.a.read()["plan"])
        self.assertNotEqual(old[0], after.shots[0].key(""))
        self.assertEqual(old[1], after.shots[1].key(""))
        self.assertIsNone(options(self.b)["shots"][0]["binding"])
        with self.assertRaises(Conflict):
            save(self.a, body)
        for bad in (
            {**self.raw, "characterId": uuid4().hex},
            {**self.raw, "sha256": "f" * 64},
            {**self.raw, "strength": False},
        ):
            with self.assertRaises(WorkspaceError):
                save(self.a, self.request(self.a, bad))
        with self.assertRaises(WorkspaceError):
            save(self.b, self.request(self.b, self.raw))
        with self.assertRaises(WorkspaceError):
            self.b.save({"expectedRevision": self.b.read()["revision"], "plan": after.dto()})
        self.assertIsNone(save(self.a, self.request(self.a, None))["shots"][0]["binding"])

    def test_gpu_graph_has_verified_loader_and_routes_both_guiders(self):
        shot = Plan.parse(self.a.read()["plan"]).shots[0]
        for guides in ((None, None), ("a.png", None), ("a.png", "b.png")):
            base = directed_graph("A duck", 5, "StudioDirector/test", 24, *guides)
            values = {**self.raw, "comfyName": "test/" + self.raw["sha256"] + ".safetensors", "trigger": "char_toy"}
            graph = apply(base, values)
            self.assertEqual(graph["480"]["inputs"]["strength_model"], 0.7)
            self.assertTrue(
                all(
                    v["inputs"]["model"] == ["480", 0]
                    for v in graph.values()
                    if v["class_type"] == "LTXVDualCFGGuider"
                )
            )
            self.assertEqual(graph["480"]["inputs"]["model"], ["384", 0])
            bad = deepcopy(graph)
            bad["480"]["inputs"]["lora_name"] = "someone-else.safetensors"
            with self.assertRaises(WorkspaceError):
                derive(graph, bad)
            edited = deepcopy(graph)
            edited["480"]["inputs"]["strength_model"] = 1.3
            self.assertEqual(derive(graph, edited), EMPTY)
            from dataclasses import replace

            plan = Plan.parse(self.a.read()["plan"])
            result = shot_inputs(plan, replace(shot, adapter=CharacterAdapter.parse(self.raw)), graph, edited)
            self.assertEqual(result["characterAdapter"]["strength"], 1.3)
        self.assertEqual(with_trigger(with_trigger("A duck", values), values).count("char_toy"), 1)

    def test_trigger_is_bound_for_native_inference_and_removed_from_authored_shot_edits(self):
        from dataclasses import replace

        shot = replace(Plan.parse(self.a.read()["plan"]).shots[0], adapter=CharacterAdapter.parse(self.raw))
        plan = Plan.parse(self.a.read()["plan"])
        with alias(self.a.repo, shot.adapter) as approved:
            _, graph, positive, _, _ = self.a.engine.prepare_graph(
                uuid4().hex, shot, "", None, None, adapter=approved
            )
        self.assertEqual(positive, graph["364"]["inputs"]["text"])
        self.assertEqual(positive.count("char_toy"), 1)
        self.assertNotIn("char_toy", shot.prompt)
        edited = deepcopy(graph)
        edited["364"]["inputs"]["text"] = positive.replace("A toy duck.", "The duck turns.")
        manual = shot_inputs(plan, shot, graph, edited)
        self.assertEqual(manual["prompt"], "The duck turns.")
        self.assertNotIn("char_toy", manual["promptOverride"][1])

    def test_verified_alias_shared_temporarily_and_removed_after_last_claim(self):
        binding = CharacterAdapter.parse(self.raw)
        with alias(self.a.repo, binding) as a:
            path = self.root / "models/loras" / a["comfyName"]
            self.assertEqual(path.read_bytes(), self.item["path"].read_bytes())
            with alias(self.a.repo, binding) as b:
                self.assertEqual(a["comfyName"], b["comfyName"])
            self.assertTrue(path.is_file())
        self.assertFalse(path.exists())
        self.assertTrue(self.item["path"].is_file())
        # Simulate an unclean application exit. Only a matching, unclaimed scoped copy may be removed.
        path.write_bytes(self.item["path"].read_bytes())
        with patch("film_shot_lora._next_cleanup", 0):
            reap_abandoned()
        self.assertFalse(path.exists())
        path.write_bytes(b"another local file")
        with patch("film_shot_lora._next_cleanup", 0):
            reap_abandoned()
        self.assertEqual(path.read_bytes(), b"another local file")
        path.unlink()
        with self.assertRaises(WorkspaceError):
            with alias(self.b.repo, binding):
                self.fail("foreign adapter must fail")
        self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()

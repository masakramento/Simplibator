"""Catalog checks use local fixtures without queueing or downloading anything."""
from http.client import IncompleteRead
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridges
import engine_catalog as catalog


def options(field, files):
    return {"input": {"required": {field: [files]}}}


class EngineCatalogTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.models = self.root / "ComfyUI" / "models"
        self.write(self.models / "checkpoints" / bridges.CHECKPOINT, b"checkpoint")
        self.write(self.models.parent / "main.py", b"fixture")
        self.write(self.root / "Ollama" / "ollama.exe", b"fixture")
        self.write(self.root / "Blender" / "fixture" / "blender.exe", b"fixture")
        self.write(self.root / "FFmpeg" / "fixture" / "ffmpeg.exe", b"fixture")
        self.write(self.root / "Bridge.blend", b"fixture")
        self.manifest = {"repo": "fixture/ltx", "revision": "test", "files": {}, "roles": {}}
        for role in catalog.LTX_LOADERS:
            relative = f"{role}/fixture-{role}.safetensors"
            self.manifest["files"][relative] = (4, hashlib.sha256(b"test").hexdigest())
            self.manifest["roles"][role] = [relative]
        self.nodes = {"CheckpointLoaderSimple": options("ckpt_name", [bridges.CHECKPOINT])}
        for reference in (None, "<reference>"):
            graph = bridges.image_graph(*catalog.WORKFLOW_INPUTS, reference=reference)
            for node in graph.values():
                self.nodes.setdefault(node["class_type"], {})
        self.responses = {
            (8188, "/system_stats"): {"system": {
                "comfyui_version": "0.45.0", "pytorch_version": "2.14.1",
                "ram_total": 40 * 1024 ** 3, "argv": ["private-config"],
            }, "devices": [{"name": "Fixture GPU", "vram_total": 16 * 1024 ** 3}]},
            (8188, "/object_info"): self.nodes,
            (11434, "/api/version"): {"version": "0.40.16"},
            (11434, "/api/tags"): {"models": [{"name": bridges.LLM, "digest": "a" * 64, "size": 20,
                "details": {"quantization_level": "Q4_K_M"}}]},
        }
        self.bridge_patch = patch.multiple(bridges, ROOT=self.root, MODEL_DIR=self.models,
                                           LTX_MANIFEST=self.manifest)
        self.bridge_patch.start()
        self.addCleanup(self.bridge_patch.stop)
        self.examples_patch = patch.dict(os.environ, {"STUDIO_EXAMPLES": str(self.root)})
        self.examples_patch.start()
        self.addCleanup(self.examples_patch.stop)

    @staticmethod
    def write(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def snapshot(self):
        banners = {
            "blender.exe": "Blender 5.2.4 LTS\n",
            "ffmpeg.exe": "ffmpeg version 9.0.2\nconfiguration: --enable-libx264\n",
        }
        with patch.object(catalog, "_local_json", side_effect=lambda port, route, **_: self.responses.get((port, route))):
            with patch.object(catalog, "_version_banner", side_effect=lambda path, _: banners[path.name]):
                return catalog.collect_engines()

    @staticmethod
    def indexed(snapshot, key):
        return {entry["id"]: entry for entry in snapshot[key]}

    def test_exact_image_recipe_and_present_vs_tested(self):
        snapshot = self.snapshot()
        engines = self.indexed(snapshot, "engines")
        self.assertEqual({key: value["status"] for key, value in engines.items()},
                         dict.fromkeys(("comfyui", "ollama", "blender", "ffmpeg"), "responding"))
        self.assertEqual(engines["ffmpeg"]["version"], "9.0.2")
        self.assertTrue(engines["ffmpeg"]["x264Build"])
        self.assertNotIn("private-config", str(snapshot))
        actions = self.indexed(snapshot, "actions")
        self.assertEqual(actions["image"]["state"], "available")
        self.assertEqual(actions["image"]["workflow"]["sha256"], catalog.IMAGE_PROOF["workflowSha256"])
        self.assertEqual(actions["image"]["verification"]["status"], "verified-recipe")
        self.assertNotEqual(actions["refine"]["workflow"]["sha256"], actions["image"]["workflow"]["sha256"])
        self.assertEqual(actions["refine"]["input"], "reference-png")
        self.assertEqual(actions["refine"]["verification"]["status"], "not-run")
        self.assertEqual(self.indexed(snapshot, "models")["qwen25"]["digest"], "a" * 64)

    def test_offline_tool_and_model_listing_are_separate_from_disk(self):
        self.responses.pop((11434, "/api/version"))
        self.nodes.pop("VAEDecode")
        self.nodes["CheckpointLoaderSimple"] = options("ckpt_name", [])
        snapshot = self.snapshot()
        actions = self.indexed(snapshot, "actions")
        self.assertEqual(actions["image"]["state"], "blocked")
        self.assertEqual([issue["code"] for issue in actions["image"]["issues"]],
                         ["nodes-missing", "models-not-listed"])
        self.assertEqual(actions["image"]["verification"]["status"], "verified-recipe")
        self.assertEqual(self.indexed(snapshot, "engines")["ollama"]["status"], "installed")
        self.assertEqual(actions["chat"]["state"], "blocked")
        self.assertEqual(self.indexed(snapshot, "models")["sd15"]["state"], "present")
        self.responses.pop((8188, "/object_info"))
        self.assertEqual(self.indexed(self.snapshot(), "actions")["image"]["state"], "unchecked")

    def test_ltx_separates_staging_size_workflow_and_inference(self):
        transformer = self.manifest["roles"]["transformer"][0]
        expected = self.manifest["files"][transformer][1]
        cache = (self.models.parent / ".studio-ltx25-download" / ".cache"
                 / "huggingface" / "download" / transformer)
        self.write(cache.with_name(f"{cache.name}.{expected}.incomplete"), b"te")
        snapshot = self.snapshot()
        video = self.indexed(snapshot, "actions")["video"]
        roles = self.indexed(snapshot, "models")["ltx25"]["roles"]
        first = roles[0]["candidates"][0]
        self.assertEqual((first["state"], first["stagedBytes"]), ("missing", 2))
        self.assertIsNone(roles[0]["selectedFile"])
        self.assertEqual(video["state"], "blocked")
        self.assertIsNone(video["workflow"]["sha256"])
        self.assertEqual(video["verification"]["status"], "not-run")

        for relative in self.manifest["files"]:
            self.write(self.models / relative, b"test")
        graph = bridges.video_graph(*catalog.WORKFLOW_INPUTS)
        for node in graph.values():
            self.nodes.setdefault(node["class_type"], {})
        for role, (loader, field) in catalog.LTX_LOADERS.items():
            filename = Path(self.manifest["roles"][role][0]).name
            required = self.nodes[loader].setdefault("input", {}).setdefault("required", {})
            if role == "upscaler":
                required[field] = ["COMBO", {"multiselect": False, "options": [filename]}]
            else:
                required.setdefault(field, [[]])[0].append(filename)
        video = self.indexed(self.snapshot(), "actions")["video"]
        self.assertEqual(video["state"], "available")
        self.assertEqual(video["workflow"]["sha256"], catalog.canonical_digest(graph))
        self.assertEqual(video["verification"]["status"], "not-run")
        loader, field = catalog.LTX_LOADERS["upscaler"]
        self.nodes[loader]["input"]["required"][field][1]["options"] = []
        video = self.indexed(self.snapshot(), "actions")["video"]
        self.assertEqual(video["state"], "blocked")
        self.assertEqual([issue["code"] for issue in video["issues"]], ["models-not-listed"])

    def test_first_frame_integrity_is_checked_before_upload(self):
        png = self.write(self.root / "frame.png", b"\x89PNG\r\n\x1a\nchanged")
        with patch.object(bridges.HTTP, "open") as transport:
            with self.assertRaisesRegex(ValueError, "first frame file has changed"):
                bridges.upload_reference(png, hashlib.sha256(b"original").hexdigest())
            transport.assert_not_called()

    def test_http_probe_is_read_only_bounded_and_fails_closed(self):
        with patch.object(catalog, "HTTPConnection") as connector:
            connection = connector.return_value
            response = Mock(status=200)
            response.headers.get_content_type.return_value = "application/json"
            response.read.return_value = b"{}"
            connection.getresponse.return_value = response
            self.assertEqual(catalog._local_json(8188, "/system_stats", limit=3), {})
            connector.assert_called_once_with("127.0.0.1", 8188, timeout=1.5)
            connection.request.assert_called_once_with("GET", "/system_stats",
                                                       headers={"Accept": "application/json"})
            response.read.assert_called_once_with(4)
            response.read.return_value = b"{}  "
            self.assertIsNone(catalog._local_json(8188, "/system_stats", limit=3))
            response.read.side_effect = IncompleteRead(b"")
            self.assertIsNone(catalog._local_json(8188, "/system_stats"))
            response.status = 302
            response.read.reset_mock()
            self.assertIsNone(catalog._local_json(8188, "/system_stats"))
            response.read.assert_not_called()
            self.assertEqual(connection.close.call_count, 4)

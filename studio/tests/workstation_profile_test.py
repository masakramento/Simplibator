"""Synthetic, offline checks for automatic workstation defaults and opt-out."""

from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridges
from director_core import Shot
from director_engine import LtxDirector
from film_profiles import Profile
import h3_pack
from project_core import WorkspaceError
import stage_music_ace_install as ace
import workstation_profile as ws


class WorkstationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.models = self.root / "ComfyUI/models"
        self.enterContext(patch.dict(os.environ, {
            "LOCALAPPDATA": str(self.root / "local"),
            "STUDIO_PROFILE_MODELS": str(self.models),
            "STUDIO_ACE_MODELS": str(self.models),
            "OLLAMA_MODELS": str(self.root / "models/ollama"),
        }))
        self.enterContext(patch.object(ws, "_snapshot", None))
        self.hw = dict(cpuThreads=12, ramBytes=32 * ws.GIB, vramBytes=8 * ws.GIB, gpu="NVIDIA",
                       freeDiskBytes=60 * ws.GIB)
        self.detect = self.enterContext(patch.object(ws, "_hardware", return_value=self.hw))
        manifest = deepcopy(bridges.LTX_MANIFEST)
        manifest["files"] = {name:[4, "0"*64] for name in manifest["files"]}
        self.enterContext(patch.multiple(bridges, ROOT=self.root, MODEL_DIR=self.models, LTX_MANIFEST=manifest))
        self.write(self.models.parent / "main.py")
        for names in manifest["roles"].values():
            self.write(self.models / names[0])

    @staticmethod
    def write(path, data=b"test"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def install_android_fixture(self):
        for name in ws._ANDROID_FILES:
            self.write(self.root / name)
        self.write(self.root / "UE59/Engine/Build/Build.version", b'{"MajorVersion":5,"MinorVersion":9}')
        self.write(self.root / "UE59/Engine/Config/Android/Android_SDK.json",
                   b'{"platforms":"android-36","build-tools":"36.0.0","ndk":"27.2.12479018","cmake":"3.22.1"}')

    def test_inventory_is_bounded_offline_and_redacted(self):
        self.install_android_fixture()
        for name in ("Blender/build/blender.exe", "FFmpeg/build/bin/ffmpeg.exe", "Godot/g.exe",
                     "Godot/g_console.exe", "Ollama/ollama.exe", "UE59/Engine/Binaries/Win64/UnrealEditor.exe"):
            self.write(self.root / name)
        self.write(self.models / "checkpoints" / bridges.CHECKPOINT)
        self.write(ace.destination() / ace.NAME)
        for name, _, _ in h3_pack.FILES:
            if name != h3_pack.REF2VA:
                self.write(self.models / name)
        ollama = self.root / "models/ollama"
        layer = dict(mediaType="application/vnd.ollama.image.model", digest="sha256:" + "a"*64, size=4)
        self.write(ollama / "blobs" / layer["digest"].replace(":", "-"))
        self.write(ollama / "manifests/registry.ollama.ai/library/qwen2.5/7b",
                   json.dumps({"layers":[layer], "private":"secret"}).encode())
        with (patch.object(ace, "BYTES", 4),
              patch.object(h3_pack, "FILES", [(name, 4, h) for name, _, h in h3_pack.FILES]),
              patch.object(bridges, "read_json", side_effect=AssertionError),
              patch("subprocess.Popen", side_effect=AssertionError),
              patch.object(Path, "rglob", side_effect=AssertionError)):
            data = ws.profile()
        self.assertEqual(len(data["tools"]), 7)
        self.assertIn({"id":"unreal_android", "name":"Android · UE 5.9 (ARM64)", "present":True}, data["tools"])
        self.assertEqual(len(data["models"]), 5)
        self.assertTrue(all(x["present"] for x in data["tools"] + data["models"]))
        self.assertNotIn("secret", json.dumps(data))
        self.assertNotIn(self.root.name, json.dumps(data))
        self.assertFalse(data["purchases"])
        self.assertFalse(ws._preference().exists())
        data["settings"]["video"] = "bad"
        self.assertEqual(ws.profile()["settings"]["video"], "hybrid")
        self.detect.assert_called_once()

    def test_android_is_independent_of_editor_and_requires_complete_tools(self):
        self.write(self.root / "UE59/Engine/Binaries/Win64/UnrealEditor.exe")
        initial = ws.profile()
        flags = {item["id"]: item["present"] for item in initial["tools"]}
        self.assertTrue(flags["unreal"])
        self.assertFalse(flags["unreal_android"])
        self.install_android_fixture()
        refreshed = ws.profile(refresh=True)
        self.assertTrue(next(x["present"] for x in refreshed["tools"] if x["id"] == "unreal_android"))
        self.assertEqual(initial["settings"], refreshed["settings"])
        for name in ws._ANDROID_FILES:
            with self.subTest(missing=name):
                path = self.root / name
                path.unlink()
                self.assertFalse(ws._unreal_android())
                self.write(path, b"")
                self.assertFalse(ws._unreal_android())
                self.write(path)
        self.assertTrue(ws._unreal_android())

    def test_android_only_reads_bounded_metadata_and_rejects_redirects(self):
        self.install_android_fixture()
        spec = self.root / "UE59/Engine/Config/Android/Android_SDK.json"
        version = self.root / "UE59/Engine/Build/Build.version"
        original = spec.read_bytes()
        for data in (b"{}", b"[]", b"broken", b" " * 4096 + original,
                     original.replace(b"27.2.12479018", b"../../private")):
            self.write(spec, data)
            self.assertFalse(ws._unreal_android())
        self.write(spec, original)
        self.write(version, b'{"MajorVersion":5,"MinorVersion":8}')
        self.assertFalse(ws._unreal_android())
        self.write(version, b'{"MajorVersion":5,"MinorVersion":9}')
        with patch.object(Path, "open", autospec=True, side_effect=Path.open) as opened:
            self.assertTrue(ws._unreal_android())
            self.assertEqual({call.args for call in opened.call_args_list}, {(version, "rb"), (spec, "rb")})
        with patch.object(ws, "_local", return_value=False), patch.object(Path, "lstat", side_effect=AssertionError):
            self.assertFalse(ws._unreal_android())
        original_stat = Path.lstat
        def redirected(path):
            if path == self.root / "Android":
                return SimpleNamespace(st_mode=0o040755, st_file_attributes=0x400)
            return original_stat(path)
        with patch.object(Path, "lstat", redirected), patch.object(ws, "_file", side_effect=AssertionError):
            self.assertFalse(ws._unreal_android())

    def test_scan_refresh_and_conservative_fallbacks(self):
        self.assertEqual(ws.profile()["settings"], {"game":"light", "video":"hybrid"})
        self.hw.update(vramBytes=24 * ws.GIB)
        self.assertEqual(ws.profile(refresh=True)["tier"], "high")
        self.assertEqual(ws.encoder_device(), "default")
        self.hw.update(vramBytes=None, gpu=None)
        self.assertEqual(ws.profile(refresh=True)["tier"], "unknown")
        self.assertEqual(ws.game_args(), [])
        self.hw.update(vramBytes=8 * ws.GIB, gpu="AMD")
        self.assertEqual(ws.profile(refresh=True)["settings"]["video"], "standard")
        self.hw.update(gpu="NVIDIA", ramBytes=16 * ws.GIB)
        self.assertEqual(ws.profile(refresh=True)["settings"]["video"], "standard")
        self.hw.update(ramBytes=32 * ws.GIB)
        (self.models / bridges.LTX_MANIFEST["roles"]["encoder"][0]).write_bytes(b"partial")
        self.assertEqual(ws.profile(refresh=True)["settings"]["video"], "standard")

    def test_opt_out_survives_restart_no_project_or_engine_edits(self):
        for invalid in ("ram", "on", True, {}, None):
            with self.assertRaises(WorkspaceError):
                ws.configure(invalid)
        self.assertFalse(ws._preference().exists())
        self.assertEqual(ws.configure("off")["settings"], {"game":"standard", "video":"standard"})
        ws._snapshot = None
        self.assertEqual(ws.profile()["mode"], "off")
        self.assertEqual(ws.configure("auto")["settings"], {"game":"light", "video":"hybrid"})
        self.assertEqual(ws._preference().read_bytes(), b"auto\n")
        self.assertEqual((self.models.parent / "main.py").read_bytes(), b"test")
        self.assertEqual(list(self.root.rglob("*.sqlite3")), [])

    def test_new_video_graph_changes_only_placement_preserves_profile_and_workflow(self):
        args = ("A bird.", 77, "fixture")
        graph = bridges.video_graph(*args)
        self.assertEqual(graph["387"]["inputs"]["device"], "cpu")
        expected = deepcopy(graph)
        expected["387"]["inputs"]["device"] = "default"
        self.assertEqual(bridges.video_graph(*args, weights=bridges.ltx_files()), expected)
        shot = Shot("31" * 16, 1, "A bird.", seed=77)
        def device(engine, workflow=None):
            _, result, *_ = engine.prepare_graph("43"*16, shot, "", None, None, workflow)
            return result["387"]["inputs"]["device"]
        session = LtxDirector()
        self.assertEqual(device(session), "cpu")
        self.assertEqual(device(session, {"patch":{}}), "default")
        with patch.object(Profile, "files", return_value=bridges.ltx_files()):
            for mode in ("auto", "vram", "ram"):
                engine = LtxDirector(Profile("int8", "gemma-int8", mode))
                self.assertEqual(device(engine), "cpu" if mode == "ram" else "default")
        ws.configure("off")
        self.assertEqual(bridges.video_graph(*args), expected)
        self.assertEqual(device(session), "cpu")
        self.assertEqual(device(LtxDirector()), "default")

    def test_game_flags_apply_only_to_runtime_and_leave_archive_intact(self):
        artifact = self.root / "BridgeGame.zip"
        with ZipFile(artifact, "w") as archive:
            archive.writestr("Bridge.glb", b"glTF\x02\0\0\0")
        original = artifact.read_bytes()
        console = self.root / "Godot/g_console.exe"
        self.write(console)
        self.write(console.with_name("g.exe"))
        def fake_import(args, **opts):
            self.assertNotIn("--resolution", args)
            (Path(args[args.index("--path")+1]) / "Bridge.glb.import").touch()
            return SimpleNamespace(returncode=0)
        with (patch.object(bridges.subprocess, "run", side_effect=fake_import),
              patch.object(bridges.subprocess, "Popen") as run,
              patch.object(bridges, "Thread") as thread):
            thread.side_effect = lambda target, daemon: SimpleNamespace(start=target)
            bridges.launch_game(artifact)
            self.assertEqual(run.call_args.args[0][-4:], ["--resolution", "768x512", "--max-fps", "30"])
            ws.configure("off")
            bridges.launch_game(artifact)
            self.assertNotIn("--resolution", run.call_args.args[0])
            self.assertEqual(artifact.read_bytes(), original)

    def test_portable_preferences_and_manual_ffmpeg_pair_are_isolated(self):
        fixed = ws._preference()
        ws.configure("off")
        with (patch.dict(os.environ, {"STUDIO_PORTABLE":"1"}),
              patch.object(bridges, "PACKAGE", self.root / "Studio/studio")):
            path = self.root / "Studio/FFmpeg/bin/ffmpeg.exe"
            self.write(path)
            self.assertIsNone(bridges.portable_ffmpeg())
            self.write(path.with_name("ffprobe.exe"))
            self.assertEqual(bridges.executable("FFmpeg", "ffmpeg.exe"), path)
            self.assertEqual(ws._preference().parent.name, "PortableStudio")
            self.assertEqual(ws.profile(refresh=True)["mode"], "auto")
            self.assertTrue(any(tool["id"] == "ffmpeg" and tool["present"] for tool in ws.profile()["tools"]))
            ws.configure("auto")
        self.assertEqual(fixed.read_bytes(), b"off\n")
        self.assertIsNone(bridges.portable_ffmpeg())

    @unittest.skipUnless(os.name == "nt", "Windows native physical memory")
    def test_windows_memory_without_external_packages(self):
        with patch.dict(sys.modules, {"psutil":None}):
            self.assertGreater(ws._ram(), 0)


if __name__ == "__main__":
    unittest.main()

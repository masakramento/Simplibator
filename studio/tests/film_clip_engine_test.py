"""Offline checks for frozen A2V graph inputs, immutable source receipts and legacy render behavior."""

import sys
import wave
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridges
from director_engine import LtxDirector, directed_graph, english_prompt
from film_clip_engine import condition, input_upload, require_audio_nodes, restore, upload_slice
from film_shot_lora import apply as apply_lora
from project_core import WorkspaceError
from stage_graph_rules import apply, derive


def local_graph(first=None, last=None, **options):
    weights = {key: key for key in bridges.LTX_MANIFEST["roles"]}
    return directed_graph(
        "An actor sings.", 42, "StudioDirector/" + "a" * 32, 48, first, last, weights=weights, **options
    )


def make_wav(path, count, channels=2):
    with wave.open(str(path), "wb") as out:
        out.setparams((channels, 2, 48000, 0, "NONE", "not compressed"))
        out.writeframes(b"\x00\x10" * channels * count)
    return sha256(path.read_bytes()).hexdigest()


class ClipEngineTest(TestCase):
    def test_missing_native_conditioning_node_fails_before_any_audio_upload(self):
        with patch("bridges.read_json", return_value={}) as probe, patch("bridges.HTTP.open") as transfer:
            with self.assertRaises(WorkspaceError) as caught:
                require_audio_nodes("http://127.0.0.1:8188")
            self.assertIn("LTXVAudioVAEEncode", str(caught.exception))
            probe.assert_called_once()
            transfer.assert_not_called()

    def test_audio_driven_shot_can_pin_only_its_final_image(self):
        with self.assertRaises(ValueError):
            local_graph(None, "end.png")
        graph = condition(
            local_graph(None, "end.png", allow_end_only=True),
            {"masterUpload": "p.wav", "conditioningUpload": "p.wav"},
        )
        guides = [n["inputs"] for n in graph.values() if n["class_type"] == "LTXVAddGuide"]
        self.assertEqual(len(guides), 2)
        self.assertEqual({g["frame_idx"] for g in guides}, {-1})
        self.assertEqual({tuple(g["image"]) for g in guides}, {("506", 0)})
        self.assertEqual({tuple(g["latent"]) for g in guides}, {("356", 0), ("348", 0)})
        self.assertEqual(graph["374"]["inputs"]["samples"], ["533", 2])
        self.assertNotIn("501", graph)

    def test_native_ending_guide_tracks_the_last_visible_source_frame(self):
        audio = {"masterUpload": "p.wav", "conditioningUpload": "p.wav"}
        weights = {key: key for key in bridges.LTX_MANIFEST["roles"]}
        end = SimpleNamespace(path=Path("ending.png"), sha256="0" * 64)
        for native_frames, visible_frames in ((120, 105), (24, 1), (96, 96)):
            shot = SimpleNamespace(
                clip_audio=SimpleNamespace(preset="performance"),
                frames=native_frames,
                play_frames=visible_frames,
                seed=7,
                prompt="actor",
                treatment="clip",
                adapter=None,
                secondary_seed=None,
                bound_prompt=lambda _: "The performance.",
            )
            with (
                self.subTest(count=visible_frames),
                patch("bridges.ltx_files", return_value=weights),
                patch("bridges.upload_reference", return_value="end.png"),
            ):
                _, graph, *_ = LtxDirector().prepare_graph("e" * 32, shot, "", None, end, clip_audio=audio)
                for tail in ("521", "531"):
                    self.assertEqual(graph[tail]["inputs"]["frame_idx"], visible_frames - 1)

    def test_both_passes_use_frozen_voice_with_visual_guides_and_identity(self):
        for boundaries in [(None, None), ("first.png", None), ("first.png", "last.png")]:
            with self.subTest(boundaries=boundaries):
                base = local_graph(*boundaries)
                original = deepcopy(base)
                graph = condition(base, {"masterUpload": "recording.wav", "conditioningUpload": "recording.wav"})
                apply_lora(graph, {"comfyName": "identity.safetensors", "strength": 0.8})
                self.assertEqual(graph["370"]["inputs"]["audio"], ["601", 0])
                self.assertEqual(graph["601"]["inputs"]["audio"], "recording.wav")
                self.assertEqual(graph["602"]["inputs"], {"audio": ["601", 0], "audio_vae": ["386", 0]})
                self.assertEqual(graph["603"]["inputs"]["value"], 0.0)
                self.assertEqual(graph["604"]["inputs"], {"samples": ["602", 0], "mask": ["603", 0]})
                for key in ("377", "340"):
                    self.assertEqual(graph[key]["inputs"]["audio_latent"], ["604", 0])
                    self.assertEqual(graph[key]["inputs"]["video_latent"], original[key]["inputs"]["video_latent"])
                self.assertNotIn("358", graph)
                self.assertNotIn("366", graph)
                for key in ("344", "368"):
                    guider = graph[graph[key]["inputs"]["guider"][0]]
                    self.assertEqual(guider["inputs"]["model"], ["480", 0])
                self.assertEqual(derive(graph, graph), {"settings": {}, "filters": []})

    def test_source_fingerprint_partial_tail_and_import_scope(self):
        with TemporaryDirectory() as directory:
            base = Path(directory)
            raw = base / "source.wav"
            # A 4.001-second soundtrack can leave one millisecond for its final shot.
            sha = make_wav(raw, 48)
            saved = {}

            def capture(repo, data, endpoint):
                name = repo.store.root.name + "/studio-clip-" + sha256(data).hexdigest() + ".wav"
                saved[name] = data
                return name

            repo = SimpleNamespace(store=SimpleNamespace(root=base / "a"), verified=lambda value, url: raw)
            other = SimpleNamespace(store=SimpleNamespace(root=base / "b"), verified=lambda value, url: raw)
            with patch("film_clip_engine.input_upload", side_effect=capture):
                info = upload_slice(repo, raw, sha, 48000)
                master, conditioning = info["masterUpload"], info["conditioningUpload"]
                self.assertEqual(saved[master], raw.read_bytes())
                with wave.open(BytesIO(saved[conditioning])) as padded:
                    self.assertEqual(padded.getnframes(), 48000)
                    self.assertEqual(padded.readframes(48), b"\x00\x10" * 2 * 48)
                    self.assertEqual(set(padded.readframes(48000)), {0})
                graph = condition(local_graph(), info)
                self.assertEqual(
                    (graph["602"]["inputs"]["audio"], graph["370"]["inputs"]["audio"]), (["605", 0], ["601", 0])
                )
                receipt = info | {"url": "/media/p/clip-audio.wav", "sha256": sha}
                self.assertEqual(restore(repo, receipt), info)
                self.assertNotEqual(restore(other, receipt)["masterUpload"], master)
                for bad in ((raw, "0" * 64, 48000), (raw, sha, 47), (raw, sha, 480001)):
                    with self.assertRaises(WorkspaceError):
                        upload_slice(repo, *bad)
                with self.assertRaises(WorkspaceError):
                    restore(repo, receipt | {"samples": 470})
                mono = base / "mono.wav"
                mono_sha = make_wav(mono, 480, 1)
                with self.assertRaises(WorkspaceError):
                    upload_slice(repo, mono, mono_sha, 48000)
            with self.assertRaises(WorkspaceError):
                input_upload(repo, raw.read_bytes(), "https://example.net")

    def test_native_graph_cannot_replace_audio_or_zero_mask(self):
        graph = condition(local_graph(), {"masterUpload": "p/a.wav", "conditioningUpload": "p/a.wav"})
        for key, setting, value in (
            ("601", "audio", "another.wav"),
            ("603", "value", 1.0),
            ("340", "audio_latent", ["367", 1]),
        ):
            changed = deepcopy(graph)
            changed[key]["inputs"][setting] = value
            with self.assertRaises(WorkspaceError):
                derive(graph, changed)
        patch_data = {
            "settings": {},
            "filters": [
                {"id": "601", "type": "ImageInvert", "values": {}},
                {"id": "603", "type": "ImageBlur", "values": {"blur_radius": 2, "sigma": 1.0}},
            ],
        }
        with_filters = apply(graph, patch_data)
        self.assertEqual(with_filters["601"], graph["601"])
        self.assertEqual(with_filters["603"], graph["603"])
        filters = derive(graph, with_filters)["filters"]
        self.assertEqual([f["type"] for f in filters], ["ImageInvert", "ImageBlur"])
        self.assertEqual(filters[1]["values"], patch_data["filters"][1]["values"])

    def test_prompt_treatment_and_native_override(self):
        self.assertEqual(english_prompt("", "Walk.", 24), "One continuous 1-second animated shot. Walk.")
        for treatment in ("film", "clip"):
            self.assertNotIn("animated shot", english_prompt("", "Walk.", 48, treatment))
        frozen = SimpleNamespace(preset="performance")
        shot = SimpleNamespace(
            clip_audio=frozen,
            frames=24,
            seed=7,
            prompt="plain",
            treatment="clip",
            adapter=None,
            secondary_seed=None,
            action_text=lambda: "Author's action and direction.",
            bound_prompt=lambda _: "",
        )
        info = {"masterUpload": "p/a.wav", "conditioningUpload": "p/a.wav"}
        weights = {key: key for key in bridges.LTX_MANIFEST["roles"]}
        with patch("bridges.ltx_files", return_value=weights):
            engine = LtxDirector()
            _, _, effective, _, _ = engine.prepare_graph("b" * 32, shot, "", None, None, clip_audio=info)
            self.assertIn("Author's action and direction.", effective)
            self.assertIn("articulates", effective)
            shot.bound_prompt = lambda _: "Exact edited positive"
            _, _, effective, _, _ = engine.prepare_graph("b" * 32, shot, "", None, None, clip_audio=info)
            self.assertEqual(effective, "Exact edited positive")


if __name__ == "__main__":
    main()

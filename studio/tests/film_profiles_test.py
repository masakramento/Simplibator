"""Model choices, signed file integrity, project isolation, native graph and strict capacity."""

from pathlib import Path
import hashlib
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from director_core import Shot
from director_engine import LtxDirector
from director_storage import DirectorFiles
from film_profile_assets import check_disk_space, descriptor, install, verified_location
from film_profile_routes import get_profiles, post_profiles
from film_profile_runtime import FLAGS, GIB
from film_profiles import DEFAULT, Profile, bind_engine, checked_select, parsed, selection, signature
from project_core import WorkspaceError
from stage_pipeline import StagePipeline
from store import Store, Conflict


class FilmProfilesTest(unittest.TestCase):
    def setUp(self):
        local = tempfile.TemporaryDirectory()
        self.addCleanup(local.cleanup)
        self.path = Path(local.name)
        self.host = {
            "gpu": "Test CUDA",
            "comfy": "0.45.0",
            "computeCapability": "12.0",
            "freeVram": 14 * GIB,
            "totalVram": 16 * GIB,
            "totalRam": 48 * GIB,
        }
        self.a = self.film("a")
        self.b = self.film("b")
        self.video = {"template": "ltx-default"}
        self.weights = {
            role: role + ".safetensors" for role in ("transformer", "encoder", "video_vae", "audio_vae", "upscaler")
        }
        self.profile = {"quantization": "w4a8", "encoder": "gemma-w4a8", "memory": "ram"}

    def film(self, key):
        repo = DirectorFiles(Store(self.path / key, self.path, seed_examples=False))
        return SimpleNamespace(scope=key, repo=repo, stages=StagePipeline(key, repo))

    def test_memory_policies_require_actual_fitting_capacity(self):
        p = Profile("w4a8", "gemma-w4a8", "vram")
        with self.assertRaisesRegex(WorkspaceError, "GPU-only requires"):
            p.preflight(host=self.host, require_files=False)
        p.preflight(host={**self.host, "freeVram": 80 * GIB, "totalVram": 80 * GIB}, require_files=False)
        Profile("bf16", "gemma-bf16", "ram").preflight(host=self.host, require_files=False)
        self.assertIn("--lowvram", FLAGS["ram"])
        self.assertIn("--disable-dynamic-vram", FLAGS["ram"])
        self.assertIn("--gpu-only", FLAGS["vram"])
        with self.assertRaisesRegex(WorkspaceError, "native quantization"):
            Profile("w4a8", "gemma-int8", "auto").preflight(
                host={**self.host, "nativeFormats": {"w4a8": False}}, require_files=False
            )

    def test_project_revision_conflict_and_cached_old_takes(self):
        with (
            patch("film_profiles.hardware", return_value=self.host),
            patch("film_profiles.Profile.files", return_value=self.weights),
            patch("film_profile_routes.hardware", return_value=self.host),
        ):
            route = "/profiles/save"
            saved = post_profiles(self.a, route, {"expectedRevision": None, "profile": self.profile})
            self.assertEqual(get_profiles(self.a, "")["revision"], saved["revision"])
            self.assertEqual(selection(self.b.stages.store), DEFAULT)
            self.assertIsNone(signature(self.b.stages.store, self.video))
            self.assertIsNotNone(signature(self.a.stages.store, self.video))
            self.assertIsNone(signature(self.a.stages.store, {"template": "ltx-api"}))
            self.assertIsNone(LtxDirector().profile)
            self.assertEqual(bind_engine(LtxDirector(), self.a.repo, self.a.stages).profile.memory, "ram")
            self.assertIsNone(bind_engine(LtxDirector(), self.b.repo, self.b.stages).profile)
            with self.assertRaises(Conflict):
                post_profiles(self.a, route, {"expectedRevision": None, "profile": self.profile})
            other = {**self.profile, "memory": "auto"}
            previous = signature(self.a.stages.store, self.video)
            post_profiles(self.a, route, {"expectedRevision": saved["revision"], "profile": other})
            self.assertNotEqual(previous, signature(self.a.stages.store, self.video))
            self.assertEqual(get_profiles(self.b, "/profiles")["measurements"], [])
            with self.a.repo.store.connection() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM film_stage_revisions").fetchone()[0], 2)

    def test_native_graph_is_bound_to_scoped_choices_and_cpu(self):
        engine = LtxDirector(Profile("w4a8", "gemma-w4a8", "ram"))
        shot = Shot("31" * 16, 1, "A yellow duck.", seed=550)
        with patch.object(Profile, "files", return_value=self.weights):
            base, graph, prompt, seed, _ = engine.prepare_graph("43" * 16, shot, "", None, None)
        self.assertEqual(
            graph["387"]["inputs"], {"clip_name": "encoder.safetensors", "type": "ltxv", "device": "cpu"}
        )
        self.assertEqual(graph["384"]["inputs"]["unet_name"], "transformer.safetensors")
        self.assertEqual(graph["384"]["inputs"]["weight_dtype"], "default")
        self.assertEqual(seed, 550)
        self.assertEqual(base, graph)

    def test_resumed_install_counts_existing_verified_range_lengths(self):
        cache, dest = self.path / "parts", self.path / "models"
        cache.mkdir()
        dest.mkdir()
        (cache / "0000.part").write_bytes(b"1234")
        (cache / "0001.part").write_bytes(b"ab")
        (cache / "unrelated.bin").write_bytes(b"ignored")
        reserve = 128 * 1024**2
        with patch("film_profile_assets.CHUNK", 4), patch("film_profile_assets.shutil.disk_usage") as capacity:
            capacity.return_value.free = reserve + 14
            check_disk_space(cache, dest, 10)
            capacity.return_value.free -= 1
            with self.assertRaisesRegex(WorkspaceError, "Insufficient temporary"):
                check_disk_space(cache, dest, 10)

    def test_mixed_quantizations_attribute_each_publisher_without_changing_take_identity(self):
        from film_profile_assets import COMPACT, COMPACT_REV, OFFICIAL, OFFICIAL_REV

        profile = Profile("nvfp4", "gemma-w4a8", "auto")
        receipt = profile.receipt()
        self.assertEqual((receipt["modelSource"], receipt["modelRevision"]), (OFFICIAL, OFFICIAL_REV))
        self.assertEqual((receipt["encoderSource"], receipt["encoderRevision"]), (COMPACT, COMPACT_REV))
        self.assertEqual(
            profile.identity(), {k: v for k, v in receipt.items() if k not in {"encoderSource", "encoderRevision"}}
        )

    def test_gated_metadata_stays_on_the_official_hub(self):
        from film_profile_assets import ASSETS, SignedLocation

        # An operator-configured mirror must never receive a stored Hugging Face credential.
        build = Mock(return_value="https://mirror.invalid/model")
        fetch = Mock()
        hub = SimpleNamespace(hf_hub_url=build, get_hf_file_metadata=fetch)
        with patch.dict(sys.modules, {"huggingface_hub": hub}):
            with self.assertRaisesRegex(ValueError, "metadata origin"):
                SignedLocation(ASSETS["int8"]).get()
        self.assertEqual(build.call_args.kwargs["endpoint"], "https://huggingface.co")
        fetch.assert_not_called()

    def test_metadata_transport_error_is_bounded_and_retriable(self):
        from film_profile_assets import ASSETS, SignedLocation

        fetch = Mock(side_effect=Exception("temporary provider request failure"))
        hub = SimpleNamespace(
            hf_hub_url=Mock(return_value="https://huggingface.co/approved"), get_hf_file_metadata=fetch
        )
        with patch.dict(sys.modules, {"huggingface_hub": hub}), self.assertRaisesRegex(OSError, "Retry to resume"):
            SignedLocation(ASSETS["int8"]).get()

    def test_file_integrity_and_install_consent(self):
        spec = {
            "role": "diffusion_models",
            "name": "test.safetensors",
            "bytes": 3,
            "sha256": hashlib.sha256(b"yes").hexdigest(),
        }
        root = self.path / "weights"
        (root / spec["role"]).mkdir(parents=True)
        target = root / spec["role"] / spec["name"]
        target.write_bytes(b"bad")
        with patch("film_profile_assets.root", return_value=root):
            self.assertIsNone(verified_location(spec, hash_file=True))
            target.write_bytes(b"yes")
            self.assertEqual(verified_location(spec, hash_file=True), target)
            target.write_bytes(b"bad")
            self.assertIsNone(verified_location(spec, hash_file=True))
            record = descriptor("w4a8")
            self.assertTrue(record["source"].startswith("https://huggingface.co/neuregex/"))
            self.assertEqual(len(record["sha256"]), 64)
            with self.assertRaisesRegex(WorkspaceError, "Approve"):
                install("w4a8", consent=True, expected_digest="wrong")
            with self.assertRaisesRegex(WorkspaceError, "Approve"):
                post_profiles(
                    self.a, "install", {"id": "w4a8", "manifestSha256": record["manifestSha256"], "consent": False}
                )
            with self.assertRaises(WorkspaceError):
                descriptor("../../secret")
        with self.assertRaises(WorkspaceError):
            parsed({**DEFAULT, "argv": ["--listen", "0.0.0.0"]})
        with self.assertRaises(WorkspaceError):
            parsed({**DEFAULT, "quantization": "/user/weights"})
        with self.assertRaises(WorkspaceError):
            parsed({**DEFAULT, "memory": "cpu-only"})

    def test_auto_requires_no_download_or_global_mutation(self):
        with patch(
            "film_profiles.verified_location",
            side_effect=lambda spec: spec if spec["id"] in {"nvfp4", "gemma-int8", "w4a8"} else None,
        ):
            fast = checked_select(DEFAULT, self.host)
            self.assertEqual((fast.quantization, fast.encoder), ("nvfp4", "gemma-int8"))
            compact = checked_select(DEFAULT, {**self.host, "computeCapability": "8.6"})
            self.assertEqual((compact.quantization, compact.encoder), ("w4a8", "gemma-int8"))

    def test_isolated_profile_is_independent_of_shared_service_and_provider_keys(self):
        from film_profile_runtime import worker_environment
        import os

        host = {**self.host, "comfy": None}
        with (
            patch("film_profile_runtime.hardware", return_value=host),
            patch("film_profile_runtime.installation") as install_runtime,
            patch("film_profiles.Profile.files", return_value=self.weights),
        ):
            LtxDirector(Profile("nvfp4", "gemma-int8", "ram")).available()
            install_runtime.assert_called_once()
            with self.assertRaisesRegex(WorkspaceError, "Start the local Comfy"):
                LtxDirector(Profile("nvfp4", "gemma-int8", "auto")).available()
        with patch.dict(
            os.environ,
            {
                "HF_TOKEN": "secret",
                "OPENAI_API_KEY": "secret",
                "AZURE_SPEECH_KEY": "secret",
                "CUDA_VISIBLE_DEVICES": "1",
            },
        ):
            env = worker_environment()
            self.assertEqual(env["CUDA_VISIBLE_DEVICES"], "1")
            for key in ("HF_TOKEN", "OPENAI_API_KEY", "AZURE_SPEECH_KEY"):
                self.assertNotIn(key, env)

    def test_private_reference_is_uploaded_only_to_the_owning_worker(self):
        shot = Shot("41" * 16, 1, "A blue duck.", seed=550)
        frame = SimpleNamespace(path=self.path / "frame.png", sha256="f" * 64)
        engine = LtxDirector(Profile("nvfp4", "gemma-int8", "ram"))
        with (
            patch.object(Profile, "files", return_value=self.weights),
            patch("bridges.upload_reference", return_value="studio-ref-" + "c" * 32 + ".png") as upload,
        ):
            _, graph, *_ = engine.prepare_graph("42" * 16, shot, "", frame, None, endpoint="http://127.0.0.1:30303")
        upload.assert_called_once_with(frame.path, frame.sha256, endpoint="http://127.0.0.1:30303")
        self.assertEqual(graph["501"]["inputs"]["image"], upload.return_value)


if __name__ == "__main__":
    unittest.main()

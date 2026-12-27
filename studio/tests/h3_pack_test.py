"""Offline ENG-02 acceptance for the H3 pack. Use only disposable, tiny fixtures."""

import hashlib
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import h3_pack as pack
from project_core import WorkspaceError


class H3PackTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "models"
        self.enterContext(patch.dict(os.environ, STUDIO_PROFILE_MODELS=str(self.root)))
        self.real = pack.describe()
        self.content = {name: bytes([i]) * (8 + i) for i, (name, _, _) in enumerate(pack.FILES, 1)}
        files = tuple((name, len(data), hashlib.sha256(data).hexdigest()) for name, data in self.content.items())
        self.enterContext(patch.object(pack, "FILES", files))
        self.name, self.size, self.sha = files[0]
        self.target = self.root / self.name
        self.part = self.target.with_name(f".h3-{self.sha}.part")
        self.before = pack.describe()
        self.progress = Mock()
        self.hub = Mock()
        self.hub.hf_hub_url.side_effect = lambda repo, name, **_: f"https://huggingface.co/{repo}/{name}"
        self.hub.get_hf_file_metadata.side_effect = self.metadata
        self.client = Mock()
        self.client.get.side_effect = self.response
        self.client.__enter__ = Mock(return_value=self.client)
        self.client.__exit__ = Mock(return_value=False)
        self.enterContext(patch.dict(sys.modules, {
            "requests": SimpleNamespace(Session=lambda: self.client), "huggingface_hub": self.hub,
        }))

    def metadata(self, url, *, token, timeout):
        self.assertIs(token, False)
        data = self.content[url.split(f"/{pack.REPO}/")[1]]
        return SimpleNamespace(commit_hash=pack.REVISION, size=len(data), etag=hashlib.sha256(data).hexdigest(),
                               location=url.replace("huggingface.co", "cdn.hf.co"))

    def response(self, url, *, stream, allow_redirects, headers, timeout):
        self.assertFalse(allow_redirects)
        self.assertFalse(self.client.trust_env)
        self.assertTrue(stream)
        data = self.content[url.split(f"/{pack.REPO}/")[1]]
        start = int(headers["Range"].split("=")[1].split("-")[0])
        self.assertEqual(headers["Range"], f"bytes={start}-{len(data) - 1}")
        response = Mock(status_code=206, headers={"Content-Range": f"bytes {start}-{len(data) - 1}/{len(data)}"})
        response.iter_content.return_value = [data[start:start + 3], data[start + 3:]]
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        return response

    def install(self, **args):
        defaults = dict(consent=True, expected_digest=self.before["digest"], progress=self.progress)
        return pack.install(**{**defaults, **args})

    def test_pins_and_consent_bind_destination_revision_and_content(self):
        self.assertEqual((self.real["bytes"], len(self.real["files"])), (61044221775, 5))
        self.assertEqual(self.real["revision"], "4b53a35191437de05370da548e59aeabe2a5a09a")
        self.assertRegex(self.real["digest"], r"^[0-9a-f]{64}$")
        for item in self.real["files"]:
            self.assertRegex(item["name"], r"^(diffusion_models|text_encoders|vae)/[a-z0-9_]+\.safetensors$")
            self.assertRegex(item["sha256"], r"^[0-9a-f]{64}$")
        with self.assertRaises(WorkspaceError):
            self.install(consent=1)
        with patch.object(pack, "REVISION", "a" * 40), self.assertRaises(WorkspaceError):
            self.install()
        with patch.object(pack, "FILES", pack.FILES[:-1]), self.assertRaises(WorkspaceError):
            self.install()
        with patch.dict(os.environ, STUDIO_PROFILE_MODELS=str(self.root.parent / "other")):
            with self.assertRaises(WorkspaceError):
                self.install()
        self.assertEqual(list(self.root.parent.iterdir()), [])
        self.client.get.assert_not_called()

    def test_pack_reuses_exact_files_and_does_not_change_other_root(self):
        other = self.root.parent / "other" / self.name
        other.parent.mkdir(parents=True)
        other.write_bytes(b"untouched")
        self.assertEqual(self.install(), {"downloadedBytes": self.before["bytes"]})
        for name, data in self.content.items():
            self.assertEqual((self.root / name).read_bytes(), data)
            self.progress.assert_any_call(name, len(data), len(data))
        self.assertTrue(all(f["present"] for f in pack.describe()["files"]))
        self.assertEqual(pack.describe()["digest"], self.before["digest"])
        self.assertEqual(self.install(), {"downloadedBytes": 0})
        self.assertEqual(self.client.get.call_count, 5)
        self.assertEqual(other.read_bytes(), b"untouched")

    def test_director_skips_ref2va_only_and_caches_settled_hashes(self):
        with self.assertRaises(WorkspaceError):
            pack.verify_director()
        self.install()
        (self.root / pack.REF2VA).unlink()
        for name in self.content:
            if name != pack.REF2VA:
                os.utime(self.root / name, (1600000000, 1600000000))
        with patch.object(hashlib, "file_digest", wraps=hashlib.file_digest) as digest:
            pack.verify_director()
            pack.verify_director()
            self.assertEqual(digest.call_count, 4)
        self.target.write_bytes(b"x" * self.size)
        with self.assertRaises(WorkspaceError) as error:
            pack.verify_director()
        self.assertEqual(error.exception.code, "action_weights")

    def test_collision_at_last_path_aborts_before_any_transfer(self):
        last = self.root / pack.FILES[-1][0]
        last.parent.mkdir(parents=True)
        bad = b"?" * pack.FILES[-1][1]
        last.write_bytes(bad)
        with self.assertRaisesRegex(WorkspaceError, "preserved"):
            self.install()
        self.assertEqual(last.read_bytes(), bad)
        self.hub.get_hf_file_metadata.assert_not_called()

    def test_cancellation_keeps_partial_and_can_resume_with_exact_free_space(self):
        def stop(name, done, total):
            if done == 3:
                raise RuntimeError("cancel")

        with self.assertRaisesRegex(RuntimeError, "cancel"):
            self.install(progress=stop)
        self.assertEqual(self.part.read_bytes(), self.content[self.name][:3])
        self.assertFalse(self.target.exists())
        with patch.object(pack.shutil, "disk_usage") as capacity:
            capacity.return_value.free = self.before["bytes"] - 3 + 128 * 1024**2
            self.assertEqual(self.install(), {"downloadedBytes": self.before["bytes"] - 3})
        self.assertEqual(self.client.get.call_args_list[1].kwargs["headers"]["Range"], f"bytes=3-{self.size - 1}")
        self.assertFalse(self.part.exists())
        self.assertEqual(self.target.read_bytes(), self.content[self.name])

    def test_cancellation_after_verification_preserves_a_complete_partial(self):
        self.target.parent.mkdir(parents=True)
        self.part.write_bytes(self.content[self.name])
        progress = Mock(side_effect=[None, RuntimeError("cancel")])
        with self.assertRaisesRegex(RuntimeError, "cancel"):
            self.install(progress=progress)
        self.assertFalse(self.target.exists())
        self.client.get.assert_not_called()
        self.assertEqual(self.install(progress=None), {"downloadedBytes": self.before["bytes"] - self.size})
        self.assertEqual(self.client.get.call_count, 4)

    def test_concurrent_install_fails_without_network_access(self):
        from filelock import FileLock

        self.root.mkdir()
        with FileLock(str(self.root / ".simplibator-h3.lock")), self.assertRaises(WorkspaceError) as error:
            self.install()
        self.assertEqual(error.exception.status, 409)
        self.client.get.assert_not_called()

    def test_disk_preflight_accounts_for_the_whole_pack(self):
        with patch.object(pack.shutil, "disk_usage") as capacity:
            capacity.return_value.free = self.before["bytes"] - 1 + 128 * 1024**2
            with self.assertRaises(WorkspaceError) as error:
                self.install()
        self.assertEqual(error.exception.status, 507)
        self.client.get.assert_not_called()

    def test_corrupted_resumed_file_set_aside_before_promotion(self):
        self.target.parent.mkdir(parents=True)
        self.part.write_bytes(b"bad")
        with self.assertRaisesRegex(WorkspaceError, "SHA-256"):
            self.install()
        self.assertFalse(self.target.exists())
        self.assertEqual(len(list(self.target.parent.glob("*.invalid-*"))), 1)
        self.assertEqual(self.install(), {"downloadedBytes": self.before["bytes"]})

    def test_metadata_and_response_ranges_must_match(self):
        self.hub.get_hf_file_metadata.side_effect = None
        self.hub.get_hf_file_metadata.return_value = SimpleNamespace(
            commit_hash=pack.REVISION, size=self.size, etag=self.sha, location="https://invalid.example/file")
        with self.assertRaisesRegex(WorkspaceError, "metadata"):
            self.install()
        self.client.get.assert_not_called()
        self.hub.get_hf_file_metadata.side_effect = self.metadata
        response = Mock(status_code=206, headers={"Content-Range": "bytes 0-3/4"})
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        self.client.get.side_effect = None
        self.client.get.return_value = response
        with self.assertRaisesRegex(WorkspaceError, "range"):
            self.install()
        self.assertFalse(self.part.exists())

    def test_untrusted_root_and_hard_linked_partial_are_rejected(self):
        unsafe = self.root / ".." / "other"
        with patch.dict(os.environ, STUDIO_PROFILE_MODELS=str(unsafe)):
            with self.assertRaisesRegex(WorkspaceError, "redirects"):
                self.install(expected_digest=pack.describe()["digest"])
        self.target.parent.mkdir(parents=True)
        original = self.root.parent / "original"
        original.write_bytes(b"data")
        os.link(original, self.part)
        with self.assertRaisesRegex(WorkspaceError, "unsafe"):
            self.install()
        self.assertEqual(original.read_bytes(), b"data")
        self.client.get.assert_not_called()

    def test_new_target_appearing_during_download_is_never_replaced(self):
        def occupy(name, done, total):
            if name == self.name and done == total:
                self.target.write_bytes(b"owner file")
        with self.assertRaises(WorkspaceError):
            self.install(progress=occupy)
        self.assertEqual(self.target.read_bytes(), b"owner file")

    def test_transfer_errors_do_not_leak_signed_urls(self):
        self.client.get.side_effect = OSError("private-signed-url")
        with self.assertRaises(WorkspaceError) as error:
            self.install()
        self.assertNotIn("private-signed-url", str(error.exception))
        self.assertFalse(self.target.exists())


if __name__ == "__main__":
    unittest.main()

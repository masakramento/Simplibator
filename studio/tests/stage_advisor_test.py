"""Consent, project isolation, real HTTP protocols, validated results and staged installation."""
import hashlib
import io
import json
import os
import secrets
import sys
import threading
import types
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import stage_advisor as advisor
import stage_advisor_install as installer
import stage_api as api
from project_core import WorkspaceError
from stage_api_worker import make_server


CATALOG = [{"id": "source-audio", "name": "Use current audio", "mode": "local", "description": "Keep existing voice"},
           {"id": "piper", "name": "Piper", "mode": "local", "description": "Render voices locally",
            "options": {"speaker": ["tetiana", "mykyta", "serhiy"], "pace": [90, 100, 110]}},
           {"id": "cog-api", "name": "Worker", "mode": "api", "description": "Send to a selected worker"}]


class AdvisorTests(unittest.TestCase):
    def test_proposals_separate_client_and_local_and_constrain_outputs(self):
        with patch.object(advisor, "codex_choice", side_effect=AssertionError) as start:
            with self.assertRaises(WorkspaceError):
                advisor.propose("voice", "Озвуч голосом Сергія.", CATALOG, provider="codex")
            local = advisor.propose("voice", "Озвуч локально, голосом Сергія, швидше.", CATALOG, provider="local")
            self.assertEqual(local["templateId"], "piper")
            self.assertEqual(local["options"], {"speaker": "serhiy", "pace": 110})
            self.assertEqual(local["toolId"], "piper-serhiy")
            start.assert_not_called()
        for invalid in ({"templateId": "outside", "choices": [], "reason": "No"},
                        {"templateId": "piper", "choices": ["piper/speaker/4"], "reason": "No"},
                        {"templateId": "cog-api", "choices": ["piper/speaker/0"], "reason": "No"},
                        {"templateId": "piper", "choices": ["piper/speaker/0", "piper/speaker/1"], "reason": "No"}):
            with patch.object(advisor, "codex_choice", return_value=invalid):
                with self.assertRaises(WorkspaceError):
                    advisor.propose("voice", "Use a higher voice.", CATALOG, provider="codex", consent=True)

    def test_codex_process_constrained_and_schema_result_wired(self):
        def fake_run(args, **kwargs):
            self.assertEqual(args[0], "codex-fixture.exe")
            self.assertIn("--ignore-user-config", args)
            self.assertIn("read-only", args)
            self.assertIn("--ephemeral", args)
            self.assertIn('web_search="disabled"', args)
            self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
            self.assertNotIn("STUDIO_STAGE_WORKER_KEY", kwargs["env"])
            self.assertNotIn("shell", kwargs)
            sent = kwargs["input"].decode()
            self.assertIn("Use a lighter voice", sent)
            self.assertNotIn(str(Path.home()), sent)
            schema = json.loads(Path(args[args.index("--output-schema")+1]).read_text())
            self.assertFalse(schema["additionalProperties"])
            Path(args[args.index("--output-last-message")+1]).write_text(json.dumps(
                {"templateId": "piper", "choices": ["piper/speaker/0"], "reason": "Choose the brighter voice."}))
            return types.SimpleNamespace(returncode=0)
        with patch.object(advisor, "codex_cli", return_value="codex-fixture.exe"), patch.object(
                advisor.subprocess, "run", side_effect=fake_run), patch.dict(
                os.environ, {"OPENAI_API_KEY": "unrelated-example", "STUDIO_STAGE_WORKER_KEY": "unrelated-example"}):
            proposal = advisor.propose("voice", "Use a lighter voice", CATALOG, consent=True)
        self.assertEqual(proposal["provider"], "codex")
        self.assertEqual(proposal["options"], {"speaker": "tetiana"})
        self.assertIsNone(proposal["toolId"])


class ClientsTests(unittest.TestCase):
    def test_two_live_http_workers_and_project_scope(self):
        client, project, other, token = api.StageApis(), uuid4().hex, uuid4().hex, secrets.token_urlsafe(32)
        for service in api.PROVIDERS:
            with self.subTest(service=service), make_server(service, 0, "public-fixture", token) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                url = f"http://127.0.0.1:{server.server_port}"
                try:
                    args = (project, "captions", service)
                    with self.assertRaises(WorkspaceError):
                        client.bind(*args, url, token)
                    with self.assertRaises(WorkspaceError):
                        client.bind(*args, url, secrets.token_urlsafe(20), consent=True)
                    public = client.bind(*args, url, token, consent=True)
                    self.assertTrue(public["bound"])
                    self.assertNotIn(token, json.dumps(public))
                    self.assertNotIn(token, repr(client._bindings[args]))
                    self.assertFalse(client.status(other, "captions", service)["bound"])
                    payload = {"data": {"shots": [{"seconds": 2, "prompt": "wave", "caption": "Привіт!"}]}}
                    with self.assertRaises(WorkspaceError):
                        client.run(*args, payload)
                    with self.assertRaises(WorkspaceError):
                        client.run(other, "captions", service, payload, consent=True)
                    value = client.run(*args, payload, consent=True)
                    self.assertEqual(value["files"]["captions"].decode(),
                                     "1\n00:00:00,000 --> 00:00:02,000\nПривіт!\n")
                    self.assertEqual(value["endpointId"], public["endpointId"])
                    self.assertEqual(public, client.bind(*args, url, token, consent=True))
                    self.assertFalse(client.forget(*args)["bound"])
                    with self.assertRaises(WorkspaceError):
                        client.run(*args, payload, consent=True)
                finally:
                    server.shutdown()
                    thread.join(3)

    def test_files_and_identity_are_checked_on_both_sides(self):
        for addr in ("http://example.com:5555", "http://127.0.0.1:8888/worker", "https://key@localhost:9999",
                     "http://localhost:9999/?key=x", "ftp://127.0.0.1:8888", "http://127.0.0.1:100000"):
            with self.assertRaises(WorkspaceError):
                api.normalize_endpoint(addr)
        packets = api.pack_files({"captions": b"1\n00:00:00,000 --> 00:00:01,000\nOK\n"}, {"captions"})
        packets["captions"]["sha256"] = "0"*64
        with self.assertRaises(WorkspaceError):
            api.unpack_files(packets, {"captions"})
        with self.assertRaises(WorkspaceError):
            api.pack_files({"video": "C:/example.mp4"}, {"video"})
        with self.assertRaises(WorkspaceError):
            api.file_packet("frame", b"unreadable")
        client = api.StageApis()
        scope = (uuid4().hex, "captions", "bento-api")
        client._bindings[scope] = api.Connection("http://127.0.0.1:8888", "fixture-key", "known", "worker", "1")
        with patch.object(client, "_call", return_value={"project": uuid4().hex, "workerId": "worker", "engine": "1"}):
            with self.assertRaisesRegex(WorkspaceError, "scope"):
                client.run(*scope, {"data": {}}, consent=True)
        with patch.object(client, "_call", return_value={"project": scope[0], "workerId": "worker", "engine": "2"}):
            with self.assertRaisesRegex(WorkspaceError, "changed"):
                client.run(*scope, {"data": {}}, consent=True)


class InstallTests(unittest.TestCase):
    def test_explicit_package_consent_atomic_publish_retry_and_tamper_check(self):
        with TemporaryDirectory() as scratch:
            target = Path(scratch) / "managed/models"
            reviewed = (("model.bin", 4, hashlib.sha256(b"TEST").hexdigest()),
                        ("NOTICE.md", 4, hashlib.sha256(b"NOTE").hexdigest()))
            with patch.object(installer, "FILES", reviewed), patch.object(installer, "destination", return_value=target):
                descriptor = installer.tool_catalog()[0]
                manifest = descriptor["manifestSha256"]
                self.assertEqual(descriptor["bytes"], 8)
                self.assertFalse(descriptor["installed"])
                with patch.object(installer, "fetch_file", side_effect=AssertionError):
                    for consent, digest in ((False, manifest), (True, "wrong")):
                        with self.assertRaises(WorkspaceError):
                            installer.install_tool(installer.TOOL, consent=consent, expected_digest=digest)
                    self.assertFalse(target.parent.exists())
                class Stream(io.BytesIO):
                    headers = {}
                client = types.SimpleNamespace(open=lambda url, timeout: Stream(
                    b"TEST" if url.endswith("model.bin") else b"bad!"))
                with patch.object(installer.request, "build_opener", return_value=client):
                    with self.assertRaisesRegex(WorkspaceError, "integrity"):
                        installer.install_tool(installer.TOOL, consent=True, expected_digest=manifest)
                self.assertFalse(target.exists())
                self.assertEqual(list(target.parent.iterdir()), [])
                client.open = lambda url, timeout: Stream(b"TEST" if url.endswith("model.bin") else b"NOTE")
                with patch.object(installer.request, "build_opener", return_value=client):
                    self.assertTrue(installer.install_tool(installer.TOOL, consent=True, expected_digest=manifest)["installed"])
                with patch.object(installer, "fetch_file", side_effect=AssertionError):
                    self.assertEqual(installer.install_tool(installer.TOOL, consent=True, expected_digest=manifest)["downloadedBytes"], 0)
                (target / "model.bin").write_bytes(b"edit")
                self.assertFalse(installer.tool_catalog()[0]["installed"])
                with self.assertRaises(WorkspaceError):
                    installer.install_tool(installer.TOOL, consent=True, expected_digest=manifest)
                self.assertEqual((target/"model.bin").read_bytes(), b"edit")


if __name__ == "__main__":
    unittest.main()

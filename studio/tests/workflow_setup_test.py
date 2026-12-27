"""No live account, model request, project, message or persistent user settings."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import workflow_setup as ws
from project_core import WorkspaceError

SNAPSHOT = dict(hardware=dict(cpuThreads=12, ramBytes=24*2**30, vramBytes=8*2**30, gpu="NVIDIA",
                             freeDiskBytes=10*2**30, serial="private-number"),
                tools=[dict(id="godot", name="private-name", present=True),
                       dict(id="ffmpeg", name="ff", present=False)],
                models=[dict(id="unknown-model", present=True)])


class WelcomeTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.service = ws.StudioSetup(self.home)
        self.enterContext(patch.object(ws.workstation_profile, "profile", return_value=SNAPSHOT))
        self.enterContext(patch.object(ws.stage_advisor, "codex_cli", return_value="codex"))
        self.proc = self.enterContext(patch.object(ws.subprocess, "run", side_effect=AssertionError))

    def submit(self, action, **data):
        return self.service.handle({"action": action, "projectId": "legacy", **data})

    def test_portable_does_not_inherit_the_installed_publishing_vault(self):
        import os
        from social_accounts_vault import AccountVault
        with patch.dict(os.environ, {"LOCALAPPDATA": str(self.home), "STUDIO_PORTABLE": "0"}):
            standard = AccountVault("legacy")
            os.environ["STUDIO_PORTABLE"] = "1"
            portable = AccountVault("legacy")
            self.assertNotEqual(standard.path, portable.path)
            self.assertEqual(portable.path.parent.parent.parent.name, "PortableStudio")

    def test_workspace_scope_and_restart(self):
        self.assertFalse(self.submit("state")["complete"])
        self.assertEqual(self.submit("profile")["hardware"], SNAPSHOT["hardware"])
        with self.assertRaises(WorkspaceError):
            self.submit("complete", projectId="wrong")
        self.submit("complete")
        self.service = ws.StudioSetup(self.home)
        self.assertTrue(self.submit("state")["complete"])
        self.proc.assert_not_called()

    def test_no_identity_in_summary_and_strict_consent(self):
        preview = self.submit("preview", locale="uk")
        for value in ("private-", "unknown-model", "ffmpeg", "legacy", "verify"):
            self.assertNotIn(value, preview["message"])
        self.assertIn("Ukrainian", preview["message"])
        self.assertIn("game", preview["message"])
        with self.assertRaises(WorkspaceError):
            self.submit("recommend", approved=1, ticket=preview["ticket"])
        with patch.object(ws, "recommend", return_value={"choices": []}) as model:
            self.submit("recommend", approved=True, ticket=preview["ticket"], message="other")
            self.assertEqual(model.call_args.args[0], preview["message"])
            with self.assertRaises(WorkspaceError):
                self.submit("recommend", approved=True, ticket=preview["ticket"])
            model.assert_called_once()

    def test_timeout_and_expiry_never_retry(self):
        token = self.submit("preview")["ticket"]
        with patch.object(ws.time, "monotonic", return_value=10**14), self.assertRaises(WorkspaceError):
            self.submit("recommend", approved=True,ticket=token)
        token = self.submit("preview")["ticket"]
        self.proc.side_effect = TimeoutError
        for _ in range(2):
            with self.assertRaises(WorkspaceError):
                self.submit("recommend",approved=True,ticket=token)
        self.proc.assert_called_once()

    def test_advisor_response_is_data_only(self):
        def fake(cmd, **kwargs):
            self.assertIn("read-only", cmd)
            self.assertIn('forced_login_method="chatgpt"', cmd)
            self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
            Path(cmd[cmd.index("--output-last-message")+1]).write_text(
                json.dumps(dict(choices=choices, note="Hello")),encoding="utf-8")
            return SimpleNamespace(returncode=0)
        self.proc.side_effect = fake
        choices = ["timeline", "game", "verify"]
        options = list(choices)
        self.assertEqual(ws.recommend("test", options)["choices"], choices)
        choices[0] = "/api/versions"
        with self.assertRaises(WorkspaceError):
            ws.recommend("test", options)

    def test_already_signed_in_skips_login(self):
        self.proc.side_effect = None
        self.proc.return_value = SimpleNamespace(returncode=0, stdout=b"", stderr=b"Logged in using ChatGPT")
        self.assertTrue(self.submit("login",approved=True)["signedIn"])
        self.proc.assert_called_once()
        self.assertEqual(self.proc.call_args.args[0][1:], ["login","status"])

    def test_web_peer_cannot_request_stems(self):
        try:
            from peer_rtc import VideoPeer
        except ModuleNotFoundError as e:
            self.skipTest(str(e))
        pc = VideoPeer.__new__(VideoPeer)
        pc.library = SimpleNamespace(mobile=True,request_stems=Mock())
        pc.ice_servers = []
        pc.stopped = asyncio.Event()
        pc.channel = SimpleNamespace(readyState="open",send=Mock())
        pc.closed = False
        for op in ("stems","edit","launch","delete","upload"):
            asyncio.run(pc.respond(json.dumps(dict(op=op,project="legacy",key="track:one:wav"))))
            self.assertEqual(json.loads(pc.channel.send.call_args.args[0])["type"], "error")
        pc.library.request_stems.assert_not_called()

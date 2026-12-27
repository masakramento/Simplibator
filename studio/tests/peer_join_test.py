"""Offline portable dependency and remote phone pairing contracts."""
import asyncio
from email.message import Message
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import stat
import sys
from tempfile import TemporaryDirectory
from threading import Lock
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
from zipfile import ZipFile, ZipInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hub_videos
import peer_setup
from project_core import WorkspaceError


URL = "https://files.pythonhosted.org/packages/aa/bb/" + "c" * 60 + "/sample-1-py3-none-any.whl"
ORIGIN = "https://simplibator.com"
INVITATION = dict(ticket="t" * 43, code="001234", expiresIn=600, mailed=False)
PINNED = peer_setup.MANIFEST


def wheel(*entries):
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        for entry in entries:
            archive.writestr(entry, b"# inert fixture\n")
    return data.getvalue()


def response(data, url=URL, status=200):
    stream = BytesIO(data)
    stream.url, stream.status = url, status
    return stream


class PortableTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.runtime = self.root / "runtime"
        self.runtime.mkdir()
        self.dest = self.runtime / "studio-peer-packages"
        self.manifest = self.root / "studio" / "peer_wheels.json"
        self.manifest.parent.mkdir()
        self.opener = self.enterContext(patch.object(peer_setup.request, "build_opener"))
        self.open = self.opener.return_value.open
        self.child = self.enterContext(patch.object(peer_setup.subprocess, "run",
                                                   return_value=SimpleNamespace(returncode=0)))
        # Substitute only this module's platform view. Use the real path finder on inert files.
        self.system = SimpleNamespace(executable=str(self.runtime / "python.exe"), version_info=(3, 13))
        self.platform = SimpleNamespace(name="nt", path=os.path, environ={"STUDIO_PORTABLE": "1"})
        self.enterContext(patch.multiple(peer_setup, sys=self.system, os=self.platform,
                                         __file__=str(self.manifest.with_name("peer_setup.py")),
                                         MANIFEST=self.manifest, LOCK=Lock(), find_spec=lambda _: None))
        self.addCleanup(self.clear_cache)

    def clear_cache(self):
        for path in list(sys.path_importer_cache):
            if path.startswith(str(self.runtime)):
                sys.path_importer_cache.pop(path, None)

    def fixture(self, data, **changes):
        row = dict(name="sample", version="1", license="MIT", url=URL,
                   bytes=len(data), sha256=sha256(data).hexdigest()) | changes
        self.manifest.write_text(json.dumps([row]), encoding="utf-8")
        self.open.return_value = response(data)
        return row

    def test_pinned_manifest_is_unique_and_accepted_by_the_source_gate(self):
        packages = json.loads(PINNED.read_text(encoding="utf-8"))
        self.assertTrue(packages)
        self.assertEqual(len({p["name"].lower() for p in packages}), len(packages))
        self.open.side_effect = OSError("offline")
        for package in packages:
            with self.subTest(package=package["name"]):
                self.assertRegex(package["sha256"], r"^[0-9a-f]{64}$")
                self.assertRegex(package["url"],
                                 r"^https://files\.pythonhosted\.org/packages/[a-f0-9]{2}/[a-f0-9]{2}/"
                                 r"[a-f0-9]{60}/[a-zA-Z0-9._+-]+\.whl$")
                self.assertTrue(package["version"] and package["license"])
                with self.assertRaises(OSError):
                    peer_setup.fetch(package, self.root / "sample.whl")
        self.assertEqual(self.open.call_count, len(packages))

    def test_fresh_runtime_detects_all_packages_immediately_and_does_not_repeat(self):
        self.fixture(wheel(*(name + "/__init__.py" for name in peer_setup.NAMES)))
        self.assertFalse(peer_setup.ready())
        with patch.object(peer_setup, "validate_stage") as validate:
            self.assertEqual(peer_setup.prepare(), {"ok": True})
            validate.assert_called_once()
            self.assertEqual(validate.call_args.args[0].parents[1], self.runtime)
        self.assertTrue(peer_setup.ready())
        self.assertEqual({p.name for p in self.dest.iterdir()}, set(peer_setup.NAMES))
        self.assertEqual(list(self.runtime.iterdir()), [self.dest])
        self.assertEqual(peer_setup.prepare(), {"ok": True})
        self.open.assert_called_once_with(URL, timeout=16)
        self.assertEqual(self.opener.call_args.args[0].proxies, {})
        self.assertIn(peer_setup.Direct, self.opener.call_args.args)

    def test_incomplete_staging_fails_before_publication_and_permits_retry(self):
        self.fixture(wheel("aiohttp/__init__.py"))
        with patch.object(peer_setup, "validate_stage", side_effect=ValueError("incomplete")), \
                self.assertRaises(WorkspaceError) as caught:
            peer_setup.prepare()
        self.assertEqual(caught.exception.status, 503)
        self.assertEqual(list(self.runtime.iterdir()), [])
        self.assertFalse(peer_setup.LOCK.locked())
        self.fixture(wheel(*(name + "/__init__.py" for name in peer_setup.NAMES)))
        self.assertEqual(peer_setup.prepare(), {"ok": True})
        self.child.assert_called_once()
        args = self.child.call_args.args[0]
        self.assertEqual(args[:4], [self.system.executable, "-I", "-B", "-c"])
        self.assertIn("RTCIceTransportPolicy", args[4])
        self.assertEqual(Path(args[-1]).parents[1], self.runtime)

    def test_wrong_runtime_concurrent_install_and_existing_folder_do_not_fetch(self):
        for obj, key, value in ((self.platform, "environ", {}), (self.platform, "name", "posix"),
                                (self.system, "version_info", (3, 12))):
            with self.subTest(key=key), patch.object(obj, key, value), self.assertRaises(WorkspaceError):
                peer_setup.prepare()
        with peer_setup.LOCK, self.assertRaises(WorkspaceError) as caught:
            peer_setup.prepare()
        self.assertEqual(caught.exception.code, "busy")
        self.dest.mkdir()
        marker = self.dest / "preserve"
        marker.write_bytes(b"untouched")
        with self.assertRaises(WorkspaceError):
            peer_setup.prepare()
        self.assertEqual(marker.read_bytes(), b"untouched")
        self.open.assert_not_called()

    def test_reject_invalid_sources_sizes_and_redirects_before_reading(self):
        row = self.fixture(b"sample")
        for url in (URL.replace("https:", "http:"), URL.replace(".org/", ".org.example/"),
                    URL.replace(".org/", ".org@evil.invalid/"), URL + "?extra=1",
                    URL.replace("aa/bb/", "../"), URL[:-3] + "zip", "file:///sample.whl"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                peer_setup.fetch(row | {"url": url}, self.root / "bad.whl")
        for size in (0, -1, 64 * 1024**2 + 1):
            with self.assertRaises(ValueError):
                peer_setup.fetch(row | {"bytes": size}, self.root / "bad.whl")
        with self.assertRaises(ValueError):
            peer_setup.Direct().redirect_request(None, None, 301, "", {}, URL)
        self.open.assert_not_called()
        self.assertFalse((self.root / "bad.whl").exists())

    def test_digest_length_status_and_corrupt_archive_never_publish_staging_data(self):
        data = wheel("stub/__init__.py")
        for reply in (response(data[:-1]), response(data + b"x"), response(b"x" * len(data)),
                      response(data, status=302), response(data, url=URL + ".other"), OSError("offline")):
            self.fixture(data)
            self.open.side_effect = [reply]
            with self.assertRaises(WorkspaceError) as caught:
                peer_setup.prepare()
            self.assertEqual((caught.exception.status, caught.exception.code), (503, "packages"))
            self.assertFalse(peer_setup.LOCK.locked())
            self.assertEqual(list(self.runtime.iterdir()), [])
        self.open.side_effect = None
        self.fixture(b"not a zip file")
        with self.assertRaises(WorkspaceError):
            peer_setup.prepare()
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_unpack_rejects_traversal_links_startup_hooks_and_overwrites(self):
        self.dest.mkdir()
        symbolic = ZipInfo("module/link")
        symbolic.create_system = 3
        symbolic.external_attr = (stat.S_IFLNK | 0o777) << 16
        for entry in ("../escape", "a/../../escape", "/absolute", "C:/bad", "file:stream",
                      "bad./module.py", "end /module.py", "hook.PTH", symbolic):
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                peer_setup.unpack(BytesIO(wheel(entry)), self.dest)
        self.assertFalse((self.runtime / "escape").exists())
        self.assertEqual(list(self.dest.iterdir()), [])
        prior = self.dest / "preserve"
        prior.write_bytes(b"original")
        with self.assertRaises(FileExistsError):
            peer_setup.unpack(BytesIO(wheel("preserve")), self.dest)
        self.assertEqual(prior.read_bytes(), b"original")

    def test_later_unsafe_wheel_entry_discards_already_extracted_files(self):
        self.fixture(wheel("parent/__init__.py", "../../escape"))
        with self.assertRaises(WorkspaceError):
            peer_setup.prepare()
        self.assertEqual(list(self.runtime.iterdir()), [])
        self.assertFalse(peer_setup.LOCK.locked())


class JoinTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        ws = SimpleNamespace(root=self.root, list=lambda: [SimpleNamespace(id="a" * 32)])
        self.handler = SimpleNamespace(project=SimpleNamespace(id="legacy"), headers=Message(),
                                       server=SimpleNamespace(workspaces=ws, recovery=False))
        self.handler.headers["Host"] = "127.0.0.1:8191"
        self.handler.headers["Origin"] = "http://127.0.0.1:8191"
        self.hub = hub_videos.HubVideos()
        self.start = self.enterContext(patch.object(hub_videos.DesktopLink, "start"))
        self.enterContext(patch.object(peer_setup, "ready", return_value=False))
        self.body = dict(remote=True, mobile=True, confirm=True, projects=["a" * 32],
                         account="owner", code="x" * 32)

    def call(self, action, **payload):
        return self.hub.handle(self.handler, action, payload)

    @patch.object(peer_setup, "prepare", return_value={"ok": True})
    def test_prepare_requires_local_admin_origin_and_strict_consent(self, prepare):
        self.assertTrue(self.call("status")["needsPackages"])
        for body in ({}, {"confirm": 1}, {"confirm": False}, {"confirm": True, "url": URL}):
            with self.assertRaises(WorkspaceError):
                self.call("prepare", **body)
        for obj, field, value in ((self.handler.server, "recovery", True), (self.handler.project, "id", "a" * 32)):
            with patch.object(obj, field, value), self.assertRaises(WorkspaceError):
                self.call("prepare", confirm=True)
        self.handler.headers.replace_header("Origin", ORIGIN)
        with self.assertRaises(WorkspaceError):
            self.call("prepare", confirm=True)
        self.handler.headers.replace_header("Origin", "http://127.0.0.1:8191")
        prepare.assert_not_called()
        self.assertEqual(self.call("prepare", confirm=True), {"ok": True})
        prepare.assert_called_once_with()

    def test_remote_requires_owner_mobile_and_project_consent_and_pins_both_hosts(self):
        for change in (dict(account="other"), dict(remote=1), dict(mobile=False), dict(confirm=1),
                       dict(projects=["b" * 32]), dict(code="a" * 31)):
            with self.assertRaises(WorkspaceError):
                self.call("connect", **(self.body | change))
        self.start.assert_not_called()
        with patch.dict(os.environ, STUDIO_HUB_TURN_HOST="other.example"):
            result = self.call("connect", **self.body)
        self.start.assert_called_once_with(self.body["code"])
        self.assertTrue(result["remote"] and result["mobile"])
        self.assertEqual(result["origin"], ORIGIN)
        self.assertEqual(self.hub.link.relay_host, "turn.simplibator.com")
        self.assertEqual(result["projects"], self.body["projects"])
        self.assertNotIn(self.body["code"], json.dumps(result))

    def test_phone_decision_requires_local_origin_and_live_link(self):
        state = self.call("connect", **self.body)
        gate = self.hub.link.trust
        request = gate.begin("01"*32,"02"*32)
        args = dict(id=state["id"],request=request,code="")
        self.handler.headers.replace_header("Origin", "https://example.invalid")
        with self.assertRaises(WorkspaceError):
            self.call("authorize-phone", **args)
        self.handler.headers.replace_header("Origin", "http://127.0.0.1:8191")
        with self.assertRaises(WorkspaceError):
            self.call("authorize-phone", **(args | {"id":"old"}))
        self.assertTrue(gate.waiting(request))
        with self.assertRaises(WorkspaceError):
            self.call("authorize-phone", **args)
        self.assertFalse(gate.waiting(request))

    def test_invite_requires_current_remote_link_and_fresh_consent(self):
        with self.assertRaises(WorkspaceError):
            self.call("invite", id="old", confirm=True)
        link = self.call("connect", **self.body)
        body = dict(id=link["id"], confirm=True)
        with patch.object(self.hub.link, "issue_phone") as issue:
            for change in (dict(id="old"), dict(confirm=1), dict(confirm=False), dict(extra=True)):
                with self.assertRaises(WorkspaceError):
                    self.call("invite", **(body | change))
            with patch.object(self.hub.link, "remote", False), self.assertRaises(WorkspaceError):
                self.call("invite", **body)
            issue.assert_not_called()
        with self.assertRaises(WorkspaceError) as caught:
            self.call("invite", **body)
        self.assertEqual(caught.exception.code, "offline")

    def test_remote_claim_invite_and_unlink_use_one_authenticated_session(self):
        result = self.call("connect", **self.body)
        link = self.hub.link
        client = Mock()
        session = AsyncMock()
        session.__aenter__.return_value = client
        trace = SimpleNamespace(on_request_redirect=[])
        http = SimpleNamespace(ClientSession=Mock(return_value=session), TraceConfig=lambda: trace,
                               ClientTimeout=SimpleNamespace, ClientError=OSError, WSServerHandshakeError=EOFError)
        client.ws_connect.return_value = AsyncMock()
        base = ORIGIN + "/v1/personal/"
        credential = "d" * 43

        def post(url, **kwargs):
            payload = {"credential": credential} if url == base + "claim" else INVITATION
            context = AsyncMock()
            context.__aenter__.return_value = SimpleNamespace(
                status=200, content_length=128, json=AsyncMock(return_value=payload))
            return context

        async def serve(*args):
            try:
                oversized = SimpleNamespace(status=200, content_length=1025, json=AsyncMock())
                denied = AsyncMock()
                denied.__aenter__.return_value = oversized
                with patch.object(client, "post", return_value=denied), self.assertRaises(WorkspaceError):
                    await asyncio.to_thread(self.call, "invite", id=result["id"], confirm=True)
                oversized.json.assert_not_awaited()
                reply = await asyncio.to_thread(self.call, "invite", id=result["id"], confirm=True)
                self.assertEqual(reply, dict(url=ORIGIN + "/#phone=" + INVITATION["ticket"],
                                             code="001234", expiresIn=600, mailed=False))
                status = json.dumps(self.call("status"))
                for value in (INVITATION["ticket"], INVITATION["code"], credential):
                    self.assertNotIn(value, status)
                with self.assertRaises(ValueError):
                    await trace.on_request_redirect[0]()
            finally:
                link.stopped.set()

        client.post.side_effect = post
        with patch.object(link, "_serve", side_effect=serve):
            asyncio.run(link._run(http, None, self.body["code"]))
        self.assertIsNone(link._invite)
        self.assertFalse(http.ClientSession.call_args.kwargs["trust_env"])
        self.assertEqual(http.ClientSession.call_args.kwargs["headers"], {"Origin": ORIGIN})
        self.assertEqual(client.ws_connect.call_args.args, (base + "desktop",))
        calls = client.post.call_args_list
        self.assertEqual([x.args[0] for x in calls], [base + x for x in ("claim", "invite", "unlink")])
        self.assertEqual(calls[0].kwargs["json"], dict(account="owner", mobile=True, code=self.body["code"]))
        for call in calls:
            self.assertFalse(call.kwargs["allow_redirects"])
        for call in calls[1:]:
            self.assertEqual(call.kwargs["json"], {})
            self.assertEqual(call.kwargs["headers"], {"Authorization": "Bearer " + credential})

    def test_invite_rejects_malformed_or_superseded_replies(self):
        link = hub_videos.DesktopLink(ORIGIN, None, "owner", mobile=True)
        link.state = "online"

        async def exercise():
            async def stale():
                link._invite = None
                return INVITATION

            for change in (dict(ticket="t" * 42), dict(code="xxxxx1"), dict(code=123456), dict(mailed=1),
                           dict(expiresIn=601), dict(url="https://other.invalid"), None):
                callback = stale if change is None else AsyncMock(return_value=INVITATION | change)
                link._invite = (asyncio.get_running_loop(), callback)
                with self.subTest(change=change), self.assertRaises(WorkspaceError) as caught:
                    await asyncio.to_thread(link.issue_phone)
                self.assertEqual((caught.exception.code, caught.exception.status), ("invite", 503))

        asyncio.run(exercise())


if __name__ == "__main__":
    unittest.main()

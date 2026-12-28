"""Public Studio opt-in and project boundary checks with no Hub implementation."""

import asyncio
from email.message import Message
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from hub_videos import DesktopLink, HubVideos
from peer_library import PeerLibrary
from project_core import MediaService, WorkspaceError
from project_storage import LocalWorkspaces, ProjectMedia
from store import Store


class PersonalTests(unittest.TestCase):
    def test_explicit_peer_configuration_does_not_change_default(self):
        from peer_rtc import VideoPeer
        server = object()
        with patch("peer_rtc.RTCPeerConnection") as constructor:
            VideoPeer(None, None, ice_servers=(server,))
            VideoPeer(None, None)
            self.assertEqual([call.args[0].iceServers for call in constructor.call_args_list],
                             [[server], []])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        ws = LocalWorkspaces(Store(root / "legacy", root, seed_examples=False), root / "projects", root)
        self.ws = ws
        self.film = ws.create("Film A", "film")
        self.other = ws.create("Other", "game")
        self.hub = HubVideos()
        self.handler = SimpleNamespace(headers=Message(), project=ws.default,
                                       server=SimpleNamespace(workspaces=ws, recovery=False))
        self.handler.headers["Host"] = "127.0.0.1:8190"
        self.handler.headers["Origin"] = "http://127.0.0.1:8190"
        self.request = dict(projects=[self.film.id], confirm=True, account="test", code="x"*32)

    def test_current_exclusions_override_a_previously_selected_library(self):
        library = PeerLibrary(self.ws, (self.film.id, self.other.id))
        self.assertEqual(library._catalog(self.film.id)[0].id, self.film.id)
        new = self.ws.create("New", "film")
        with self.assertRaises(WorkspaceError):
            library._catalog(new.id)
        path = self.ws.root / ".hub-private-projects"
        path.write_text(self.film.id, encoding="ascii")
        with self.assertRaises(WorkspaceError):
            library._catalog(self.film.id)
        self.assertEqual(library._catalog(self.other.id)[0].id, self.other.id)
        with self.assertRaises(WorkspaceError):
            self.hub.handle(self.handler, "connect", self.request)
        path.write_text("invalid", encoding="ascii")
        with self.assertRaises(WorkspaceError):
            library._catalog(self.other.id)

    def test_require_local_admin_scope_and_exact_origin(self):
        def denied():
            with self.assertRaises(WorkspaceError):
                self.hub.handle(self.handler, "status", {})
        self.handler.server.recovery = True
        denied()
        self.handler.server.recovery = False
        self.handler.project = self.other
        denied()
        self.handler.project = self.ws.default
        del self.handler.headers["Origin"]
        denied()
        self.handler.headers["Origin"] = "http://127.0.0.1:8211"
        denied()

    def test_selection_and_revocation(self):
        with patch("hub_videos.DesktopLink.start") as start:
            for change in (dict(confirm=False), dict(projects=[]), dict(projects=["unknown"]),
                           dict(code=""), dict(account="x/y")):
                with self.assertRaises(WorkspaceError):
                    self.hub.handle(self.handler, "connect", self.request | change)
            start.assert_not_called()
            state = self.hub.handle(self.handler, "connect", self.request)
            self.assertNotIn("code", state)
            link = self.hub.link
            self.assertEqual(link.library.projects, (self.film.id,))
            with self.assertRaises(WorkspaceError):
                self.hub.handle(self.handler, "disconnect", {"id":"stale"})
            self.assertFalse(link.stopped.is_set())
            self.hub.handle(self.handler, "disconnect", {"id":state["id"]})
            self.assertTrue(link.stopped.is_set())

    def test_mobile_requires_explicit_boolean_and_local_pin_before_claim(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with patch("hub_videos.DesktopLink.start") as start, patch.dict(os.environ, LOCALAPPDATA=str(root)):
            os.environ.pop("STUDIO_HUB_TURN_HOST", None)
            for value in (True, 1, None, "true", {}):
                with self.assertRaises(WorkspaceError):
                    self.hub.handle(self.handler, "connect", self.request | {"mobile": value})
            for host in ("", "127.0.0.1", "relay.example:443", "bad.example/a", "a.example\nb.example"):
                with patch.dict(os.environ, STUDIO_HUB_TURN_HOST=host), self.assertRaises(WorkspaceError):
                    self.hub.handle(self.handler, "connect", self.request | {"mobile": True})
            start.assert_not_called()
            pin = root / "SimplyHub" / "mobile-turn-host.txt"
            pin.parent.mkdir()
            pin.write_text("relay.example\n", encoding="ascii")
            state = self.hub.handle(self.handler, "connect", self.request | {"mobile": True})
            self.assertTrue(state["mobile"])
            self.assertNotIn("relay.example", json.dumps(state))
            self.assertEqual(self.hub.link.relay_host, "relay.example")
            self.assertEqual(self.hub.link.library.projects, (self.film.id,))
            self.hub.handle(self.handler, "disconnect", {"id": state["id"]})
            self.assertFalse(self.hub.handle(self.handler, "connect", self.request)["mobile"])

    def test_future_revisions_but_no_other_project_or_path(self):
        library = PeerLibrary(self.ws, (self.film.id,))
        self.assertEqual(library.list(), [])
        data = b"\0\0\0\x18ftypisom" + b"A"*200
        service = MediaService(ProjectMedia(self.ws.open(self.film.id)[1]))
        imported = service.import_file(BytesIO(data), len(data), "Film A.mp4")
        item, = library.list()
        self.assertNotIn("url", item)
        self.assertFalse(any("path" in key.lower() for key in item))
        for project, key in [(self.other.id,item["key"]), (self.film.id,"../../file.mp4"), ("legacy",item["key"])]:
            with self.assertRaises(WorkspaceError):
                library.video(project,key)
        service.edit(imported["id"], dict(expectedRevision=imported["revision"], name="Revised", notes="private"))
        with self.assertRaises(WorkspaceError):
            library.video(self.film.id,item["key"])
        updated, = library.list()
        self.assertNotIn("notes", updated)
        video, stream = library.video(self.film.id, updated["key"])
        with stream:
            self.assertEqual(stream.read(), data)
        self.assertEqual(video.title, "Revised.mp4")


class MobileIceTests(unittest.TestCase):
    def run_link(self, mobile, *, invalid=False, remote_relay=False):
        import peer_rtc  # Add the optional peer packages to the embedded interpreter.
        import aiohttp
        from aiortc.rtcicetransport import connection_kwargs

        origin = "http://127.0.0.1:8211"
        base = origin + "/v1/personal/"
        with patch.dict(os.environ, STUDIO_HUB_TURN_HOST="relay.example"):
            link = DesktopLink(origin, None, "sample", mobile=mobile)
        ws = AsyncMock()
        client = Mock()
        client.ws_connect.return_value = AsyncMock()
        client.ws_connect.return_value.__aenter__.return_value = ws
        count = 0

        def post(url, **kwargs):
            nonlocal count
            self.assertFalse(kwargs["allow_redirects"])
            payload = {}
            if url == base + "claim":
                expected = {"account": "sample", "code": "x"*32}
                if mobile:
                    expected["mobile"] = True
                self.assertEqual(kwargs["json"], expected)
                payload["credential"] = "D" * 43
            else:
                self.assertIn(url, (base + "unlink", base + "ice"))
                self.assertEqual(kwargs["headers"], {"Authorization": "Bearer " + "D" * 43})
                self.assertEqual(kwargs["json"], {})
                if url == base + "ice":
                    count += 1
                    payload = {"iceServers": [
                        {"urls": "stun:relay.example:3478"},
                        {"urls": ["turn:relay.example:3478?transport=udp", "turn:relay.example:3478?transport=tcp",
                                  "turns:relay.example:5349?transport=tcp" if not invalid
                                  else "turns:other.example:5349?transport=tcp"],
                         "username": "u" + str(count), "credential": "mock-" + str(count)},
                    ]}
            response = AsyncMock()
            response.__aenter__.return_value = SimpleNamespace(status=200, content_length=512,
                                                               json=AsyncMock(return_value=payload))
            return response

        client.post.side_effect = post
        peer = Mock(spec=peer_rtc.VideoPeer)
        peer.return_value = AsyncMock()
        peer.return_value.answer.return_value = "answer"
        sdp = "a=candidate:1 1 UDP 1 192.0.2.1 1111 typ " + ("relay" if remote_relay else "host")
        offer = SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data=json.dumps({"type": "offer", "sdp": sdp}))

        async def receive(**kwargs):
            if ws.receive.await_count <= 2:
                return offer
            link.stopped.set()
            return SimpleNamespace(type=aiohttp.WSMsgType.CLOSE)

        ws.receive.side_effect = receive
        if remote_relay and not mobile:
            client.ws_connect.return_value.__aexit__.side_effect = lambda *args: link.stopped.set()
        with patch.object(aiohttp, "ClientSession", return_value=AsyncMock()) as session:
            session.return_value.__aenter__.return_value = client
            asyncio.run(link._run(aiohttp, peer, "x"*32))
        self.assertEqual(session.call_args.kwargs["headers"], {"Origin": origin})
        self.assertFalse(session.call_args.kwargs["trust_env"])
        self.assertEqual(client.post.call_args.args[0], base + "unlink")
        if invalid or (not mobile and remote_relay):
            peer.assert_not_called()
            self.assertEqual(count, int(mobile))
            if invalid:
                self.assertEqual(link.state, "relay")
            return
        self.assertEqual(count, 2 if mobile else 0)
        self.assertEqual(peer.call_count, 2)
        for i, call in enumerate(peer.call_args_list, 1):
            if not mobile:
                self.assertEqual(call.kwargs, {})
                continue
            options = connection_kwargs(call.kwargs["ice_servers"])
            self.assertEqual(options["stun_server"], ("relay.example", 3478))
            self.assertEqual(options["turn_server"], ("relay.example", 5349))
            self.assertTrue(options["turn_ssl"])
            self.assertEqual(options["turn_transport"], "tcp")
            self.assertEqual(options["turn_password"], "mock-" + str(i))

    def test_refresh_mobile_credentials_per_offer_and_use_tls(self):
        self.run_link(True, remote_relay=True)

    def test_reject_unpinned_mobile_endpoint(self):
        self.run_link(True, invalid=True)

    def test_never_request_credentials_for_local_only_links(self):
        self.run_link(False)
        self.run_link(False, remote_relay=True)


if __name__ == "__main__":
    unittest.main()

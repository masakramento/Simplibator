"""Synthetic phone access, preview isolation and mobile transport tests."""
import asyncio
from email.message import Message
from io import BytesIO
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bridges
from hub_videos import HubVideos
from peer_media import MediaLibrary
from peer_previews import PreviewStore
from peer_rtc import VideoPeer, relay_sdp
from project_core import MediaService, WorkspaceError
from project_storage import LocalWorkspaces, ProjectMedia
from store import Store


class MediaTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ws = LocalWorkspaces(Store(self.root / "legacy", self.root, seed_examples=False),
                                  self.root / "spaces", self.root)
        self.a = self.ws.create("Project A", "film").id
        self.b = self.ws.create("Project B", "film").id
        self.hub = HubVideos()
        self.req = SimpleNamespace(headers=Message(), project=self.ws.default,
                                    server=SimpleNamespace(workspaces=self.ws, recovery=False))
        self.req.headers["Host"] = "127.0.0.1:8190"
        self.req.headers["Origin"] = "http://127.0.0.1:8190"

    def add(self, project, data):
        service = MediaService(ProjectMedia(self.ws.open(project)[1]))
        service.import_file(BytesIO(data), len(data), "Sample.mp4")

    def call(self, action, **opts):
        return self.hub.handle(self.req, action, opts)

    def test_preview_policy_and_raw_alias_never_download(self):
        data = b"\0\0\0\x18ftypisom" + b"source"*200
        sample = b"\0\0\0\x18ftypisom" + b"trailer"*10
        self.add(self.a, data)
        self.add(self.b, data)
        original, = self.call("choices", project=self.a)["items"]
        duplicate, = self.call("choices", project=self.b)["items"]
        body = dict(project=self.a, key=original["key"])
        with self.assertRaises(WorkspaceError):
            self.call("protect", **body)
        lib = MediaLibrary(self.ws, (self.a, self.b), self.hub.previews)
        self.assertEqual(len(lib.list()), 2)
        with patch("peer_previews.render_preview", return_value=sample):
            self.call("protect", **body, confirm=True)
        self.assertEqual(lib.epoch, 1)
        item, = lib.list()
        self.assertEqual((item["access"], item["category"]), ("preview", "workflow"))
        self.assertNotIn(original["key"], json.dumps(item))
        for pid, key in [(self.a, original["key"]), (self.a, item["key"]), (self.b, duplicate["key"])]:
            with self.assertRaises(WorkspaceError):
                lib.video(pid, key)
        with self.assertRaises(WorkspaceError):
            lib.preview(self.b, item["key"])
        with self.assertRaises(WorkspaceError):
            lib.preview(self.a, original["key"])
        _, stream = lib.preview(self.a, item["key"])
        with stream:
            self.assertEqual(stream.read(), sample)
        after = MediaLibrary(self.ws, (self.a,), PreviewStore(self.ws), mobile=False)
        self.assertEqual(after.list(), [])
        with self.assertRaises(WorkspaceError):
            after.video(self.a, original["key"])
        with self.assertRaises(WorkspaceError):
            self.call("restore", **body, confirm=False)
        self.call("restore", **body, confirm=True)
        self.assertEqual(len(lib.list()), 2)
        with self.assertRaises(WorkspaceError):
            lib.preview(self.a, item["key"])

    def test_lost_policy_or_failed_conversion_never_restores_downloads(self):
        self.add(self.a, b"\0\0\0\x18ftypisom" + b"source"*200)
        item, = self.call("choices", project=self.a)["items"]
        with patch("peer_previews.render_preview", side_effect=OSError), self.assertRaises(OSError):
            self.call("protect", project=self.a, key=item["key"], confirm=True)
        library = MediaLibrary(self.ws, (self.a,), PreviewStore(self.ws))
        with self.assertRaises(WorkspaceError):
            library.video(self.a, item["key"])
        library.previews.path.unlink()
        for lost in (True, False):
            if not lost:
                library.previews.path.touch()
            fresh = PreviewStore(self.ws)
            with self.assertRaises(WorkspaceError):
                fresh.rules()
            with self.assertRaises(WorkspaceError):
                fresh.restore(self.a, item["key"])

    def test_protected_digest_applies_to_extra_media(self):
        previews = Mock()
        previews.rules.return_value = ({}, {"a"*64})
        library = MediaLibrary(self.ws, (self.a,), previews, tracks=True)
        data = BytesIO(b"sample")
        with patch("peer_media.extra_rows", return_value=[dict(key="track:one:wav")]), \
                patch("peer_media.extra_snapshot", return_value=(SimpleNamespace(digest="a"*64), data)), \
                self.assertRaises(WorkspaceError):
            library.video(self.a, "track:one:wav")
        self.assertTrue(data.closed)

    def test_transcode_is_local_only(self):
        encoder = bridges.executable("FFmpeg", "ffmpeg.exe") or shutil.which("ffmpeg")
        if not encoder:
            self.skipTest("Desktop FFmpeg unavailable")
        movie = self.root / "fixture.mp4"
        subprocess.run([encoder, "-v", "error", "-f", "lavfi", "-i", "color=s=1280x720:d=0.4",
                        "-c:v", "libx264", "-metadata", "title=private-marker", str(movie)], check=True)
        source = movie.read_bytes()
        self.add(self.a, source)
        item, = self.call("choices", project=self.a)["items"]
        self.call("protect", project=self.a, key=item["key"], confirm=True)
        library = MediaLibrary(self.ws, (self.a,), self.hub.previews)
        row, = library.list()
        with patch("subprocess.run", side_effect=AssertionError("Remote command")):
            video, stream = library.preview(self.a, row["key"])
        with stream:
            data = stream.read()
        self.assertNotEqual(data, source)
        self.assertNotIn(b"private-marker", data)
        self.assertEqual(data[4:8], b"ftyp")
        self.assertEqual(video.size, len(data))

    def test_stems_are_requests_only_and_scoped(self):
        lib = MediaLibrary(self.ws, (self.a,), PreviewStore(self.ws), tracks=True)
        row = dict(key="track:one:wav", name="Mix", stems=True)
        with patch("peer_media.extra_rows", return_value=[row]):
            for project, key in [(self.b, row["key"]), (self.a, "track:stale"), (self.a, "file:bad")]:
                with self.assertRaises(WorkspaceError):
                    lib.request_stems(project, key)
            for _ in range(2):
                lib.request_stems(self.a, row["key"])
            self.assertEqual(len(lib.requests()), 1)
            lib.acknowledge(self.a, row["key"])
            self.assertFalse(lib.requests())
            lib = MediaLibrary(self.ws, (self.a,), PreviewStore(self.ws))
            with self.assertRaises(WorkspaceError):
                lib.request_stems(self.a, row["key"])

    def test_pc_exclusions_apply_to_new_links_and_workflow_controls(self):
        (self.ws.root / ".hub-private-projects").write_text(self.b + "\n", encoding="ascii")
        self.assertEqual(self.call("status")["excluded"], [self.b])
        with self.assertRaises(WorkspaceError):
            self.call("choices", project=self.b)
        with patch("hub_videos.DesktopLink.start") as start, self.assertRaises(WorkspaceError):
            self.call("connect", projects=[self.a, self.b], confirm=True, account="owner", code="x"*32)
        start.assert_not_called()
        (self.ws.root / ".hub-private-projects").write_text("?", encoding="ascii")
        with self.assertRaises(WorkspaceError):
            self.call("connect", projects=[self.a], confirm=True, account="owner", code="x"*32)

    def test_no_extra_scopes_implied(self):
        request = dict(projects=[self.a], confirm=True, account="owner", code="x"*32)
        with patch("hub_videos.DesktopLink.start"):
            for extra in (dict(tracks=True), dict(games=True), dict(games=1), dict(tracks="yes")):
                with self.assertRaises(WorkspaceError):
                    self.call("connect", **request, **extra)
            active = self.call("connect", **request)
            self.assertFalse(active["games"] or active["tracks"])
            self.assertEqual(active["requests"], [])

    def test_data_channel_has_no_path_or_control_route(self):
        peer = object.__new__(VideoPeer)
        peer.library = Mock()
        peer.channel = Mock(readyState="open", bufferedAmount=0)
        peer.closed, peer.stopped = False, Event()
        for op, key in [("run", "video:1"), ("get", "../../secret"), ("get", "preview:x"),
                        ("preview", "video:x"), ("write", "video:x")]:
            asyncio.run(peer.respond(json.dumps(dict(op=op, project=self.a, key=key))))
            self.assertEqual(json.loads(peer.channel.send.call_args.args[0])["type"], "error")
        self.assertFalse(peer.library.method_calls)

    def test_relay_policy(self):
        safe = "a=candidate:1 1 UDP 42 1.1.1.1 50000 typ relay raddr 10.1.2.3 rport 1234"
        self.assertNotIn("10.1.2.3", relay_sdp(safe, "1.1.1.1"))
        for bad in [safe.replace("1.1.1.1", "127.0.0.1"), safe.replace("50000", "80"),
                    safe.replace("relay", "host"), safe.replace("UDP", "TCP"), ""]:
            with self.assertRaises(ValueError):
                relay_sdp(bad, "1.1.1.1")


if __name__ == "__main__":
    unittest.main()

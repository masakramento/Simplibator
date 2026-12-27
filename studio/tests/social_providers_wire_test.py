"""Exercise production HTTP framing over a test-only loopback socket."""

import hashlib
import http.client
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from social_providers import ProviderError, step
from social_providers_http import HTTPS, require


class Peer(BaseHTTPRequestHandler):
    def dispatch(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length else b""
        self.server.received.append(
            (self.command, self.path, self.headers, hashlib.sha256(body).hexdigest(), len(body))
        )
        status, headers, data = self.server.replies.pop(0)
        if status == "disconnect":
            self.close_connection = True
            return
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        raw = json.dumps(data).encode() if data is not None else b""
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    do_GET = do_POST = do_PUT = dispatch

    def log_message(self, *_):
        pass


class WireTests(TestCase):
    def setUp(self):
        self.peer = ThreadingHTTPServer(("127.0.0.1", 0), Peer)
        self.peer.received, self.peer.replies = [], []
        thread = threading.Thread(target=self.peer.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(self.peer.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.peer.shutdown)
        self.hosts = []

        def connect(host, *, timeout):
            self.hosts.append(host)
            self.assertEqual(host, "www.googleapis.com")
            return http.client.HTTPConnection("127.0.0.1", self.peer.server_port, timeout=timeout)

        # The redirect-free production HTTP transport still constructs and validates every official URL.
        # Only socket construction is replaced. Each physical connection terminates on this test's port.
        patcher = patch("social_providers_http.http.client.HTTPSConnection", side_effect=connect)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_real_socket_disconnect_after_last_byte_then_query_and_ack_existing_id(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture.mp4"
            path.write_bytes(b"\x00\x00\x00\x18ftypisom" + bytes(range(256)) * 4096)
            expected = hashlib.sha256(path.read_bytes()).hexdigest()
            metadata = {
                "title": "Wire test",
                "description": "",
                "visibility": "private",
                "madeForKids": False,
                "durationSeconds": 3,
            }
            session = (
                "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&upload_id=synthetic"
            )
            self.peer.replies = [
                (200, {}, {"items": [{"id": "UCtest"}]}),
                (200, {"Location": session}, None),
                ("disconnect", {}, None),
                (201, {}, {"id": "wire-video"}),
                (
                    200,
                    {},
                    {
                        "items": [
                            {
                                "id": "wire-video",
                                "snippet": {"channelId": "UCtest"},
                                "status": {"uploadStatus": "processed", "privacyStatus": "private"},
                            }
                        ]
                    },
                ),
            ]
            journal = Path(tmp) / "state.json"

            def checkpoint(state):
                journal.write_text(json.dumps(state), "utf-8")

            for i in range(4):
                persisted = json.loads(journal.read_text("utf-8")) if i else {}
                result = step("youtube", "UCtest", "synthetic-auth", path, metadata, persisted, checkpoint)
            self.assertEqual(result["status"], "published")
            self.assertEqual(result["remoteId"], "wire-video")
            self.assertFalse(self.peer.replies)
            self.assertEqual([m for m, *_ in self.peer.received], ["GET", "POST", "PUT", "PUT", "GET"])
            send, probe = self.peer.received[2:4]
            self.assertEqual((send[3], send[4]), (expected, path.stat().st_size))
            self.assertEqual(int(send[2]["Content-Length"]), send[4])
            self.assertIsNone(send[2].get("Transfer-Encoding"))
            self.assertEqual(probe[2]["Content-Range"], "bytes */" + str(path.stat().st_size))
            self.assertEqual(probe[4], 0)
            self.assertNotIn("upload_id", journal.read_text("utf-8"))

    def test_wire_redirect_cannot_forward_a_bearer_or_any_bytes(self):
        self.peer.replies = [(302, {"Location": "https://elsewhere.invalid/receive"}, None)]
        response = HTTPS().request(
            "GET", "https://www.googleapis.com/youtube/v3/channels", {"Authorization": "Bearer synthetic-auth"}
        )
        with self.assertRaises(ProviderError):
            require(response, 200)
        self.assertEqual(len(self.peer.received), 1)
        self.assertEqual(self.hosts, ["www.googleapis.com"])


if __name__ == "__main__":
    main()

"""Disposable desktop API, real TLS, no production data, LAN or inference needed."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from http.client import HTTPConnection, HTTPSConnection
from io import BytesIO
from ipaddress import IPv4Network
import json
import os
from pathlib import Path
import socket
import ssl
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from phone_delivery import offer
import phone_https
import server
from phone_routes import PhoneDownloads
from phone_session import PhoneSession
from project_core import MediaService
from project_storage import LocalWorkspaces, ProjectMedia
from social_queue import capture_export
from social_sources import source_file
from store import Store

MP4 = b"\0\0\0\x18ftypisom" + b"test" * 170_000
WEBM = b"\x1a\x45\xdf\xa3" + b"test" * 30


class PairingTests(unittest.TestCase):
    def test_only_one_browser_can_claim_the_code(self):
        session = PhoneSession("scope", [])
        pin = session.status()["pin"]
        with ThreadPoolExecutor(4) as threads:
            results = list(threads.map(lambda _: session.pair(pin, "a"), range(10)))
        tokens = [x for x in results if x]
        self.assertEqual(len(tokens), 1)
        self.assertIsNone(session.status()["pin"])
        self.assertFalse(session.accepts(tokens[0], "b"))
        self.assertTrue(session.accepts(tokens[0], "a"))
        session.revoke()
        self.assertFalse(session.accepts(tokens[0], "a"))

    def test_real_interface_filter(self):
        for host, network in phone_https.interfaces().items():
            self.assertTrue(any(network.subnet_of(block) for block in phone_https.LAN))
            self.assertNotIn(host, ("0.0.0.0", "127.0.0.1"))

    def test_invalid_ranges(self):
        for value in ("bytes=4-1", "bytes=-0", "bytes=-", "bytes=0-1,4-5", "bytes=" + "3" * 5000 + "-"):
            self.assertIsNone(phone_https.byte_range(value, 50))


class QuietHandler(server.Handler):
    def log_message(self, *args):
        pass


class TransferTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        ws = LocalWorkspaces(Store(root / "legacy", root, seed_examples=False), root / "projects", root)
        self.film, self.game = ws.create("Film A", "film"), ws.create("Game B", "game")
        _, self.store = ws.open(self.film.id)
        media = MediaService(ProjectMedia(self.store))
        self.video = media.import_file(BytesIO(MP4), len(MP4), "Тест.mp4")
        media.import_file(BytesIO(WEBM), len(WEBM), "Unselected.webm")
        self.key = "import:" + self.video["revision"]
        self.path = source_file(self.store, self.video["url"])
        self.desktop = server.ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
        self.desktop.workspaces = ws
        self.desktop.phone = PhoneDownloads()
        self.origin = "http://127.0.0.1:" + str(self.desktop.server_port)
        self.enterContext(patch.object(server, "PORT", self.desktop.server_port))
        self.enterContext(patch("phone_routes.interfaces", return_value={"127.0.0.1": IPv4Network("127.0.0.0/8")}))
        self.addCleanup(self.desktop.server_close)
        self.addCleanup(self.desktop.shutdown)
        Thread(target=self.desktop.serve_forever, kwargs={"poll_interval": .03}, daemon=True).start()
        self.addCleanup(self.close_all)

    def close_all(self):
        for active in list(self.desktop.phone._active.values()):
            active.stop()

    def api(self, action, body=None, project=None, status=200, origin=True):
        conn = HTTPConnection("127.0.0.1", self.desktop.server_port, timeout=6)
        raw = isinstance(body, bytes)
        headers = {"Content-Type": "application/octet-stream" if raw else "application/json"}
        if origin:
            headers["Origin"] = self.origin if origin is True else origin
        conn.request("POST", (project or self.film).prefix + "/api/phone/" + action,
                     body if raw else json.dumps(body or {}), headers)
        res = conn.getresponse()
        data = json.loads(res.read())
        conn.close()
        self.assertEqual(res.status, status, data.get("code"))
        return data

    def start(self, keys=None):
        self.session = self.api("start", {"keys": keys or [self.key], "host": "127.0.0.1"})["session"]
        self.prepare()

    def prepare(self):
        self.url = urlsplit(self.session["url"])
        self.assertTrue(self.session["qr"].startswith("data:image/png;base64,"))
        self.assertEqual(self.url.scheme, "https")
        self.assertNotIn(self.session["pin"], self.url.geturl())
        self.base = "/" + self.session["id"] + "/"
        self.cookie = ""
        self.active = self.desktop.phone._active[self.film.id]
        self.assertFalse(self.active.verify_request(None, ("192.168.10.1", 5)))

    def request(self, path, status, method="GET", body=None, **headers):
        conn = HTTPSConnection(self.url.hostname, self.url.port, context=ssl._create_unverified_context(), timeout=4)
        conn.connect()
        cert = conn.sock.getpeercert(binary_form=True)
        self.assertEqual(sha256(cert).digest().hex(":").upper(), self.session["fingerprint"])
        if self.cookie:
            headers.setdefault("Cookie", self.cookie)
        conn.request(method, path, body=body, headers=headers)
        res = conn.getresponse()
        data = res.read()
        conn.close()
        self.assertEqual(res.status, status)
        self.assertIn("no-store", res.getheader("Cache-Control"))
        return res, data

    def pair(self, status=303, pin=None):
        res, _ = self.request("/pair", status, "POST", "pin=" + (pin or self.session["pin"]),
                              Origin=self.session["url"][:-1], **{"Content-Type": "application/x-www-form-urlencoded"})
        if status == 303:
            self.assertEqual(res.getheader("Location"), self.base)
            cookie = res.getheader("Set-Cookie")
            for part in ("Secure", "HttpOnly", "SameSite=Strict", "Path=" + self.base):
                self.assertIn(part, cookie)
            self.cookie = cookie.split(";")[0]

    def closed(self):
        self.active.thread.join(2)
        self.assertFalse(self.active.thread.is_alive())
        self.assertTrue(all(f.closed for f in self.active.streams))
        self.assertIsNone(self.api("status")["session"])
        sock = socket.socket()
        sock.settimeout(.3)
        self.assertNotEqual(sock.connect_ex((self.url.hostname, self.url.port)), 0)
        sock.close()

    def test_desktop_requires_project_origin_and_real_versions(self):
        self.api("list", origin=False, status=403)
        self.api("status", origin="http://example.invalid", status=403)
        self.desktop.recovery = True
        self.api("list", status=403)
        self.desktop.recovery = False
        self.assertEqual(len(self.api("list")["videos"]), 2)
        self.assertEqual(self.api("list", project=self.game)["videos"], [])
        choice = {"host": "127.0.0.1", "keys": [self.key]}
        self.api("start", choice, self.game, 409)
        for host in ("0.0.0.0", "8.8.8.8", "::", [], None):
            self.api("start", choice | {"host": host}, status=409)
        for keys in ([], [self.key, self.key], [1], ["a"] * 13):
            self.api("start", choice | {"keys": keys}, status=400)
        for key in ("../private.mp4", self.video["url"], "next:edit:id"):
            self.api("start", choice | {"keys": [key]}, status=409)
        self.path.write_bytes(MP4[:-1] + b"X")
        self.api("start", choice, status=409)
        self.path.write_bytes(MP4)
        os.link(self.path, self.path.with_name("linked.mp4"))
        self.api("start", choice, status=409)
        self.assertFalse(self.desktop.phone._active)

    def test_pair_download_resume_isolation_and_stop(self):
        self.start()
        self.api("start", {"host": "127.0.0.1", "keys": [self.key]}, status=409)
        self.assertIsNone(self.api("status", project=self.game)["session"])
        self.api("stop", {"id": self.session["id"]}, self.game, 404)
        self.api("stop", {"id": "stale"}, status=404)
        _, login = self.request("/", 200, **{"Accept-Language": "uk-UA"})
        self.assertIn("Введи", login.decode())
        self.assertNotIn("Тест", login.decode())
        self.request("/", 403, Host="example.invalid")
        self.request("/", 403, Origin="https://example.invalid")
        self.request(self.base + "0", 404)
        self.request("/pair", 400, "POST", "tiny")
        self.request("/api/projects", 404)
        self.pair()
        self.assertIsNone(self.api("status")["session"]["pin"])
        self.pair(403)
        _, page = self.request(self.base, 200)
        self.assertIn("Тест.mp4", page.decode())
        self.assertNotIn(b"Unselected", page)
        self.assertNotIn(self.film.id.encode(), page)
        for path in ("/api/projects", "/projects.html", self.base + "1", self.base + "../0", self.video["url"]):
            self.request(path, 404)
        self.request(self.base + "0", 404, Cookie="__Secure-phone=" + "f" * 43)
        self.path.write_bytes(b"replaced")
        res, body = self.request(self.base + "0", 200, "HEAD")
        self.assertEqual(int(res.getheader("Content-Length")), len(MP4))
        self.assertEqual(body, b"")
        self.assertIn("attachment;", res.getheader("Content-Disposition"))
        self.assertEqual(res.getheader("ETag"), '"' + sha256(MP4).hexdigest() + '"')
        self.assertEqual(self.request(self.base + "0", 200, Range="bytes=4-",
                                      **{"If-Range": '"different"'})[1], MP4)
        self.assertEqual(self.request(self.base + "0", 200)[1], MP4)
        for value, expected in (("4-8", MP4[4:9]), ("-5", MP4[-5:]), ("120-", MP4[120:])):
            res, actual = self.request(self.base + "0", 206, Range="bytes=" + value)
            self.assertTrue(res.getheader("Content-Range").endswith("/" + str(len(MP4))))
            self.assertEqual(actual, expected)
        self.request(self.base + "0", 416, Range="bytes=9999999-")
        self.api("stop", {"id": self.session["id"]})
        self.closed()
        self.assertEqual(self.active.read_at(0, 0, 10), b"")

    def test_exports_and_multiple_selected_files(self):
        uid = uuid4().hex
        (self.store.media / uid).mkdir()
        (self.store.media / uid / "out.mp4").write_bytes(MP4)
        with self.store.connection() as conn:
            capture_export(conn, "director", dict(id=uid, revision=uuid4().hex, url=f"/media/{uid}/out.mp4",
                                                   sha256=sha256(MP4).hexdigest()), "Finished")
        key = next(x["key"] for x in self.api("list")["videos"] if x["format"] == "webm")
        self.start(["director:" + uid, key])
        self.pair()
        self.assertEqual(self.request(self.base + "0", 200)[1], MP4)
        self.assertEqual(self.request(self.base + "1", 200)[1], WEBM)

    def test_standalone_files_are_temporary_and_scoped(self):
        def body(name="First.mp4", data=MP4, expected=None):
            files = [dict(name=name, bytes=len(data) if expected is None else expected),
                     dict(name="Другий.webm", bytes=len(WEBM))]
            return json.dumps(dict(host="127.0.0.1", files=files)).encode() + b"\n" + data + WEBM

        self.api("files", body(data=b"X" * 24), status=409)
        self.api("files", body("../private.mp4", data=b"X" * 20), status=400)
        self.api("files", body("first.png", data=b"X" * 20), status=400)
        self.api("files", body(data=b"X" * 20, expected=300), status=400)
        self.api("files", body(data=b"X" * 20), status=403, origin=False)
        self.session = self.api("files", body())["session"]
        self.prepare()
        self.assertIsNone(self.api("status", project=self.game)["session"])
        self.assertEqual(len(self.api("list")["videos"]), 2)
        self.pair()
        self.assertEqual(self.request(self.base + "0", 200)[1], MP4)
        self.assertEqual(self.request(self.base + "1", 200)[1], WEBM)
        self.api("stop", {"id": self.session["id"]})
        self.closed()

    def test_assistant_offers_only_requested_files_without_printing_secrets(self):
        dest = self.store.media.parent / "Requested.mp4"
        dest.write_bytes(MP4)
        control = offer(self.film.id, [dest], port=self.desktop.server_port)
        self.assertEqual(control, self.origin + self.film.prefix + "/phone.html")
        self.session = self.api("status")["session"]
        self.prepare()
        self.assertEqual([x["name"] for x in self.session["videos"]], ["Requested.mp4"])
        self.pair()
        self.assertEqual(self.request(self.base + "0", 200)[1], MP4)
        self.assertEqual(dest.read_bytes(), MP4)
        self.request(self.base + "1", 404)

    def test_failed_attempt_limit(self):
        self.start()
        wrong = "00000000" if self.session["pin"] != "00000000" else "11111111"
        for _ in range(5):
            self.pair(403, wrong)
        self.closed()

    def test_expires_without_any_more_requests(self):
        with patch("phone_session.LIFETIME", 1):
            self.start()
            self.pair()
            self.closed()


if __name__ == "__main__":
    unittest.main()

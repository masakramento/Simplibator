"""Short-lived read-only HTTPS listener. No Studio routes or paths on this socket."""

from datetime import datetime, timedelta, timezone
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
import re
import socket
import ssl
import sys
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Lock, Thread
from urllib.parse import quote

from project_core import WorkspaceError

LAN = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
EXTRAS = str(Path(sys.executable).with_name("studio-phone-packages"))
if EXTRAS not in sys.path and Path(EXTRAS).is_dir():
    sys.path.append(EXTRAS)


def interfaces():
    try:
        import psutil
    except ImportError as exc:
        raise WorkspaceError("Install the phone transfer dependencies.", "phone_packages", 503) from exc
    active = psutil.net_if_stats()
    hosts = {}
    for name, addresses in psutil.net_if_addrs().items():
        if name not in active or not active[name].isup:
            continue
        for address in addresses:
            if address.family != socket.AF_INET or not address.netmask:
                continue
            network = IPv4Network((address.address, address.netmask), strict=False)
            if any(network.subnet_of(block) for block in LAN):
                hosts[address.address] = network
    return hosts


def credentials(host):
    try:
        import segno
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
    except ImportError as exc:
        raise WorkspaceError("Install the phone transfer dependencies.", "phone_packages", 503) from exc
    now = datetime.now(timezone.utc)
    key = ec.generate_private_key(ec.SECP384R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Simplibator Studio")])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(minutes=30))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(IPv4Address(host))]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([x509.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(key, hashes.SHA384()))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    with TemporaryDirectory() as folder:
        pem = Path(folder) / "transfer.pem"
        pem.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()) + cert.public_bytes(serialization.Encoding.PEM))
        ctx.load_cert_chain(pem)
    return ctx, cert.fingerprint(hashes.SHA256()).hex(":").upper(), segno.make_qr


class PhoneServer(ThreadingHTTPServer):
    allow_reuse_address = False
    timeout = 0.25

    def __init__(self, host, network, session, streams, finished):
        self.network, self.session, self.streams = network, session, streams
        self.finished = finished
        self._slots = BoundedSemaphore(8)
        self._io = Lock()
        self.tls, self.fingerprint, qr = credentials(host)
        super().__init__((host, 0), PhoneHandler)
        try:
            self.authority = f"{host}:{self.server_port}"
            self.url = "https://" + self.authority + "/"
            self.qr = qr(self.url).png_data_uri(scale=6)
            self.base = "/" + session.id + "/"
            self.thread = Thread(target=self._serve, daemon=True)
        except Exception:
            self.server_close()
            raise

    def server_bind(self):
        # Do not resolve the local address through a DNS server.
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        self.socket.bind(self.server_address)
        self.server_address = self.socket.getsockname()
        self.server_name, self.server_port = self.server_address

    def status(self):
        return self.session.status() | dict(url=self.url, qr=self.qr, fingerprint=self.fingerprint)

    def start(self):
        self.thread.start()

    def stop(self):
        self.session.revoke()
        self.thread.join()

    def _serve(self):
        try:
            while self.session.remaining():
                self.handle_request()
        finally:
            self.session.revoke()
            self.server_close()
            with self._io:
                for stream in self.streams:
                    stream.close()
            self.finished(self)

    def read_at(self, index, offset, length):
        with self._io:
            if not self.session.remaining():
                return b""
            stream = self.streams[index]
            stream.seek(offset)
            return stream.read(length)

    def verify_request(self, request, client_address):
        return IPv4Address(client_address[0]) in self.network and self._slots.acquire(False)

    def process_request_thread(self, request, client_address):
        try:
            request.settimeout(10)
            with self.tls.wrap_socket(request, server_side=True) as conn:
                self.finish_request(conn, client_address)
        except OSError:
            pass  # Failed handshake, closed connection or timeout.
        finally:
            request.close()
            self._slots.release()


def byte_range(value, size):
    if value is None:
        return 0, size - 1
    match = re.fullmatch(r"bytes=(\d{0,19})-(\d{0,19})", value, re.ASCII)
    if not match or not any(match.groups()):
        return None
    left, right = match.groups()
    if not left:
        return (max(0, size - int(right)), size - 1) if int(right) else None
    first = int(left)
    last = min(size - 1, int(right)) if right else size - 1
    return (first, last) if first <= last else None


LABELS = {
    "en": ("Private video transfer", "Enter the 8-digit code shown in Studio.", "Open videos",
           "Check the code or start a new transfer in Studio.", "Save to phone", "Download"),
    "uk": ("Приватна передача відео", "Введи 8-значний код зі Studio.", "Відкрити відео",
           "Перевір код або відкрий новий доступ у Studio.", "Зберегти на телефон", "Завантажити"),
}
PAGE = """<!doctype html><html lang="{lang}"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Simplibator Studio</title>
<style>
*{{box-sizing:border-box}}body{{background:#141519;color:#f6f4f8;font:16px/1.5 system-ui;margin:0}}
main{{margin:auto;max-width:31rem;padding:10vh 6vw 3rem}}h1{{line-height:1.15;font-size:1.85rem}}
p,small{{color:#c7b7ff}}section,form{{padding:1.2rem;background:#24252d;border-radius:1rem;
margin:1rem 0;overflow-wrap:anywhere}}a,input,button{{font:inherit;width:100%;display:block;
padding:.8rem;border:0;border-radius:.65rem;margin-top:1rem;text-align:center}}
a,button{{background:#c7b7ff;color:#231938;text-decoration:none;font-weight:650}}
input{{font-size:1.4rem;letter-spacing:.2rem}}a:active,button:active{{background:white}}
</style><main><p>Simplibator Studio</p><h1>{heading}</h1>{body}</main></html>"""


class PhoneHandler(BaseHTTPRequestHandler):
    server_version = "Studio"
    sys_version = ""

    def log_message(self, *args):
        pass

    def reply(self, status, size=0, kind="text/plain", **headers):
        self.send_response(status)
        self.send_header("Content-Length", str(size))
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; "
                         "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        for key, value in headers.items():
            self.send_header(key.replace("_", "-"), value)
        self.end_headers()

    def page(self, heading, body, status=200):
        data = PAGE.format(lang=self.lang, heading=heading, body=body).encode()
        self.reply(status, len(data), "text/html; charset=utf-8")
        if self.command != "HEAD":
            self.wfile.write(data)

    def login(self, failed=False):
        prompt = self.labels[3 if failed else 1]
        self.page(self.labels[0], f"""<form method="post" action="/pair"><label>{prompt}
            <input name="pin" inputmode="numeric" pattern="[0-9]{{8}}" maxlength="8"
            autocomplete="one-time-code" required></label><button>{self.labels[2]}</button></form>""",
                  403 if failed else 200)

    def pair(self):
        sizes = self.headers.get_all("Content-Length", [])
        if (len(sizes) != 1 or not re.fullmatch(r"[0-9]{1,2}", sizes[0])
                or "Transfer-Encoding" in self.headers):
            return self.reply(400)
        match = re.fullmatch(rb"pin=([0-9]{8})", self.rfile.read(int(sizes[0])))
        if not match or self.headers.get_content_type() != "application/x-www-form-urlencoded":
            return self.reply(400)
        token = self.server.session.pair(match[1].decode(), self.client_address[0])
        if not token:
            return self.login(True)
        self.reply(303, Location=self.server.base,
                   Set_Cookie=f"__Secure-phone={token}; Path={self.server.base}; Secure; HttpOnly; SameSite=Strict; "
                              f"Max-Age={int(self.server.session.remaining())}")

    def do_GET(self):
        self.lang = "uk" if self.headers.get("Accept-Language", "").lower().startswith("uk") else "en"
        self.labels = LABELS[self.lang]
        server = self.server
        if (self.headers.get_all("Host") != [server.authority]
                or self.headers.get_all("Origin", []) not in ([], [server.url[:-1]])
                or self.headers.get("Sec-Fetch-Site", "none") not in ("same-origin", "none")
                or not server.session.remaining()):
            return self.reply(403)
        if self.command == "POST":
            return self.pair() if self.path == "/pair" else self.reply(404)
        if self.path == "/":
            return self.login()
        cookie = re.search(r"(?:^|; *)__Secure-phone=([\w-]{43})(?:;|$)", self.headers.get("Cookie", ""), re.ASCII)
        if not (cookie and self.path.startswith(server.base)
                and server.session.accepts(cookie[1], self.client_address[0])):
            return self.reply(404)
        if self.path == server.base:
            cards = "".join(f'<section><strong>{escape(v.title)}</strong><br><small>{v.size / 2**20:.2f} MiB</small>'
                            f'<a download href="{i}">{self.labels[5]}</a></section>'
                            for i, v in enumerate(server.session.videos))
            return self.page(self.labels[4], cards)
        index = self.path[len(server.base):]
        if not re.fullmatch(r"[0-9]{1,2}", index) or int(index) >= len(server.session.videos):
            return self.reply(404)
        self.download(int(index))

    do_HEAD = do_POST = do_GET

    def download(self, index):
        video = self.server.session.videos[index]
        ranges = self.headers.get_all("Range", [])
        etag = '"' + video.digest + '"'
        if self.headers.get("If-Range", etag) != etag:
            ranges = []
        span = byte_range(ranges[0] if ranges else None, video.size)
        if len(ranges) > 1 or not span:
            return self.reply(416, Content_Range=f"bytes */{video.size}")
        first, last = span
        length = last - first + 1
        suffix = video.title.rsplit(".", 1)[1]
        headers = {"Content_Range": f"bytes {first}-{last}/{video.size}"} if ranges else {}
        filename = f"attachment; filename=\"video-{index + 1}.{suffix}\"; filename*=UTF-8''{quote(video.title)}"
        self.reply(206 if ranges else 200, length, "video/" + suffix, Accept_Ranges="bytes",
                   Content_Disposition=filename, ETag=etag, **headers)
        if self.command != "HEAD":
            while first <= last:
                data = self.server.read_at(index, first, min(256 * 1024, last - first + 1))
                if not data:
                    break
                self.wfile.write(data)
                first += len(data)

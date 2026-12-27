"""Local approval of a WebRTC endpoint. No approval secrets go through signaling."""
import hashlib
import hmac
import re
import secrets
from threading import Lock
from time import monotonic


def fingerprint(sdp):
    lines = [line for line in sdp.splitlines() if line.lower().startswith("a=fingerprint:")]
    matches = [line.split(" ", 1)[1] for line in lines if line.lower().startswith("a=fingerprint:sha-256 ")]
    if len(matches) != 1 or not re.fullmatch(r"(?:[a-fA-F0-9]{2}:){31}[a-fA-F0-9]{2}", matches[0]):
        raise ValueError("A unique SHA-256 WebRTC fingerprint is required.")
    return matches[0].replace(":", "").lower()


class PhoneTrust:
    """One trusted phone certificate per local share, forgotten on disconnect."""
    def __init__(self, clock=monotonic):
        self.clock = clock
        self.lock = Lock()
        self.pin = self.pending = None
        self.until = 0

    def begin(self, phone, desktop):
        with self.lock:
            if self.pin == phone and self.clock() < self.until:
                return None
            token = secrets.token_hex(16)
            text = "Simplibator HUB v1/" + phone + "/" + desktop
            code = hashlib.sha256(text.encode("ascii")).hexdigest()[:16]
            self.pending = (token, phone, code, self.clock() + 120)
            return token

    def status(self):
        with self.lock:
            if self.pending and self.clock() >= self.pending[3]:
                self.pending = None
            return dict(request=self.pending[0] if self.pending else "",
                        trusted=bool(self.pin and self.clock() < self.until))

    def decide(self, token, code):
        with self.lock:
            if not self.pending or token != self.pending[0]:
                return False
            _, phone, expected, expiry = self.pending
            self.pending = None
            if (self.clock() >= expiry or not isinstance(code, str)
                    or not re.fullmatch("[a-f0-9]{16}", code) or not hmac.compare_digest(code, expected)):
                return False
            self.pin, self.until = phone, self.clock() + 8 * 3600
            return True

    def cancel(self, token):
        with self.lock:
            if self.pending and self.pending[0] == token:
                self.pending = None

    def waiting(self, token):
        return bool(token and self.status()["request"] == token)

    def allowed(self, phone):
        with self.lock:
            return self.pin is not None and self.pin == phone and self.clock() < self.until

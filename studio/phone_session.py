"""One explicit selection, one paired phone, no persisted credentials."""

from dataclasses import dataclass
import secrets
from threading import Lock
import time

from project_core import WorkspaceError

LIFETIME = 15 * 60
MAX_FILES = 12


@dataclass(frozen=True)
class Video:
    key: str
    title: str
    size: int
    digest: str


def select_videos(keys, ready):
    if (not isinstance(keys, list) or not 1 <= len(keys) <= MAX_FILES
            or not all(isinstance(key, str) for key in keys) or len(set(keys)) != len(keys)):
        raise WorkspaceError("Choose one to twelve different videos.", "phone_selection")
    if any(key not in ready for key in keys):
        raise WorkspaceError("A selected revision is unavailable.", "phone_stale", 409)
    return [ready[key] for key in keys]


class PhoneSession:
    def __init__(self, project_id, videos):
        self.project_id = project_id
        self.videos = tuple(videos)
        self.id = secrets.token_hex(16)
        self._lock = Lock()
        self._pin = f"{secrets.randbelow(100_000_000):08d}"
        self._token = None
        self._peer = None
        self._attempts = 5
        self._deadline = time.monotonic() + LIFETIME
        self._expires = time.time() + LIFETIME

    def remaining(self):
        return max(0, min(self._deadline - time.monotonic(), self._expires - time.time()))

    def revoke(self):
        with self._lock:
            self._deadline = 0
            self._pin = self._token = None

    def status(self):
        with self._lock:
            return dict(id=self.id, seconds=int(self.remaining()), pin=self._pin,
                        paired=self._token is not None, videos=[
                            dict(key=v.key, name=v.title, bytes=v.size, kind=v.key.split(":")[0],
                                 format=v.title.rsplit(".", 1)[1]) for v in self.videos])

    def pair(self, pin, peer):
        with self._lock:
            if not self._pin or not self.remaining():
                return None
            if not secrets.compare_digest(pin, self._pin):
                self._attempts -= 1
                if not self._attempts:
                    self._deadline = 0
                    self._pin = None
                return None
            self._pin = None
            self._peer = peer
            self._token = secrets.token_urlsafe(32)
            return self._token

    def accepts(self, token, peer):
        with self._lock:
            return bool(self.remaining() and self._token and self._peer == peer
                        and secrets.compare_digest(token, self._token))

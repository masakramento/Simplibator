"""Bounded, redirect-free HTTPS and local file streams for the publishing adapters."""

import http.client
import json
import math
import os
import re
import secrets
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from time import time
from urllib.parse import urlencode, urlsplit


class ProviderError(ValueError):
    """Only fixed, local diagnostic codes/messages may cross the job boundary."""

    def __init__(self, code, message, *, retryable=False, retry_after=0, http_status=0):
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.retry_after = retry_after
        self.http_status = http_status


def invalid(message):
    return ProviderError("invalid_input", message)


def bad_reply():
    return ProviderError("invalid_response", "The platform returned an incomplete or unexpected response.")


def remote_id(value, pattern=r"[A-Za-z0-9_-]{1,128}"):
    if type(value) is int:
        value = str(value)
    if not isinstance(value, str) or not re.fullmatch(pattern, value, re.ASCII):
        raise bad_reply()
    return value


def offset(value, maximum):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,18}", value):
        value = int(value)
    if type(value) is not int or not 0 <= value <= maximum:
        raise bad_reply()
    return value


def validate_url(url, hosts, paths=None):
    if not isinstance(url, str) or not 1 <= len(url) <= 8192 or not url.isascii():
        raise bad_reply()
    if any(ord(c) < 33 or ord(c) == 127 for c in url) or "\\" in url:
        raise bad_reply()
    try:
        u = urlsplit(url)
        allowed = (
            u.scheme == "https"
            and u.hostname in hosts
            and u.netloc == u.hostname
            and u.port is None
            and not u.fragment
            and not u.username
            and not u.password
        )
    except ValueError:
        raise bad_reply() from None
    if not allowed or (paths is not None and u.path not in paths):
        raise bad_reply()
    return u


GOOGLE = {"www.googleapis.com", "youtube.googleapis.com"}
TIKTOK_UPLOAD = {"open-upload.tiktokapis.com", "upload.us.tiktokapis.com"}
ALLOWED = (
    GOOGLE
    | TIKTOK_UPLOAD
    | {"graph.facebook.com", "graph-video.facebook.com", "rupload.facebook.com", "open.tiktokapis.com"}
)
GRAPH_VERSION = "v26.0"
MiB = 1024 * 1024


@dataclass(frozen=True, repr=False)
class Response:
    status: int
    headers: dict
    body: bytes

    def header(self, name):
        return next((v for k, v in self.headers.items() if k.lower() == name.lower()), "")

    def object(self):
        try:
            value = json.loads(self.body)
        except (TypeError, ValueError, RecursionError):
            raise bad_reply() from None
        if not isinstance(value, dict):
            raise bad_reply()
        return value


def retry_delay(value):
    try:
        seconds = int(value) if str(value).isdigit() else parsedate_to_datetime(value).timestamp() - time()
    except (ValueError, TypeError, OverflowError, OSError):
        return 5
    return max(1, min(86400, math.ceil(seconds)))


def require(response, *success):
    if response.status in success:
        return response
    if response.status in (400, 403) and response.body:
        try:
            err = response.object().get("error")
        except ProviderError:
            err = None
        if isinstance(err, dict):
            details = err.get("errors", [])
            reasons = (
                {x.get("reason") for x in details if isinstance(x, dict) and isinstance(x.get("reason"), str)}
                if isinstance(details, list)
                else set()
            )
            if (
                err.get("is_transient") is True
                or err.get("code") in (1, 2, 4, 17, 32, 613)
                or reasons & {"rateLimitExceeded", "userRateLimitExceeded"}
            ):
                raise ProviderError(
                    "platform_busy",
                    "The platform asked Studio to retry.",
                    retryable=True,
                    retry_after=max(30, retry_delay(response.header("Retry-After"))),
                    http_status=response.status,
                )
            if reasons & {"quotaExceeded", "uploadLimitExceeded", "dailyLimitExceeded"}:
                raise ProviderError(
                    "platform_quota",
                    "The platform's upload quota has been reached.",
                    http_status=response.status,
                )
    if response.status == 429 or response.status in (408, 425) or 500 <= response.status <= 599:
        raise ProviderError(
            "platform_busy",
            "The platform asked Studio to retry.",
            retryable=True,
            retry_after=retry_delay(response.header("Retry-After")),
            http_status=response.status,
        )
    if response.status in (401, 403):
        raise ProviderError(
            "authorization_rejected",
            "The platform rejected the account or its permissions.",
            http_status=response.status,
        )
    if response.status in (404, 410):
        raise ProviderError(
            "remote_not_found",
            "The platform cannot locate this upload or session.",
            http_status=response.status,
        )
    raise ProviderError("platform_rejected", "The platform declined this request.", http_status=response.status)


def identity(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


@dataclass(frozen=True, repr=False)
class FileBody:
    path: object
    identity: tuple
    start: int
    end: int
    prefix: bytes = b""
    suffix: bytes = b""

    def __len__(self):
        return len(self.prefix) + self.end - self.start + len(self.suffix)

    def __iter__(self):
        with self.path.open("rb") as source:
            if identity(os.fstat(source.fileno())) != self.identity:
                raise invalid("The approved local file has changed.")
            if self.prefix:
                yield self.prefix
            source.seek(self.start)
            remaining = self.end - self.start
            while remaining:
                data = source.read(min(remaining, 256 * 1024))
                if not data:
                    raise invalid("The approved local file is incomplete.")
                remaining -= len(data)
                yield data
            if identity(os.fstat(source.fileno())) != self.identity:
                raise invalid("The approved local file has changed.")
            if self.suffix:
                yield self.suffix


def multipart_file(ctx, fields, start, end):
    boundary = "Studio" + secrets.token_hex(16)
    sections = []
    for key, value in fields.items():
        sections.extend([f"--{boundary}", f'Content-Disposition: form-data; name="{key}"', "", str(value)])
    sections.extend(
        [
            f"--{boundary}",
            'Content-Disposition: form-data; name="video_file_chunk"; filename="video.mp4"',
            "Content-Type: video/mp4",
            "",
            "",
        ]
    )
    body = FileBody(
        ctx.path,
        ctx.identity,
        start,
        end,
        "\r\n".join(sections).encode("utf-8"),
        f"\r\n--{boundary}--\r\n".encode("ascii"),
    )
    return {"Content-Type": "multipart/form-data; boundary=" + boundary}, body


class HTTPS:
    def request(self, method, url, headers, body=None):
        dest = validate_url(url, ALLOWED)
        connection = http.client.HTTPSConnection(dest.hostname, timeout=90)
        path = dest.path + (("?" + dest.query) if dest.query else "")
        try:
            headers = dict(headers)
            if body is not None:
                headers["Content-Length"] = str(len(body))
            connection.request(method, path, body=body, headers=headers)
            reply = connection.getresponse()
            data = reply.read(256 * 1024 + 1)
            if len(data) > 256 * 1024:
                raise bad_reply()
            return Response(reply.status, dict(reply.getheaders()), data)
        except (http.client.HTTPException, OSError, TimeoutError):
            raise ProviderError(
                "network", "The platform connection was interrupted.", retryable=True, retry_after=5
            ) from None
        finally:
            connection.close()


class Client:
    def __init__(self, token, transport=None, app_secret_proof=None):
        if (
            not isinstance(token, str)
            or not 1 <= len(token) <= 16384
            or not token.isascii()
            or any(not 33 <= ord(c) < 127 for c in token)
        ):
            raise invalid("Reconnect the publishing account.")
        self._token = token
        self.transport = transport or HTTPS()
        if app_secret_proof is not None and (
            not isinstance(app_secret_proof, str) or not re.fullmatch(r"[0-9a-f]{64}", app_secret_proof)
        ):
            raise invalid("Reconnect the Meta publishing account.")
        self._app_secret_proof = app_secret_proof

    def request(self, method, url, *, data=None, form=None, body=None, headers=None, auth="Bearer"):
        dest = validate_url(url, ALLOWED)
        h = dict(headers or {})
        if auth:
            h["Authorization"] = auth + " " + self._token
        if self._app_secret_proof and dest.hostname in {"graph.facebook.com", "graph-video.facebook.com"}:
            # Meta documents this query parameter for API calls that require appsecret_proof.
            # The proof and token remain in the HTTPS client, outside checkpoints and UI receipts.
            url += ("&" if dest.query else "?") + urlencode({"appsecret_proof": self._app_secret_proof})
        if data is not None:
            h["Content-Type"] = "application/json; charset=UTF-8"
            body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if form is not None:
            h["Content-Type"] = "application/x-www-form-urlencoded"
            body = urlencode(form).encode("ascii")
        if body is not None:
            h["Content-Length"] = str(len(body))
        return self.transport.request(method, url, h, body)

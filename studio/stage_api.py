"""Authenticated, consent-scoped clients for two self-hosted Film stage protocols."""
import base64
import binascii
import hashlib
import hmac
import io
import json
import re
import threading
import wave
from dataclasses import dataclass, field
from http.client import HTTPException
from pathlib import Path
from urllib import error, request

from film_core import film_error
from project_core import WorkspaceError


INPUTS = {
    "script": set(), "guides": {"frame", "video"}, "continuity": {"frame", "video"},
    "video": {"first", "last"}, "voice": set(), "music": set(), "effects": set(),
    "mix": {"source", "voice", "music", "effects"}, "captions": set(),
    "qc": {"video"}, "export": {"video", "captions"},
}
OUTPUTS = {"script": (), "guides": ("frame",), "video": ("video",), "continuity": ("frame",),
           "voice": ("audio",), "music": ("audio",), "effects": ("audio",), "mix": ("audio",),
           "captions": ("captions",), "qc": (), "export": ("video",)}
PROVIDERS = {"cog-api": "/predictions", "bento-api": "/run"}
MIB = 1024 ** 2
FILE_LIMIT = 128 * MIB
TOTAL_LIMIT = 256 * MIB
WIRE_LIMIT = 4 * (TOTAL_LIMIT // 3 + 1) + 2 * MIB
DATA_LIMIT = MIB
HEX = re.compile(r"[0-9a-f]{32}")
ROLE_MIME = {"frame": "image/png", "first": "image/png", "last": "image/png",
             "video": "video/mp4", "captions": "application/x-subrip",
             **dict.fromkeys(("source", "voice", "music", "effects", "audio"), "audio/wav")}


def invalid(message, status=400):
    return film_error(message, "stage_api", status)


def compact(value):
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False,
                          separators=(",", ":")).encode("utf-8")
    except (ValueError, TypeError, RecursionError):
        raise invalid("Invalid stage data.") from None


def stage_scope(project, stage, template):
    if not isinstance(project, str) or not HEX.fullmatch(project) or stage not in INPUTS or template not in PROVIDERS:
        raise invalid("Unknown Film, stage or API template.")
    return project, stage, template


def normalize_endpoint(url):
    # Literal loopback prevents DNS rebinding. Accept owner tunnels by their local port.
    match = re.fullmatch(r"(https?)://(127\.0\.0\.1|localhost|\[::1\]):([1-9]\d{0,4})/?", url or "",
                         re.ASCII) if isinstance(url, str) else None
    if not match or not 1024 <= int(match[3]) <= 65535:
        raise invalid("Use a loopback worker URL with a port from 1024 to 65535. A forwarded worker can use a local tunnel.")
    host = "127.0.0.1" if match[2] == "localhost" else match[2]
    return f"{match[1]}://{host}:{int(match[3])}"


def check_content(role, raw):
    mime = ROLE_MIME[role]
    if len(raw) > FILE_LIMIT:
        raise invalid("A stage file exceeds the 128 MiB limit.", 413)
    valid = False
    if mime == "image/png":
        valid = (raw.startswith(b"\x89PNG\r\n\x1a\n") and len(raw) > 44 and raw[12:16] == b"IHDR"
                 and all(0 < int.from_bytes(raw[i:i+4], "big") <= 16384 for i in (16, 20))
                 and raw[-8:-4] == b"IEND")
    elif mime == "video/mp4":
        valid = len(raw) > 24 and raw[4:8] == b"ftyp" and 12 <= int.from_bytes(raw[:4], "big") <= len(raw)
    elif mime == "audio/wav":
        try:
            with wave.open(io.BytesIO(raw), "rb") as audio:
                valid = (0 < audio.getnframes() <= 96_000 * 601 and 1 <= audio.getnchannels() <= 8
                         and 8000 <= audio.getframerate() <= 96000 and audio.getsampwidth() in (1, 2, 3, 4)
                         and audio.getnframes() * audio.getsampwidth() * audio.getnchannels() <= len(raw))
        except (wave.Error, EOFError, ValueError):
            pass
    else:
        try:
            lines = raw.decode("utf-8-sig") if len(raw) <= DATA_LIMIT else "\x00"
            valid = ("\x00" not in lines and (not lines.strip() or re.search(
                r"(?m)^\d{2}:\d{2}:\d{2},\d{3} --> \d{2}:\d{2}:\d{2},\d{3}\s*$", lines)))
        except UnicodeDecodeError:
            pass
    if not valid:
        raise invalid("A stage artifact does not match its declared format.", 422)


def file_packet(role, raw):
    check_content(role, raw)
    return {"type": ROLE_MIME[role], "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
            "base64": base64.b64encode(raw).decode("ascii")}


def pack_files(assets, allowed):
    if not isinstance(assets, dict) or not set(assets) <= allowed:
        raise invalid("This stage received an unexpected file role.")
    result, total = {}, 0
    for role, asset in assets.items():
        if isinstance(asset, Path):
            if asset.stat().st_size > min(FILE_LIMIT, TOTAL_LIMIT - total):
                raise invalid("Stage media exceeds the configured transfer limit.", 413)
            with asset.open("rb") as stream:
                raw = stream.read(min(FILE_LIMIT, TOTAL_LIMIT - total) + 1)
        elif isinstance(asset, bytes):
            raw = asset
        else:
            raise invalid("Select an existing project artifact.")
        total += len(raw)
        if total > TOTAL_LIMIT:
            raise invalid("Stage media exceeds the 256 MiB transfer limit.", 413)
        result[role] = file_packet(role, raw)
    return result


def unpack_files(packets, allowed):
    if not isinstance(packets, dict) or not set(packets) <= allowed:
        raise invalid("The stage returned unexpected artifact roles.", 422)
    result, total = {}, 0
    for role, item in packets.items():
        if not isinstance(item, dict) or item.get("type") != ROLE_MIME[role]:
            raise invalid("Undeclared stage artifact format.", 422)
        size = item.get("size")
        raw64 = item.get("base64")
        if (type(size) is not int or not 0 <= size <= min(FILE_LIMIT, TOTAL_LIMIT - total)
                or not isinstance(raw64, str) or len(raw64) != ((size + 2) // 3) * 4
                or not isinstance(item.get("sha256"), str) or not re.fullmatch("[a-f0-9]{64}", item["sha256"])):
            raise invalid("The stage artifact has an invalid size or hash.", 422)
        try:
            raw = base64.b64decode(raw64, validate=True)
        except (ValueError, binascii.Error):
            raise invalid("The stage returned damaged media.", 422) from None
        if len(raw) != size or not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), item["sha256"]):
            raise invalid("The stage artifact failed its integrity check.", 422)
        check_content(role, raw)
        result[role], total = raw, total + size
    return result


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass(frozen=True)
class Connection:
    url: str
    key: str = field(repr=False)
    identity: str
    worker: str
    engine: str


class StageApis:
    def __init__(self):
        self._bindings = {}
        self._lock = threading.Lock()
        self._http = request.build_opener(request.ProxyHandler({}), NoRedirect())

    def _call(self, template, endpoint, key, envelope, timeout):
        body = {"input": {"job": compact(envelope).decode("utf-8")}} if template == "cog-api" else {"job": envelope}
        encoded = compact(body)
        if len(encoded) > WIRE_LIMIT:
            raise invalid("The encoded stage request is too large.", 413)
        req = request.Request(endpoint + PROVIDERS[template], encoded,
                              headers={"Authorization": "Bearer " + key, "Accept": "application/json",
                                       "Content-Type": "application/json", "Accept-Encoding": "identity"})
        try:
            with self._http.open(req, timeout=timeout) as response:
                if response.status != 200 or response.headers.get_content_type() != "application/json":
                    raise invalid("The worker returned an incompatible response.", 502)
                length = response.headers.get("Content-Length")
                if length and (not length.isdigit() or int(length) > WIRE_LIMIT):
                    raise invalid("The worker response exceeds the transfer limit.", 413)
                raw = response.read(WIRE_LIMIT + 1)
                if len(raw) > WIRE_LIMIT:
                    raise invalid("The worker response exceeded the transfer limit.", 413)
                result = json.loads(raw)
        except WorkspaceError:
            raise
        except error.HTTPError as exc:
            raise invalid(f"The worker rejected the request (HTTP {exc.code}).", 502) from None
        except (OSError, HTTPException, ValueError, RecursionError):
            raise invalid("The configured worker is unavailable or returned unreadable JSON.", 502) from None
        if template == "cog-api":
            if not isinstance(result, dict) or result.get("status") != "succeeded":
                raise invalid("The Cog prediction did not finish successfully.", 502)
            result = result.get("output")
            if isinstance(result, str):
                try:
                    result = json.loads(result)
                except (ValueError, RecursionError):
                    raise invalid("The Cog worker returned an unreadable stage result.", 502) from None
        if (not isinstance(result, dict) or result.get("protocol") != 1 or result.get("stage") != envelope["stage"]
                or result.get("call") != envelope["call"]):
            raise invalid("The worker does not support the requested Studio stage contract.", 502)
        return result

    def bind(self, project, stage, template, endpoint, key, *, consent=False):
        scope = stage_scope(project, stage, template)
        if consent is not True:
            raise invalid("Approve sending a stage capability check to this worker first.", 403)
        url = normalize_endpoint(endpoint)
        if not isinstance(key, str) or not re.fullmatch(r"[\x21-\x7e]{8,512}", key):
            raise invalid("Enter the worker's bearer key (8 to 512 printable characters).")
        reply = self._call(template, url, key, {"protocol": 1, "call": "describe", "stage": stage}, 12)
        worker, engine = reply.get("workerId"), reply.get("engine")
        if (not isinstance(worker, str) or not re.fullmatch(r"[\w .:/@+-]{1,100}", worker, re.ASCII)
                or not isinstance(engine, str) or not re.fullmatch(r"[\w .:/@+-]{1,120}", engine, re.ASCII)):
            raise invalid("The worker returned an invalid engine identity.", 502)
        if reply.get("available") is not True:
            raise invalid("This worker is missing the engine required for that stage.", 503)
        identity = hashlib.sha256(compact([template, url, stage, worker, engine])).hexdigest()
        with self._lock:
            self._bindings[scope] = Connection(url, key, identity, worker, engine)
        return self.status(*scope)

    def status(self, project, stage, template):
        scope = stage_scope(project, stage, template)
        with self._lock:
            item = self._bindings.get(scope)
        return {"templateId": template, "bound": bool(item), "available": bool(item),
                "endpoint": item.url if item else None, "endpointId": item.identity if item else None,
                "workerId": item.worker if item else None, "engine": item.engine if item else None}

    def forget(self, project, stage, template):
        scope = stage_scope(project, stage, template)
        with self._lock:
            self._bindings.pop(scope, None)
        return self.status(*scope)

    def run(self, project, stage, template, payload, *, consent=False, expected_endpoint_id=None):
        scope = stage_scope(project, stage, template)
        with self._lock:
            item = self._bindings.get(scope)
        if not item or consent is not True:
            raise invalid("Connect and approve this project's stage worker before generating.", 403)
        if expected_endpoint_id is not None and expected_endpoint_id != item.identity:
            raise invalid("The connected worker differs from the approved stage revision.", 409)
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
            raise invalid("Invalid stage parameters.")
        data = payload["data"]
        if len(compact(data)) > DATA_LIMIT:
            raise invalid("Stage parameters exceed the 1 MiB limit.", 413)
        envelope = {"protocol": 1, "call": "run", "project": project, "stage": stage, "data": data,
                    "files": pack_files(payload.get("files", {}), INPUTS[stage])}
        reply = self._call(template, item.url, item.key, envelope, 1200)
        if (reply.get("project") != project or reply.get("workerId") != item.worker or reply.get("engine") != item.engine):
            raise invalid("The worker identity or Film scope changed. Reconnect before generating.", 409)
        out = reply.get("data")
        required = set(OUTPUTS[stage])
        files = unpack_files(reply.get("files"), required | ({"captions"} if stage == "export" else set()))
        if not required <= files.keys() or not isinstance(out, dict) or len(compact(out)) > DATA_LIMIT:
            raise invalid("The worker omitted a required stage result.", 422)
        if stage == "qc" and (type(out.get("passed")) is not bool or type(out.get("frames")) is not int):
            raise invalid("The worker did not return a frame-check verdict.", 422)
        if stage == "script":
            shots = out.get("shots")
            if (not isinstance(shots, list) or not 1 <= len(shots) <= 144
                    or any(not isinstance(s, dict) or not isinstance(s.get("prompt"), str)
                           or not 1 <= len(s["prompt"]) <= 2200 or not isinstance(s.get("caption", ""), str)
                           or len(s.get("caption", "")) > 280 for s in shots)):
                raise invalid("The worker returned an invalid shot list.", 422)
        return {"data": out, "files": files, "endpointId": item.identity}


STAGE_APIS = StageApis()

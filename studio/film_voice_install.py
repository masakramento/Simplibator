"""Pinned opt-in film voice packages. Project requests can choose a catalog ID only."""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import sys
import tempfile
import threading
import time
from urllib import parse, request

from film_core import film_error

PIPER_SOURCE = "https://huggingface.co/rhasspy/piper-voices"
PIPER_REVIEW = "https://github.com/OHF-Voice/piper1-gpl/blob/main/docs/COMMERCIAL_USE.md"
ESPEAK_SOURCE = "https://github.com/espeak-ng/espeak-ng/tree/4870adfa25b1a32b4361592f1be8a40337c58d6c"
DATA = json.loads(Path(__file__).with_name("film_voice_packs.json").read_bytes())
RUNTIME = "film-voice-runtime"
ESPEAK = "film-voice-espeak"
REVISION = DATA["revision"]
VOICES = {row["id"]: row for row in DATA["voices"]}
LOCKS = {key: threading.Lock() for key in (RUNTIME, ESPEAK, *("film-voice-" + name for name in VOICES))}


def destination(tool):
    root = Path(os.environ.get("STUDIO_FILM_VOICES") or "C:/AI-Studio/engines/film-voices")
    return root.absolute() / tool


def windows_x64():
    return sys.platform == "win32" and platform.machine().lower() in {"amd64", "x86_64"}


def descriptor(tool):
    if not isinstance(tool, str) or tool not in LOCKS:
        raise film_error("Select a reviewed film voice package.", "stage_install", 404)
    if tool == RUNTIME:
        result = {"name": "Piper CPU runtime · Windows x64 / Python 3.13", "source": "https://pypi.org/project/piper-tts/1.8.0/",
                  "revision": "piper-tts-1.8.0+onnxruntime-1.32.0", "notice": "https://github.com/OHF-Voice/piper1-gpl",
                  "license": "GPL-3.0-or-later (Piper), see each dependency in Files", "datasetLicense": "No model data",
                  "requires": "64-bit Windows and CPython 3.13", "compatible": windows_x64() and sys.version_info[:2] == (3, 13),
                  "files": DATA["runtime"]}
    elif tool == ESPEAK:
        result = {"name": "eSpeak NG 1.52 · offline formant voices", "source": ESPEAK_SOURCE,
                  "notice": ESPEAK_SOURCE + "/COPYING", "revision": "1.52.0 / espeakng-loader 0.2.4",
                  "license": "GPL-3.0-or-later; bundled data notices supplied", "datasetLicense": "Rule-based synthesis",
                  "requires": "64-bit Windows", "compatible": windows_x64(), "files": DATA["espeak"]}
    else:
        row = VOICES[tool.removeprefix("film-voice-")]
        path = parse.quote(row["path"])
        source = f"{PIPER_SOURCE}/tree/{REVISION}/{path.rstrip('/')}"
        base = f"{PIPER_SOURCE}/resolve/{REVISION}/{path}"
        result = {"name": f"Piper · {row['display']} ({row['quality']})", "source": source,
                  "notice": f"{PIPER_SOURCE}/blob/{REVISION}/{path}MODEL_CARD", "revision": REVISION,
                  "license": "See the trainer's MODEL_CARD and dataset lineage", "datasetLicense": row["datasetLicense"],
                  "attribution": {"dataset": row["credit"], "source": row["dataset"], "base": row["base"], "baseSource": row["baseUrl"]},
                  "requires": "Piper 1.8.0 CPU runtime", "requiresTool": RUNTIME, "compatible": True,
                  "files": [{**f, "url": base + parse.quote(f["name"])} for f in row["files"]]}
    result.update({"id": tool, "stages": ["voice"], "destination": str(destination(tool)),
                   "bytes": sum(f["bytes"] for f in result["files"])})
    result["manifestSha256"] = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
    return result


@lru_cache(maxsize=512)
def digest(path, size, mtime, ctime, inode):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def linked(path):
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def verified(path, expected, size=None):
    try:
        if linked(path) or not path.is_file():
            return False
        stat = path.stat()
        return ((size is None or stat.st_size == size) and
                digest(path, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino) == expected)
    except OSError:
        return False


def complete(folder, record):
    return (folder.is_dir() and not linked(folder) and
            all(verified(folder / f["name"], f["sha256"], f["bytes"]) for f in record["files"]))


def manifests():
    results = []
    for tool in LOCKS:
        desc = descriptor(tool)
        results.append({**desc, "installed": complete(destination(tool), desc)})
    return results


class SourceRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        original = parse.urlsplit(req.full_url).hostname or ""
        url = parse.urlsplit(newurl)
        host = url.hostname or ""
        trusted = (host == original or (original == "huggingface.co" or original.endswith(".hf.co")) and
                   (host == "huggingface.co" or host.endswith((".huggingface.co", ".hf.co"))))
        if not trusted or url.scheme != "https" or url.username or url.password or url.port not in (443, None):
            raise film_error("The voice package redirected outside its reviewed hosts.", "stage_install", 502)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_file(folder, spec):
    client = request.build_opener(request.ProxyHandler({}), SourceRedirect())
    limit = spec["bytes"]
    count, checksum = 0, hashlib.sha256()
    deadline = time.monotonic() + 900
    try:
        with client.open(spec["url"], timeout=90) as source, (folder / spec["name"]).open("xb") as dest:
            declared = source.headers.get("Content-Length")
            if declared is not None and int(declared) != limit:
                raise film_error("Voice download size differs from its manifest.", "stage_install", 422)
            while block := source.read(min(1024 * 1024, limit + 1 - count)):
                count += len(block)
                if count > limit or time.monotonic() > deadline:
                    raise film_error("Voice pack download exceeded its limit.", "stage_install", 422)
                checksum.update(block)
                dest.write(block)
    except OSError:
        raise film_error("Voice download interrupted. Retry when the source is reachable.", "stage_install", 503) from None
    if count != limit or checksum.hexdigest() != spec["sha256"]:
        raise film_error("Downloaded voice data failed its SHA-256 check.", "stage_install", 422)


def install_pack(tool, *, consent=False, expected_digest=None):
    if not isinstance(tool, str):
        raise film_error("Select a reviewed film voice package.", "stage_install", 404)
    spec = descriptor(tool)
    if consent is not True or expected_digest != spec["manifestSha256"]:
        raise film_error("Approve the displayed download size, license and destination first.", "stage_consent", 403)
    if not spec["compatible"]:
        raise film_error("This binary package does not match the host platform.", "stage_install", 422)
    if not LOCKS[tool].acquire(blocking=False):
        raise film_error("This voice installation is already in progress.", "stage_install", 409)
    try:
        out = destination(tool)
        if complete(out, spec):
            return {**spec, "installed": True, "downloadedBytes": 0}
        if out.exists() or linked(out):
            raise film_error("The destination contains unverified files. Select a fresh host tool directory.", "stage_install", 409)
        out.parent.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(out.parent).free < spec["bytes"] + 8 * 1024 ** 2:
            raise film_error("Insufficient free space for this voice package.", "stage_install", 507)
        with tempfile.TemporaryDirectory(dir=out.parent, prefix=".film-voice-") as work:
            staged = Path(work) / "package"
            staged.mkdir()
            for asset in spec["files"]:
                fetch_file(staged, asset)
            if not complete(staged, spec):
                raise film_error("Staged voice data failed its final integrity check.", "stage_install", 422)
            try:
                staged.rename(out)
            except FileExistsError:
                if not complete(out, spec):
                    raise film_error("The voice destination changed during installation.", "stage_install", 409) from None
        return {**spec, "installed": True, "downloadedBytes": spec["bytes"]}
    finally:
        LOCKS[tool].release()

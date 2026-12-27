"""Preflight and opt-in atomic installation of reviewed local speech packages."""
import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
from functools import lru_cache
from pathlib import Path
from urllib import parse, request

from film_core import film_error


TOOL = "piper-serhiy"
REVISION = "894be295719d64119558770a69728665cd7fc093"
SOURCE = "https://huggingface.co/dmytro-m/uk_UA-serhiy-high"
BASE = f"{SOURCE}/resolve/{REVISION}/"
FILES = (
    ("serhiy.onnx", 114204024, "48e992d9870b7413b90cebaff4c4aac552141ea703a13313d3a9285b60d5a77e"),
    ("serhiy.onnx.json", 4766, "aa1f836148a38ca48585d171706af74e019ac966e1f9230ef1add4f945209557"),
    ("LICENSE", 11358, "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"),
    ("NOTICE.md", 1718, "48e87235b7e3673d469f17bcc2303bd847f1172a4f5a9a3ad270d4124b2837b4"),
)
INSTALL_LOCK = threading.Lock()


def destination():
    return Path(os.getenv("STUDIO_PIPER_SERHIY") or "C:/AI-Studio/engines/piper-serhiy").absolute()


def holos_destination():
    return Path(os.getenv("STUDIO_HOLOS_UK") or "C:/AI-Studio/engines/holos-uk-int8").absolute()


def multilingual_destination():
    return Path(os.getenv("STUDIO_SUPERTONIC_3") or "C:/AI-Studio/engines/supertonic-3").absolute()


def manifest(tool_id=TOOL):
    catalogs = {"holos-uk-int8": ("stage_holos_assets.json", holos_destination),
                "supertonic-3": ("stage_multilingual_voice_assets.json", multilingual_destination)}
    if tool_id in catalogs:
        filename, target = catalogs[tool_id]
        source = Path(__file__).with_name(filename)
        record = json.loads(source.read_text(encoding="utf-8"))
        record["destination"] = str(target())
        record["bytes"] = sum(f["bytes"] for f in record["files"])
        record["manifestSha256"] = hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()
        return record
    if tool_id != TOOL:
        raise film_error("Select a reviewed tool.", "stage_install", 404)
    record = {"id": TOOL, "name": "Piper · Serhiy (Ukrainian, high)", "stages": ["voice"],
              "license": "Apache-2.0", "datasetLicense": "MIT", "requires": "Piper runtime with eSpeak NG",
              "source": f"{SOURCE}/tree/{REVISION}", "notice": f"{SOURCE}/blob/{REVISION}/NOTICE.md",
              "revision": REVISION, "destination": str(destination()), "bytes": sum(f[1] for f in FILES),
              "files": [{"name": name, "bytes": size, "sha256": digest} for name, size, digest in FILES]}
    record["manifestSha256"] = hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()
    return record


def full_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@lru_cache(maxsize=64)
def cached_digest(path, size, mtime, ctime):
    return full_digest(path)


def complete(folder, entries=None, *, fresh=False):
    entries = manifest()["files"] if entries is None else entries
    try:
        if not folder.is_dir() or folder.is_symlink():
            return False
        for item in entries:
            size, digest = item["bytes"], item["sha256"]
            path = folder / item["name"]
            if not path.is_file() or path.resolve() != (folder.resolve() / item["name"]):
                return False
            stat = path.stat()
            if stat.st_size != size:
                return False
            # Files written within one filesystem timestamp tick can have identical stat values.
            check_now = fresh or time.time_ns() - stat.st_mtime_ns < 2_000_000_000
            actual = full_digest(path) if check_now else cached_digest(path, size, stat.st_mtime_ns, stat.st_ctime_ns)
            if actual != digest:
                return False
        return True
    except OSError:
        return False


def tool_catalog():
    descriptors = [manifest(k) for k in (TOOL, "holos-uk-int8", "supertonic-3")]
    return [{**item, "installed": complete(Path(item["destination"]), item["files"])} for item in descriptors]


class ModelRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = parse.urlsplit(newurl)
        host = url.hostname or ""
        if (url.scheme != "https" or url.username or url.password or url.port not in (443, None)
                or not (host in {"huggingface.co", "hf.co", "files.pythonhosted.org", "raw.githubusercontent.com"} or host.endswith((".huggingface.co", ".hf.co")))):
            raise film_error("The model source redirected outside its reviewed hosts.", "stage_install", 502)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_file(out, name, size, digest, *, source_url=None):
    source = source_url or BASE + name
    if size >= 16 * 1024**2 and parse.urlsplit(source).hostname == "huggingface.co":
        from stage_model_download import ranges
        return ranges(out, source, size, digest, lambda: request.build_opener(request.ProxyHandler({}), ModelRedirect()))
    client = request.build_opener(request.ProxyHandler({}), ModelRedirect())
    received, sha, deadline = 0, hashlib.sha256(), time.monotonic() + 660
    try:
        with client.open(source, timeout=25) as response, out.open("xb") as stream:
            declared = response.headers.get("Content-Length")
            if declared is not None and int(declared) != size:
                raise film_error("The download size differs from the reviewed manifest.", "stage_install", 422)
            while block := response.read(min(1024 * 1024, size + 1 - received)):
                received += len(block)
                if received > size or time.monotonic() > deadline:
                    raise film_error("The voice download exceeded its size or time limit.", "stage_install", 422)
                sha.update(block)
                stream.write(block)
    except OSError:
        raise film_error("Voice download interrupted. Retry when the source is reachable.", "stage_install", 503) from None
    if received != size or sha.hexdigest() != digest:
        raise film_error("The downloaded voice failed integrity verification.", "stage_install", 422)


def install_tool(tool_id, *, consent=False, expected_digest=None):
    if tool_id not in (TOOL, "holos-uk-int8", "supertonic-3"):
        raise film_error("Select a reviewed tool.", "stage_install", 404)
    descriptor = manifest(tool_id)
    if consent is not True or expected_digest != descriptor["manifestSha256"]:
        raise film_error("Approve the displayed package, destination, license and download size first.",
                         "stage_consent", 403)
    if not INSTALL_LOCK.acquire(blocking=False):
        raise film_error("Another model installation is active.", "stage_install", 409)
    try:
        target = Path(descriptor["destination"])
        if complete(target, descriptor["files"], fresh=True):
            return {**descriptor, "installed": True, "downloadedBytes": 0}
        if target.exists() or target.is_symlink():
            raise film_error("The model directory already contains unverified files. Choose a fresh install directory.",
                             "stage_install", 409)
        target.parent.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(target.parent).free < descriptor["bytes"] + 4 * 1024 ** 2:
            raise film_error("Insufficient disk space for the reviewed voice model.", "stage_install", 507)
        with tempfile.TemporaryDirectory(prefix=".voice-install-", dir=target.parent) as scratch:
            staged = Path(scratch) / "voice"
            staged.mkdir()
            for item in descriptor["files"]:
                name = item["name"]
                path = staged / name
                path.parent.mkdir(exist_ok=True, parents=True)
                fetch_file(path, name, item["bytes"], item["sha256"], source_url=item.get("url"))
            if not complete(staged, descriptor["files"]):
                raise film_error("Final model files failed their integrity check.", "stage_install", 422)
            try:
                staged.rename(target)
            except FileExistsError:
                if not complete(target, descriptor["files"]):
                    raise film_error("The destination changed during installation.", "stage_install", 409) from None
        return {**descriptor, "installed": True, "downloadedBytes": descriptor["bytes"]}
    finally:
        INSTALL_LOCK.release()

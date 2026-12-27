"""Pinned data-only LTX model packs. Downloads use trusted metadata and resumable verified ranges."""

from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import shutil
import threading
import time
from urllib import request
from urllib.parse import urlsplit
from uuid import uuid4

import bridges
from film_core import film_error

OFFICIAL = "Lightricks/LTX-2.5"
OFFICIAL_REV = "49b093a39c19169a8a81721dcc541e07e945232f"
COMPACT = "neuregex/LTX-2.5-w4a8-comfy"
COMPACT_REV = "3ed7991ccda2b07db86e9ba197e2049fde768070"
LICENSE_URL = (
    "https://raw.githubusercontent.com/Lightricks/LTX-2/c3a7efb18256cba2d76cc32f5b47811d7c9ad642/LICENSE-2_x"
)
LICENSE_SHA = "f0a06b1bf9228b2964477f0964e83ab1fd4f0c69807350fd1914de86c2543961"
LICENSE_NAME = "LTX-2.x Community License Agreement"
GEMMA_LICENSE = "https://ai.google.dev/gemma/docs/gemma_4_license"
APACHE_URL = "https://www.apache.org/licenses/LICENSE-2.0.txt"
APACHE_SHA = "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"
UPSTREAM = bridges.LTX_MANIFEST["files"]


def asset(name, role, filename, size, sha, *, community=False):
    return {
        "id": name,
        "role": role,
        "name": filename,
        "bytes": size,
        "sha256": sha,
        "repo": COMPACT if community else OFFICIAL,
        "revision": COMPACT_REV if community else OFFICIAL_REV,
    }


def official(key, role, tail):
    file = role + "/" + tail
    return asset(key, role, tail, *UPSTREAM[file])


ASSETS = {
    a["id"]: a
    for a in (
        official("nvfp4", "diffusion_models", "ltx-2.5-22b-distilled-transformer-nvfp4.safetensors"),
        official("int8", "diffusion_models", "ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors"),
        asset(
            "w4a8",
            "diffusion_models",
            "ltx-2.5-22b-distilled-transformer-w4a8.safetensors",
            12520363000,
            "03b7d238782ba662eafdf69153a0a0431329f64796f34b6b6d2b8e458b406c3b",
            community=True,
        ),
        asset(
            "bf16",
            "diffusion_models",
            "ltx-2.5-22b-distilled-transformer-bf16.safetensors",
            42018190584,
            "31eb3cad89b9e54e99dd3baf286f70825ac4f6c660a70d9184d895be76d7bff4",
        ),
        official("gemma-int8", "text_encoders", "gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors"),
        asset(
            "gemma-w4a8",
            "text_encoders",
            "gemma4-12b-with-proj-ltx-2.5-w4a8.safetensors",
            10604341102,
            "7f648e141124a46b64deecab34132f6b97bbc65dd9738081761e815455bc89c1",
            community=True,
        ),
        asset(
            "gemma-bf16",
            "text_encoders",
            "gemma4-12b-with-proj-ltx-2.5-bf16.safetensors",
            26263858182,
            "ef7243612fdae7a75cb4d5cee9433e81380675fb6c213bd98ae74a9cd16561d1",
        ),
    )
}
CHUNK = 32 * 1024**2


def root():
    return Path(os.getenv("STUDIO_PROFILE_MODELS") or bridges.MODEL_DIR).absolute()


def host_dir():
    return Path(os.getenv("STUDIO_PROFILE_HOME") or "C:/AI-Studio/engines/film-profiles").absolute()


def verified_location(spec, *, hash_file=False):
    role = root() / spec["role"]
    for path in (role / spec["name"], role / "Simplibator-Profiles" / spec["name"]):
        try:
            st = path.stat()
            if path.resolve() != path or not path.is_file() or st.st_size != spec["bytes"]:
                continue
            if hash_file:
                # Fresh writes can share timestamp granularity on Windows/exFAT. Only cache full,
                # successful hashes of settled files. A rejected file must remain retriable.
                verifier = (
                    approved_hash.__wrapped__ if time.time_ns() - st.st_mtime_ns < 2_000_000_000 else approved_hash
                )
                verifier(path, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino, spec["sha256"])
            return path
        except (OSError, IntegrityMismatch):
            pass
    return None


class IntegrityMismatch(ValueError):
    pass


@lru_cache(maxsize=32)
def approved_hash(path, size, mtime, ctime, inode, expected):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise IntegrityMismatch()


def descriptor(key):
    if not isinstance(key, str) or key not in ASSETS:
        raise film_error("Choose a reviewed LTX model file.", "film_model", 404)
    s = ASSETS[key]
    target = root() / s["role"] / "Simplibator-Profiles" / s["name"]
    record = {
        **s,
        "destination": str(target),
        "source": f"https://huggingface.co/{s['repo']}/tree/{s['revision']}",
        "license": LICENSE_NAME,
        "licenseUrl": LICENSE_URL,
        "licenseSha256": LICENSE_SHA,
    }
    if s["role"] == "text_encoders":
        record.update(
            backboneLicense="Google Gemma 4 · Apache-2.0",
            backboneLicenseUrl=GEMMA_LICENSE,
            backboneLicenseSha256=APACHE_SHA,
        )
    record["manifestSha256"] = hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()
    return record


class SignedLocation:
    def __init__(self, spec):
        self.spec = spec
        self.lock = threading.Lock()
        self.url = None
        self.expires = 0

    def get(self, renew=False):
        from huggingface_hub import get_hf_file_metadata, hf_hub_url

        with self.lock:
            if renew:
                self.expires = 0
            if self.url and time.monotonic() < self.expires:
                return self.url
            s = self.spec
            upstream = hf_hub_url(
                s["repo"], s["role"] + "/" + s["name"], revision=s["revision"], endpoint="https://huggingface.co"
            )
            origin = urlsplit(upstream)
            if origin.scheme != "https" or origin.netloc != "huggingface.co":
                raise ValueError("The model metadata origin differs from the approved hub.")
            # The official model is gated. Only the official hub receives the existing local account token.
            try:
                m = get_hf_file_metadata(upstream, token=True if s["repo"] == OFFICIAL else False, timeout=25)
            except Exception as exc:
                # Hub releases use distinct HTTP client exceptions. Keep details and authorization URLs local.
                status = getattr(getattr(exc, "response", None), "status_code", None)
                if status in (401, 403):
                    raise film_error(
                        "The selected model requires an authorized Hugging Face account.", "film_model", 403
                    ) from None
                raise OSError(
                    "The official model metadata service is unavailable. Retry to resume the download."
                ) from None
            addr = urlsplit(m.location)
            if (
                (m.commit_hash, m.size, m.etag) != (s["revision"], s["bytes"], s["sha256"])
                or addr.scheme != "https"
                or addr.username
                or addr.password
                or addr.port not in (443, None)
                or not (addr.hostname or "").endswith((".hf.co", ".huggingface.co"))
            ):
                raise ValueError("Model CDN metadata does not match the approved revision.")
            self.url, self.expires = m.location, time.monotonic() + 900
            return self.url


def download_parts(spec, folder, progress):
    import requests

    total = spec["bytes"]
    source = SignedLocation(spec)
    lock = threading.Lock()
    parts = [(i, start, min(total, start + CHUNK) - 1) for i, start in enumerate(range(0, total, CHUNK))]
    sizes = {}

    def update(i, count):
        with lock:
            sizes[i] = count
            if progress:
                progress(sum(sizes.values()), total)

    def fetch(part):
        i, start, end = part
        path = folder / f"{i:04d}.part"
        wanted = end - start + 1
        if path.is_symlink() or (path.exists() and path.stat().st_size > wanted):
            raise ValueError("Unexpected model cache file.")
        for attempt in range(6):
            count = path.stat().st_size if path.exists() else 0
            update(i, count)
            if count == wanted:
                return path
            try:
                with requests.Session() as client:
                    client.trust_env = False
                    with client.get(
                        source.get(),
                        stream=True,
                        allow_redirects=False,
                        timeout=(15, 50),
                        headers={"Range": f"bytes={start + count}-{end}", "Accept-Encoding": "identity"},
                    ) as response:
                        if response.status_code in (401, 403):
                            source.get(renew=True)
                            raise OSError("Signed range expired.")
                        if response.status_code in (408, 429) or 500 <= response.status_code <= 599:
                            raise OSError("The host requested a retry.")
                        if (
                            response.status_code != 206
                            or response.headers.get("Content-Range") != f"bytes {start + count}-{end}/{total}"
                        ):
                            raise ValueError("The source did not confirm the approved byte range.")
                        with path.open("ab") as stream:
                            for block in response.iter_content(512 * 1024):
                                count += len(block)
                                if count > wanted:
                                    raise ValueError("Excess model bytes.")
                                stream.write(block)
                                update(i, count)
                if count == wanted:
                    return path
            except (requests.RequestException, OSError):
                if attempt < 5:
                    time.sleep(min(8, 2**attempt))
        raise OSError("The model download was interrupted. Retry to resume it.")

    with ThreadPoolExecutor(max_workers=10, thread_name_prefix="ltx-download") as pool:
        return list(pool.map(fetch, parts))


def check_disk_space(cache, destination, size):
    cached = 0
    for index, start in enumerate(range(0, size, CHUNK)):
        part = cache / f"{index:04d}.part"
        if not part.is_symlink() and part.is_file():
            cached += min(part.stat().st_size, size - start, CHUNK)
    remaining = size - cached
    reserve = 128 * 1024**2
    if cache.stat().st_dev == destination.stat().st_dev:
        fits = shutil.disk_usage(destination).free >= size + remaining + reserve
    else:
        fits = (
            shutil.disk_usage(cache).free >= remaining + reserve
            and shutil.disk_usage(destination).free >= size + reserve
        )
    if not fits:
        raise film_error("Insufficient temporary disk space to verify and install the model.", "film_model", 507)


def install(key, *, consent=False, expected_digest=None, progress=None):
    from filelock import FileLock, Timeout

    spec = descriptor(key)
    if consent is not True or spec["manifestSha256"] != expected_digest:
        raise film_error("Approve the displayed license, file size and destination first.", "stage_consent", 403)
    current = verified_location(spec, hash_file=True)
    if current:
        return {"id": key, "installed": True, "downloadedBytes": 0}
    target = Path(spec["destination"])
    base = host_dir()
    cache = base / "downloads" / spec["sha256"]
    target.parent.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    if target.parent.resolve() != target.parent or cache.resolve() != cache:
        raise film_error("The model source or destination folder redirects elsewhere.", "film_model", 409)
    try:
        with FileLock(str(base / (key + ".lock")), timeout=0):
            if target.exists():
                raise film_error(
                    "The model destination contains a different file. Existing data is preserved.",
                    "film_model",
                    409,
                )
            check_disk_space(cache, target.parent, spec["bytes"])
            parts = download_parts(spec, cache, progress)
            staged = target.parent / ("." + key + "-" + uuid4().hex + ".partial")
            try:
                sha = hashlib.sha256()
                with staged.open("xb") as out:
                    for path in parts:
                        with path.open("rb") as stream:
                            while buf := stream.read(2 * 1024**2):
                                sha.update(buf)
                                out.write(buf)
                if staged.stat().st_size != spec["bytes"] or sha.hexdigest() != spec["sha256"]:
                    cache.rename(cache.with_name(cache.name + "-invalid-" + uuid4().hex))
                    raise film_error(
                        "Model integrity check failed. The untrusted download was set aside.", "film_model", 422
                    )
                notices = base / "notices"
                notices.mkdir(exist_ok=True)
                licenses = [("LTX-2.x-Community-License.txt", LICENSE_URL, 36002, LICENSE_SHA)]
                if spec["role"] == "text_encoders":
                    licenses.append(("Gemma-Apache-2.0.txt", APACHE_URL, 11358, APACHE_SHA))
                with FileLock(str(base / "ltx-license.lock"), timeout=20):
                    for name, url, size, sha in licenses:
                        notice = notices / name
                        if not notice.exists():
                            with request.urlopen(url, timeout=25) as response:
                                content = response.read(size + 1)
                            if len(content) != size or hashlib.sha256(content).hexdigest() != sha:
                                raise film_error("The model license text failed verification.", "film_model", 422)
                            with notice.open("xb") as out:
                                out.write(content)
                        if notice.is_symlink() or hashlib.sha256(notice.read_bytes()).hexdigest() != sha:
                            raise film_error(
                                "The local model license text differs from its manifest.", "film_model", 409
                            )
                if os.name == "nt":
                    # Windows refuses to rename onto an existing destination. Works on NTFS and exFAT.
                    os.rename(staged, target)
                else:
                    os.link(staged, target)
                for path in parts:
                    path.unlink()
            finally:
                staged.unlink(missing_ok=True)
            return {"id": key, "installed": True, "downloadedBytes": spec["bytes"]}
    except Timeout:
        raise film_error("This reviewed model is already being installed.", "film_model", 409) from None

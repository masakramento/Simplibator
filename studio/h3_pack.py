"""ENG-02 · astra/h3-pack-20261221 from 343e287 · local pack and h3_pack_test.

Public Comfy-Org metadata only. The caller handles permission review before
offering installation. No model data, account token or review record is bundled.
"""

import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import time
from uuid import uuid4

import film_profile_assets as assets
from film_core import film_error
from project_core import WorkspaceError


REPO = "Comfy-Org/MiniMax-H3"
REVISION = "4b53a35191437de05370da548e59aeabe2a5a09a"
REF2VA = "diffusion_models/minimax_h3_ref2va_pruned_int8_convrot.safetensors"
FILES = (
    ("diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors", 20970379616,
     "e889202c41dafb67b10d67b97f0d8541508036a6090af23425a5c2615d03c47a"),
    (REF2VA, 20970379616,
     "9255f52b6677845ad238f20dfaafa94727053694127ab7f255c048f0f9365779"),
    ("text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", 15687142551,
     "35a88d51044231fe332301d7a62aa81e3f2cba62febeb446e2c1e3e0ef76f2c6"),
    ("vae/minimax_h3_audio_vae_fp32.safetensors", 605254808,
     "8e505d95dd1561d47abd43d4238fd40d9bb1ae9e147ed0a4cba778d76ae4db48"),
    ("vae/minimax_h3_video_vae_int8_convrot.safetensors", 2811065184,
     "52a2c8c73583c86e4f41cdcce3a6ad0ea562987bc0bf3d60a0cef5f5c8e60c0e"),
)


def _direct(path):
    if path.resolve() != path or path.is_symlink() or path.is_junction():
        raise film_error("The MiniMax H3 path redirects elsewhere.", "action_weights", 409)


def _regular(path, *, writable=False):
    _direct(path)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or (writable and info.st_nlink != 1):
        raise film_error("The MiniMax H3 path is unsafe. Existing data was preserved.", "action_weights", 409)
    return info


def _present(path, size):
    try:
        info = _regular(path)
        return bool(info and info.st_size == size)
    except (OSError, WorkspaceError):
        return False


def describe():
    """Size-only inventory. Presence never authorizes a download or a take."""
    root = assets.root()
    files = [{"name": name, "bytes": size, "sha256": sha} for name, size, sha in FILES]
    identity = {"repo": REPO, "revision": REVISION, "destination": str(root), "files": files}
    digest = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    for item in files:
        item["present"] = _present(root / item["name"], item["bytes"])
    return {"digest": digest, "revision": REVISION, "destination": str(root), "files": files,
            "bytes": sum(item["bytes"] for item in files)}


def _verify(path, size, sha):
    info = _regular(path)
    if info is None or info.st_size != size:
        raise assets.IntegrityMismatch()
    # Use the profile cache only for settled files, as in verified_location.
    check = assets.approved_hash
    if time.time_ns() - info.st_mtime_ns < 2_000_000_000:
        check = check.__wrapped__
    check(path, size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino, sha)
    return info


def verify_director():
    """Require the exact four FL2VA graph assets at their canonical ComfyUI paths."""
    root = assets.root()
    for name, size, sha in FILES:
        if name != REF2VA:
            try:
                _verify(root / name, size, sha)
            except (OSError, assets.IntegrityMismatch):
                raise film_error(f"Missing or invalid MiniMax H3 file: {name}", "action_weights", 409) from None


def _download(part, name, size, sha, start, progress):
    """Resume one contiguous range without an extra model-sized assembly copy."""
    import requests

    role, filename = name.split("/")
    spec = dict(repo=REPO, revision=REVISION, role=role, name=filename, bytes=size, sha256=sha)
    try:
        url = assets.SignedLocation(spec).get()
    except WorkspaceError:
        raise
    except ValueError:
        raise film_error("MiniMax H3 metadata differs from the approved revision.", "action_weights", 422) from None
    headers = {"Range": f"bytes={start}-{size - 1}", "Accept-Encoding": "identity"}
    with requests.Session() as client:
        client.trust_env = False
        with client.get(url, stream=True, allow_redirects=False, timeout=(15, 50), headers=headers) as response:
            if (response.status_code != 206
                    or response.headers.get("Content-Range") != f"bytes {start}-{size - 1}/{size}"):
                raise film_error("The model source did not confirm the requested range.", "action_weights", 502)
            info = _regular(part, writable=True)
            with part.open("r+b" if info else "xb") as out:
                if ((info and not os.path.samestat(info, os.fstat(out.fileno())))
                        or out.seek(0, os.SEEK_END) != start):
                    raise film_error("The partial download changed.", "action_weights", 409)
                for block in response.iter_content(2 * 1024**2):
                    if out.tell() + len(block) > size:
                        raise film_error("The model response exceeded its declared size.", "action_weights", 422)
                    out.write(block)
                    progress(name, out.tell(), size)
                if out.tell() != size:
                    raise OSError("Incomplete model range.")


def _install(root, progress):
    # Check every existing file and all required space before contacting the hub.
    pending = []
    space = {}
    for name, size, sha in FILES:
        target = root / name
        _direct(target.parent)
        target.parent.mkdir(exist_ok=True)
        if _regular(target):
            progress(name, 0, size)
            try:
                _verify(target, size, sha)
            except assets.IntegrityMismatch:
                raise film_error(f"Different file at {name}. Existing data was preserved.", "action_weights", 409) from None
            progress(name, size, size)
            continue
        part = target.with_name(f".h3-{sha}.part")
        info = _regular(part, writable=True)
        start = info.st_size if info else 0
        if start > size:
            raise film_error("An existing MiniMax H3 partial download is oversized.", "action_weights", 409)
        device = target.parent.stat().st_dev
        space[device] = space.get(device, 0) + size - start
        if space[device] + 128 * 1024**2 > shutil.disk_usage(target.parent).free:
            raise film_error("Insufficient space for the MiniMax H3 pack.", "action_weights", 507)
        pending.append((name, size, sha, target, part, start))

    downloaded = 0
    for name, size, sha, target, part, start in pending:
        progress(name, start, size)
        if start < size:
            _download(part, name, size, sha, start, progress)
        try:
            verified = _verify(part, size, sha)
        except assets.IntegrityMismatch:
            part.rename(part.with_name(f"{part.name}.invalid-{uuid4().hex}"))
            raise film_error("MiniMax H3 SHA-256 mismatch. Download set aside.", "action_weights", 422) from None
        # A cancellation during a lengthy hash must still stop publication.
        progress(name, size, size)
        current = _regular(part, writable=True)
        if (not current or not os.path.samestat(verified, current) or current.st_size != size
                or current.st_mtime_ns != verified.st_mtime_ns or current.st_ctime_ns != verified.st_ctime_ns):
            raise film_error("The partial download changed.", "action_weights", 409)
        # Both operations fail if anything appeared at the destination during transfer.
        if os.name == "nt":
            os.rename(part, target)
        else:
            os.link(part, target)
            part.unlink()
        downloaded += size - start
    return {"downloadedBytes": downloaded}


def install(*, expected_digest, consent, progress):
    """The progress callback may raise RuntimeError to stop and retain resumable bytes."""
    manifest = describe()
    if consent is not True or expected_digest != manifest["digest"]:
        raise film_error("Approve the current MiniMax H3 pack and destination first.", "stage_consent", 403)
    from filelock import FileLock, Timeout

    root = Path(manifest["destination"])
    try:
        _direct(root)
        root.mkdir(parents=True, exist_ok=True)
        lock = root / ".simplibator-h3.lock"
        existing = _regular(lock, writable=True)
        if existing and existing.st_size:
            raise film_error("The MiniMax H3 lock path is occupied.", "action_weights", 409)
        with FileLock(str(lock), timeout=0):
            return _install(root, progress if progress is not None else lambda *_: None)
    except Timeout:
        raise film_error("The MiniMax H3 pack is already being installed.", "action_weights", 409) from None
    except FileExistsError:
        raise film_error("MiniMax H3 destination occupied. Existing data was preserved.", "action_weights", 409) from None
    except OSError:
        # Never pass signed URLs or local filesystem details into an HTTP response.
        raise film_error("MiniMax H3 installation interrupted. Retry to resume.", "action_weights", 503) from None

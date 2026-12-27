"""Install the optional, pinned Windows relay dependencies into the portable runtime."""
import hashlib
import importlib
import subprocess
import time
from importlib.util import find_spec
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import tempfile
from threading import Lock
from urllib import request
from zipfile import ZipFile, BadZipFile

from project_core import WorkspaceError

LOCK = Lock()
NAMES = ("aiohttp", "aiortc", "av", "aioice", "pylibsrtp", "cryptography", "OpenSSL")
MANIFEST = Path(__file__).with_name("peer_wheels.json")


def ready():
    from importlib.machinery import PathFinder
    root = Path(sys.executable).parent
    portable = os.environ.get("STUDIO_PORTABLE") == "1"
    folders = ("studio-peer-packages",) if portable else ("studio-phone-packages", "studio-peer-packages")
    paths = [str(root / name) for name in folders if (root / name).resolve() == root / name]
    return all((not portable and find_spec(name)) or PathFinder.find_spec(name, paths) for name in NAMES)


class Direct(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("Unexpected package redirect.")


def fetch(row, target):
    url = row["url"]
    if not re.fullmatch(r"https://files\.pythonhosted\.org/packages/[a-f0-9]{2}/[a-f0-9]{2}/"
                        r"[a-f0-9]{60}/[a-zA-Z0-9][a-zA-Z0-9._+-]+\.whl", url):
        raise ValueError("Invalid source.")
    client = request.build_opener(request.ProxyHandler({}), Direct)
    remaining = row["bytes"]
    if not 0 < remaining <= 64 * 1024**2:
        raise ValueError("Package size limit.")
    hasher = hashlib.sha256()
    with client.open(url, timeout=16) as response, target.open("xb") as out:
        if response.status != 200 or response.url != url:
            raise ValueError("Missing package.")
        while remaining:
            chunk = response.read(min(remaining, 512 * 1024))
            if not chunk:
                raise ValueError("Incomplete package.")
            hasher.update(chunk)
            out.write(chunk)
            remaining -= len(chunk)
        if response.read(1) or hasher.hexdigest() != row["sha256"]:
            raise ValueError("Invalid package digest.")


def unpack(file, root):
    with ZipFile(file) as package:
        if sum(item.file_size for item in package.infolist()) > 256 * 1024**2:
            raise ValueError("Unpacked dependency too large.")
        for item in package.infolist():
            rel = PurePosixPath(item.filename)
            if (not rel.parts or rel.is_absolute() or ".." in rel.parts or ":" in item.filename
                    or "\\" in item.filename or stat.S_ISLNK(item.external_attr >> 16)
                    or rel.suffix.lower() == ".pth" or any(p.endswith((".", " ")) for p in rel.parts)):
                raise ValueError("Unsupported wheel.")
            if item.is_dir():
                continue
            path = root.joinpath(*rel.parts)
            if not path.resolve().is_relative_to(root):
                raise ValueError("Unsafe path.")
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as output, package.open(item) as source:
                shutil.copyfileobj(source, output)


def validate_stage(folder):
    script = ("import sys; sys.path.insert(0,sys.argv[1]); import aiohttp, av; "
              "from aiortc import RTCIceTransportPolicy, RTCPeerConnection")
    child = subprocess.run([sys.executable, "-I", "-B", "-c", script, str(folder)],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=12, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if child.returncode:
        raise ValueError("Incomplete dependencies.")


def prepare():
    if ready():
        return {"ok": True}
    runtime = Path(sys.executable).parent
    destination = runtime / "studio-peer-packages"
    if (os.name != "nt" or os.environ.get("STUDIO_PORTABLE") != "1" or sys.version_info[:2] != (3, 13)
            or runtime.name.lower() != "runtime" or runtime.resolve() != runtime
            or runtime.parent != Path(__file__).resolve().parents[1] or os.path.lexists(destination)):
        raise WorkspaceError("Open the official Windows portable build.", "packages", 409)
    if not LOCK.acquire(blocking=False):
        raise WorkspaceError("Installation already running.", "busy", 409)
    try:
        with tempfile.TemporaryDirectory(dir=runtime, prefix=".peer-install-") as work:
            folder = Path(work) / "packages"
            folder.mkdir()
            rows = json.loads(MANIFEST.read_text(encoding="utf-8"))
            deadline = time.monotonic() + 140
            for index, row in enumerate(rows):
                if time.monotonic() >= deadline:
                    raise ValueError("Setup timeout.")
                file = Path(work) / f"{index}.whl"
                fetch(row, file)
                unpack(file, folder)
            validate_stage(folder)
            if os.path.lexists(destination):
                raise ValueError("Destination occupied.")
            folder.rename(destination)
            importlib.invalidate_caches()
        if not ready():
            raise ValueError("Missing dependencies.")
        return {"ok": True}
    except (OSError, ValueError, BadZipFile, RuntimeError, subprocess.SubprocessError):
        raise WorkspaceError("Could not verify or install WebRTC packages.", "packages", 503) from None
    finally:
        LOCK.release()

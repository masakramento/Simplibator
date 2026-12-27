"""Resumable installation of one approved, pinned ACE-Step checkpoint for local ComfyUI."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

from film_core import film_error


TOOL = "ace-step-15-turbo"
REPO = "Comfy-Org/ACE-Step-1.5"
REVISION = "371bb1680f8c88d8c1083f6ffb6330d3d55bff76"
NAME = "ace_step_1.5_turbo_aio.safetensors"
REMOTE = "checkpoints/" + NAME
BYTES = 10025478736
SHA256 = "67b0f43aa5c51c840bd0228e6a935d8ff416ec87e5df2fc0637da17a561252bc"
COMFY_NAME = "Simplibator-ACE-Step/" + NAME
SOURCE = f"https://huggingface.co/{REPO}"
MODEL_URL = f"{SOURCE}/resolve/{REVISION}/{REMOTE}"
ORIGINAL_LICENSE = "https://raw.githubusercontent.com/ace-step/ACE-Step-1.5/ca1e85fe9430179831e6bc6be790c332190a3866/LICENSE"
FILES = (
    (NAME, BYTES, SHA256, MODEL_URL),
    ("UPSTREAM-MIT.txt", 1064, "05a6bce42a62636d2cfb24139cc008b6b899754e244175814bb5dd2f4a485357", ORIGINAL_LICENSE),
    ("REPACKAGE-APACHE-2.0.txt",11358,"cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30",
     "https://www.apache.org/licenses/LICENSE-2.0.txt"),
    ("MODEL-CARD.md",5498,"632298ada1899b1547b060940a08f1d6d9fc1bd0336a121dec0687e4d1b28a59",
     f"{SOURCE}/resolve/{REVISION}/README.md"),
)
LOCK = threading.Lock()


def destination():
    import bridges
    models = Path(os.environ.get("STUDIO_ACE_MODELS") or bridges.MODEL_DIR)
    return models.absolute() / "checkpoints/Simplibator-ACE-Step"


def download_cache():
    return Path(os.environ.get("STUDIO_ACE_DOWNLOADS") or "C:/AI-Studio/engines/.ace-step-download").absolute()


def descriptor():
    entries = [{"name":n,"bytes":s,"sha256":h,"url":u} for n,s,h,u in FILES]
    result = {"id": TOOL, "name":"ACE-Step 1.5 Turbo · ComfyUI", "stages":["music"],
              "license":"ACE-Step model/code: MIT; Comfy-Org checkpoint: Apache-2.0",
              "requires":"ComfyUI native ACE-Step 1.5 and FFmpeg", "source":f"{SOURCE}/tree/{REVISION}",
              "notice":f"{SOURCE}/blob/{REVISION}/README.md", "revision":REVISION,
              "destination":str(destination()), "bytes":sum(item["bytes"] for item in entries), "files":entries}
    result["manifestSha256"] = hashlib.sha256(json.dumps(result,sort_keys=True).encode()).hexdigest()
    return result


@lru_cache(maxsize=32)
def file_hash(path, size, modified, changed, identity):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def verified(path, expected_size, expected_hash):
    try:
        if path.is_symlink() or not path.is_file():
            return False
        info=path.stat()
        return (info.st_size == expected_size and
                file_hash(path,info.st_size,info.st_mtime_ns,info.st_ctime_ns,info.st_ino) == expected_hash)
    except OSError:
        return False


def available():
    """Fast inventory for Studio's stage screen. Full hash verification happens before use."""
    folder=destination()
    try:
        receipt=folder/"install-receipt.json"
        if folder.is_symlink() or receipt.is_symlink() or receipt.stat().st_size > 8192:
            return False
        return json.loads(receipt.read_text(encoding="utf-8")) == install_identity(folder)
    except (OSError, ValueError):
        return False


def install_identity(folder):
    files={}
    for name,size,_,_ in FILES:
        path=folder/name
        stat=path.stat()
        if path.is_symlink() or not path.is_file() or stat.st_size!=size:
            raise ValueError("The installed ACE-Step files were changed.")
        files[name]=[stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns,stat.st_ino]
    return {"manifest":descriptor()["manifestSha256"], "files":files}


def verify_install():
    folder=destination()
    return not folder.is_symlink() and all(verified(folder/n,s,h) for n,s,h,_ in FILES)


def write_receipt(folder):
    with tempfile.NamedTemporaryFile(dir=folder,delete=False,mode="w",encoding="utf-8") as out:
        json.dump(install_identity(folder),out)
    os.replace(out.name,folder/"install-receipt.json")


def tool_catalog():
    return [dict(descriptor(), installed=available())]


class PublicCheckpoint:
    def __init__(self):
        self.lock=threading.Lock()
        self.url=None
        self.expires=0

    def location(self):
        # The client needs no HF token. Only accept this revision and official signed content hosts.
        from huggingface_hub import get_hf_file_metadata
        with self.lock:
            if not self.url or self.expires < time.monotonic():
                meta=get_hf_file_metadata(MODEL_URL,token=False,timeout=20)
                url=urlsplit(meta.location)
                if ((meta.commit_hash,meta.size,meta.etag) != (REVISION,BYTES,SHA256)
                        or url.scheme != "https" or url.username or url.password or url.port not in (None,443)
                        or not (url.hostname or "").endswith((".hf.co",".huggingface.co"))):
                    raise ValueError("The public ACE-Step checkpoint metadata changed.")
                self.url,self.expires=meta.location,time.monotonic()+900
            return self.url

    def renew(self):
        with self.lock:
            self.expires=0


def fetch_ranges(cache, target, progress):
    import requests
    origin=PublicCheckpoint()
    location=cache / "ranges" / SHA256
    location.mkdir(parents=True,exist_ok=True)
    if location.resolve() != cache.resolve() / "ranges" / SHA256:
        raise ValueError("The ACE-Step range directory points outside its approved cache.")
    chunk=24*1024*1024
    blocks=[(i, start, min(start+chunk,BYTES)-1) for i,start in enumerate(range(0,BYTES,chunk))]
    def part(spec):
        index,start,end=spec
        path=location / f"{index:04d}.part"
        size=end-start+1
        if path.is_symlink():
            raise ValueError("The ACE-Step download cache contains a link.")
        for attempt in range(6):
            present=path.stat().st_size if path.exists() else 0
            if present == size:
                return path
            if present > size:
                raise ValueError("An incomplete ACE-Step range has an unexpected length.")
            try:
                with requests.Session() as client:
                    client.trust_env=False
                    r=client.get(origin.location(),stream=True,allow_redirects=False,timeout=(12,35),
                                 headers={"Range":f"bytes={start+present}-{end}","Accept-Encoding":"identity"})
                    with r, path.open("ab") as output:
                        if r.status_code in (401,403):
                            origin.renew()
                        if r.status_code in (401,403,408,429) or 500 <= r.status_code <= 599:
                            raise OSError("The CDN asked to retry this block.")
                        if r.status_code!=206 or r.headers.get("Content-Range")!=f"bytes {start+present}-{end}/{BYTES}":
                            raise ValueError("The download server did not confirm the requested model range.")
                        for buf in r.iter_content(384*1024):
                            present+=len(buf)
                            if present>size:
                                raise ValueError("The model range response exceeded its approved size.")
                            output.write(buf)
                if present==size:
                    return path
            except (OSError,requests.RequestException):
                pass
            if attempt<5:
                time.sleep(min(8,2**attempt))
        raise ValueError("The model download paused. Retry to resume the verified ranges.")
    with ThreadPoolExecutor(max_workers=12) as pool, target.open("xb") as out:
        for i,path in enumerate(pool.map(part,blocks),1):
            with path.open("rb") as source:
                shutil.copyfileobj(source,out,2*1024*1024)
            if progress and (i % 20 == 0 or i == len(blocks)):
                progress(min(BYTES,i*chunk), BYTES)
    if not verified(target,BYTES,SHA256):
        # Corruption in a previously completed, same-sized block cannot be localized with a single
        # published file hash. Quarantine the ranges and begin a clean download on the next attempt.
        location.rename(location.with_name(SHA256+"-mismatch-"+uuid4().hex))
        raise ValueError("The assembled checkpoint failed SHA-256 verification. Old ranges were quarantined; retry the download.")
    return [location/f"{index:04d}.part" for index,_,_ in blocks]


def install_tool(tool_id, *, consent=False, expected_digest=None, progress=None):
    manifest=descriptor()
    if tool_id!=TOOL or consent is not True or expected_digest!=manifest["manifestSha256"]:
        raise film_error("Approve this exact ACE-Step package before installing.","stage_consent",403)
    from filelock import FileLock, Timeout
    from stage_advisor_install import fetch_file
    if not LOCK.acquire(blocking=False):
        raise film_error("The ACE-Step checkpoint is already being installed.","stage_install",409)
    try:
        folder=destination()
        if folder.parent.resolve() != folder.parents[1].resolve()/"checkpoints":
            raise film_error("The selected ComfyUI checkpoint directory is redirected outside the model root.","stage_install",409)
        if folder.exists() and verify_install():
            write_receipt(folder)
            return dict(manifest,installed=True,downloadedBytes=0)
        if folder.exists() or folder.is_symlink():
            raise film_error("The ACE-Step directory already contains unverified files.","stage_install",409)
        cache=download_cache();cache.mkdir(parents=True,exist_ok=True)
        folder.parent.mkdir(parents=True,exist_ok=True)
        if min(shutil.disk_usage(cache).free,shutil.disk_usage(folder.parent).free) < 2*BYTES:
            raise film_error("ACE-Step needs space for a verified download and temporary ranges.","stage_install",507)
        try:
            with FileLock(cache/"install.lock",timeout=0), tempfile.TemporaryDirectory(prefix=".ace-",dir=folder.parent) as tmp:
                staged=Path(tmp)/"package"
                staged.mkdir()
                # Check the tiny license files first. If publication fails, keep resumable ranges.
                for name,size,digest,uri in FILES[1:]:
                    fetch_file(staged/name,name,size,digest,source_url=uri)
                ready=cache / REMOTE
                ranges=[]
                if verified(ready,BYTES,SHA256):
                    try:
                        os.link(ready,staged/NAME)
                    except OSError:
                        shutil.copyfile(ready,staged/NAME)
                else:
                    ranges=fetch_ranges(cache,staged/NAME,progress)
                if not all(verified(staged/n,s,h) for n,s,h,_ in FILES):
                    raise ValueError("The complete ACE-Step archive failed integrity verification.")
                write_receipt(staged)
                staged.rename(folder)
                for part in ranges:
                    try:
                        part.unlink()
                    except OSError:
                        pass
        except Timeout:
            raise film_error("Another process is installing this checkpoint.","stage_install",409) from None
        except (OSError,ValueError) as error:
            raise film_error("ACE-Step installation interrupted. Existing files and resumable ranges were preserved. "
                             + (str(error) if type(error) is ValueError else ""), "stage_install",503) from None
        return dict(manifest,installed=True,downloadedBytes=manifest["bytes"])
    finally:
        LOCK.release()

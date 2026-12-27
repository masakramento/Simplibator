"""Verify the standalone Windows NF4 runtime packages before pip installs them into the engine folder."""
import hashlib
from importlib.metadata import distributions
import platform
import subprocess
import sys
import urllib.request
from zipfile import ZipFile
from functools import lru_cache


WHEELS=(
    ("peft-0.22.0-py3-none-any.whl",886740,"397f09710e3e1b6ad730211468839aa271732b51a50e99d4f44f2a6e8d9a9f0b",
     "https://files.pythonhosted.org/packages/60/f2/107e752b64f5636ff92aed4010bad2448d9dd15d9fcf6c1c01b1075dfd76/peft-0.22.0-py3-none-any.whl"),
    ("accelerate-1.16.0-py3-none-any.whl",389390,"180885b6d7b05a19dc2dd6f722c5ce930f615e81e9e5f79d3ca910ddb9e6859e",
     "https://files.pythonhosted.org/packages/29/8e/d77aa769cf76472ede10e73e5c27ed22587ff12091fdd7408bc390f41af7/accelerate-1.16.0-py3-none-any.whl"),
    ("bitsandbytes-0.50.2-py3-none-win_amd64.whl",39096375,"c697963c8fda3dcd0d7ebd9b5211ae4067feef7cd06e0350d4e816a434fe683d",
     "https://files.pythonhosted.org/packages/72/82/742dc27a1feab90c8f87f2ed14e6d72d05f9e1cf764b4d2ba30aa9b4a2cb/bitsandbytes-0.50.2-py3-none-win_amd64.whl"),
    ("diffusers-537887041938fc6fe61ad583c3ae77477c9ebac9.zip",15200872,"489f32e909a8644fd990a1d7d2aad4b004bd48358d1f57b86d7df9710938bad2",
     "https://codeload.github.com/huggingface/diffusers/zip/537887041938fc6fe61ad583c3ae77477c9ebac9"),
)
VERSIONS={"peft":"0.22.0","accelerate":"1.16.0","bitsandbytes":"0.50.2","diffusers":"0.42.0.dev0"}


def verified(path,size,digest):
    if path.is_symlink() or not path.is_file() or path.stat().st_size!=size:
        return False
    with path.open("rb") as source:
        return hashlib.file_digest(source,"sha256").hexdigest()==digest


@lru_cache(maxsize=8192)
def local_digest(path,size,mtime,ctime):
    del size,mtime,ctime
    with path.open("rb") as source:
        return hashlib.file_digest(source,"sha256").hexdigest()


@lru_cache(maxsize=8)
def package_entries(archive,sha,size,mtime):
    del mtime
    if not verified(archive,size,sha):
        raise ValueError("The verified NF4 package cache is missing or changed.")
    module=archive.name.split("-",1)[0]
    entries={}
    with ZipFile(archive) as package:
        for item in package.infolist():
            name=item.filename
            if item.is_dir():
                continue
            if archive.suffix==".zip":
                if "/src/diffusers/" not in name or name.endswith("/README.md"):
                    continue
                name="diffusers/"+name.split("/src/diffusers/",1)[1]
            elif not name.startswith(module+"/"):
                continue
            with package.open(item) as source:
                entries[name]=(item.file_size,hashlib.file_digest(source,"sha256").hexdigest())
    return entries


def verify_installed(folder):
    for name,size,sha,_ in WHEELS:
        archive=folder/"install-sources"/name
        entries=package_entries(archive,sha,size,archive.stat().st_mtime_ns)
        for relative,(length,expected) in entries.items():
            path=folder/"deps"/relative
            stat=path.stat()
            if (path.is_symlink() or path.resolve()!=path or stat.st_size!=length or
                    local_digest(path,length,stat.st_mtime_ns,stat.st_ctime_ns)!=expected):
                raise ValueError("The installed NF4 trainer runtime differs from its pinned distribution.")


def package_sources(folder):
    cache=folder/"install-sources"
    cache.mkdir(exist_ok=True)
    result=[]
    for name,size,sha,url in WHEELS:
        target=cache/name
        if not verified(target,size,sha):
            work=cache/("."+name+".download")
            with urllib.request.urlopen(url,timeout=90) as response,work.open("wb") as out:
                while piece:=response.read(1024**2):
                    out.write(piece)
                    if out.tell()>size:
                        raise ValueError("A trainer package exceeded its pinned size.")
            if not verified(work,size,sha):
                raise ValueError("A local trainer package failed verification.")
            work.replace(target)
        result.append(target)
    return result


def install_packages(folder):
    if sys.platform!="win32" or platform.machine().lower() not in ("amd64","x86_64"):
        raise ValueError("The reviewed local LTX trainer installer targets 64-bit Windows.")
    packages=package_sources(folder)
    deps=folder/"deps"
    current={pkg.metadata["Name"].lower():pkg.version for pkg in distributions(path=[str(deps)])} if deps.is_dir() else {}
    try:
        if any(current.get(k)!=v for k,v in VERSIONS.items()):
            raise ValueError("Different runtime versions.")
        verify_installed(folder)
    except (OSError,ValueError):
        subprocess.run([sys.executable,"-m","pip","install","--target",str(deps),"--upgrade","--no-index","--no-deps",
                        "--no-build-isolation",*[str(p) for p in packages]],check=True)
        verify_installed(folder)
    return deps

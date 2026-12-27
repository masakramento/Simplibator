"""Pinned LTX 2.5 NF4 training runtime. Inference and training use separate model formats."""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys

if __name__=="__main__":
    sys.path.insert(0,str(Path(__file__).resolve().parent))


REPOSITORY="AcademiaSD/LTX25-NF4-for-LoRA-Training"
REVISION="2f776d161fceb82eb6fbf064d1b4226ead652dcb"
TRAINER="3cbffbfa0877f19d4d0e54d70dc2e0ab1be4a6d7"
MANIFEST="812845d594c5cc742fa9674351e3ca3e9f832b0be4bb6eccede2df5144a7a73e"
TOTAL_BYTES=26343596027
COUNT=1686
SCRIPTS=("1_pre_cache_LTX25","2_train_lora_LTX25","block_swap","cache_names","file_transfer","gpu_stats","i18n",
         "lora_options","ltx25_model","preview_prompts","project_layout","settings_limits","text_io","training_metrics")
SCRIPT_DIGEST="df64d20b03a90c3e0b20086571d35842a922fa25773cc1c4e8de429584e9c7b2"
DIFFUSERS="537887041938fc6fe61ad583c3ae77477c9ebac9"
MODES={"sd15":{"model":"sd15","family":"sd15","steps":160,"rank":8,"resolution":384,"learningRate":.0003,"seed":42},
       "ltx25-nf4":{"model":"ltx25-nf4","family":"ltx25","steps":80,"rank":8,"resolution":384,"learningRate":.0001,"seed":42},
       "ltx25-distilled-nf4":{"model":"ltx25-distilled-nf4","family":"ltx25","steps":80,"rank":8,"resolution":384,"learningRate":.0001,"seed":42}}


def root():
    return Path(os.environ.get("STUDIO_TRAINING_NF4") or "C:/AI-Studio/engines/film-training/ltx25-nf4").resolve()


def inventory(entries):
    rows=[]
    for item in sorted(entries,key=lambda r:r["rfilename"]):
        name=item["rfilename"]
        relative=PurePosixPath(name)
        if relative.is_absolute() or ".." in relative.parts or "\\" in name or ":" in name:
            raise ValueError("Invalid training model manifest path.")
        rows.append((name,item["size"],item.get("lfs",{}).get("sha256") or item["blobId"]))
    checksum=hashlib.sha256("\n".join(f"{n}\t{s}\t{h}" for n,s,h in rows).encode()).hexdigest()
    if checksum!=MANIFEST or len(rows)!=COUNT or sum(s for _,s,_ in rows)!=TOTAL_BYTES:
        raise ValueError("The pinned training model manifest changed.")
    return rows


@lru_cache(maxsize=2048)
def _hash(path,size,mtime,ctime,inode,git_blob):
    del mtime,ctime,inode
    sha=hashlib.sha1() if git_blob else hashlib.sha256()
    if git_blob:
        sha.update(f"blob {size}\0".encode())
    with path.open("rb") as f:
        while piece:=f.read(4*1024**2):
            sha.update(piece)
    return sha.hexdigest()


def validate_weights(folder):
    entries=inventory(json.loads((folder/"upstream-files.json").read_text(encoding="utf8")))
    base=(folder/"models").resolve()
    for name,size,sha in entries:
        path=base/name
        if path.is_symlink() or path.resolve()!=path or not path.is_file():
            raise ValueError("A required training weight is unavailable.")
        stat=path.stat()
        if stat.st_size!=size or _hash(path,size,stat.st_mtime_ns,stat.st_ctime_ns,stat.st_ino,len(sha)==40)!=sha:
            raise ValueError("A required training weight changed.")


def validate_scripts(folder):
    scripts=folder/"trainer/scripts"
    lines=[]
    for name in SCRIPTS:
        path=scripts/(name+".py")
        if path.is_symlink() or path.resolve()!=path:
            raise ValueError("Invalid local trainer script path.")
        lines.append(name+":"+hashlib.sha256(path.read_bytes().replace(b"\r\n",b"\n")).hexdigest())
    if hashlib.sha256("\n".join(lines).encode()).hexdigest()!=SCRIPT_DIGEST:
        raise ValueError("The installed local trainer differs from its reviewed version.")


def status(full=False):
    folder=root()
    try:
        receipt=json.loads((folder/"verified-model.json").read_text(encoding="utf8"))
        if receipt.get("revision")!=REVISION or receipt.get("bytes")!=TOTAL_BYTES or receipt.get("files")!=COUNT:
            raise ValueError("Incomplete model verification.")
        for module in ("peft","bitsandbytes","accelerate","diffusers"):
            if not (folder/"deps"/module/"__init__.py").is_file():
                raise ValueError("The required local trainer dependencies are missing.")
        validate_scripts(folder)
        if full:
            from film_training_packages import verify_installed
            verify_installed(folder)
            validate_weights(folder)
    except (OSError,ValueError,TypeError,KeyError) as exc:
        if full:
            from film_training_models import fault
            raise fault("Install or repair the pinned LTX 2.5 NF4 local trainer and model files.","training_model",409) from exc
        return False
    return True


def install(distilled=False):
    """Operator-initiated public downloads only. The optimizer does not import this installation path."""
    import urllib.request
    from filelock import FileLock
    from huggingface_hub import snapshot_download
    from film_training_distilled import METADATA, build, status as local_status
    folder=root()
    folder.mkdir(parents=True,exist_ok=True)
    with FileLock(folder/".install.lock"):
        try:
            if (local_status if distilled else status)(full=True):
                return
        except (OSError,ValueError,TypeError,KeyError):
            pass
        request=f"https://huggingface.co/api/models/{REPOSITORY}/revision/{REVISION}?blobs=true"
        with urllib.request.urlopen(request,timeout=30) as response:
            entries=json.load(response)["siblings"]
        inventory(entries)
        (folder/"upstream-files.json").write_text(json.dumps(entries),encoding="utf8")
        src=folder/"trainer"
        if not src.exists():
            subprocess.run(["git","clone","--no-checkout","--filter=blob:none",
                            "https://github.com/AcademiaSD/AcademiaSD_LoRAlab-TrainerStudio.git",str(src)],check=True)
        subprocess.run(["git","-C",str(src),"checkout","--detach",TRAINER],check=True)
        validate_scripts(folder)
        from film_training_packages import install_packages
        install_packages(folder)
        snapshot_download(REPOSITORY,revision=REVISION,local_dir=folder/"models",token=False,max_workers=8,
                          allow_patterns=[*METADATA,"README.md","LICENSE"] if distilled else None)
        if distilled:
            build()
            return
        validate_weights(folder)
        output=folder/".verified-model.new"
        output.write_text(json.dumps({"revision":REVISION,"files":COUNT,"bytes":TOTAL_BYTES,"manifest":MANIFEST}),encoding="utf8")
        output.replace(folder/"verified-model.json")


if __name__=="__main__":
    if sys.argv[1:] in (["install"],["install-distilled"]):
        install(distilled=sys.argv[1]=="install-distilled")
    else:
        print("Use install-distilled for the installed NVFP4 base, or install for the full/dev NF4 checkpoint.")

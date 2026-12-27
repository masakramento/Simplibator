"""Pinned native training tools, model provenance and immutable project adapter lookup."""
from contextlib import contextmanager
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import time
from uuid import uuid4

from film_core import film_error, identifier


SD_NAME = "v1-5-pruned-emaonly-fp16.safetensors"
SD_HASH = "e9476a13728cd75d8279f6ec8bad753a66a1957ca375a1464dc63b37db6e3916"
SD_SIZE = 2132696762
SD_REVISION = "9cfd069101959ca3828bf9c04a4419870832b74f"
COMFY_REVISION = "989d93d0d968e704c589ce0146bb18c77f6b50cc"
TRAINER_HASH = "b95c59f1e7a0dc9e4ca2782377b571dc3ffe722d7d36eb08801526a9dfb34ae5"
LTX_TRAINER = "c3a7efb18256cba2d76cc32f5b47811d7c9ad642"
LTX_MODEL_REVISION = "69ecadd4932572caf956135d41cbcdbd697aa442"
LTX_DEV = "792a2bad501ca03262c0bc2ce7a2949e85b142ce18e30894aad5bc849c8e7584"
MAX_ADAPTER = 256 * 1024**2
RANKS = (2, 4, 8, 16)
# Both pinned LTX 2.5 checkpoints have 48 visual blocks, 32 heads of width 128 and 4096-wide context.
LTX_BLOCKS = 48
LTX_HEADS = 32
LTX_WIDTH = LTX_HEADS * 128
LTX_PROJECTION = re.compile(
    r"(diffusion_model\.transformer_blocks\.([0-9]|[1-4][0-9])\.attn[12]\.to_(q|k|v|out\.0|gate_logits))\.lora_([AB])\.weight"
)


def fault(message, code="training_invalid", status=422):
    return film_error(message,code,status)


def comfy_root():
    return Path(os.environ.get("STUDIO_TRAINING_COMFY") or
                "C:/AI-Studio/ComfyUI/ComfyUI_windows_portable/ComfyUI").resolve()


def sd_path():
    return comfy_root() / "models" / "checkpoints" / SD_NAME


def hash_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


@lru_cache(maxsize=64)
def _hash(path, size, mtime, change, inode):
    return hash_file(path)


def checked_hash(path):
    stat=path.stat()
    return _hash(path,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns,stat.st_ino)


def check_sd(*, full=False):
    base=sd_path()
    trainer=comfy_root()/"comfy_extras/nodes_train.py"
    try:
        if base.is_symlink() or base.stat().st_size!=SD_SIZE or not trainer.is_file():
            raise ValueError()
        if checked_hash(trainer)!=TRAINER_HASH or (full and checked_hash(base)!=SD_HASH):
            raise ValueError()
    except (ValueError,OSError) as exc:
        raise fault("Install the reviewed SD 1.5 FP16 checkpoint and compatible native ComfyUI trainer.",
                    "training_model",409) from exc
    return base


@lru_cache(maxsize=2)
def _device(window):
    try:
        exe=shutil.which("nvidia-smi")
        if exe:
            result=subprocess.run([exe,"--id=0","--query-gpu=name,memory.total,compute_cap","--format=csv,noheader,nounits"],
                                  capture_output=True,text=True,timeout=4,check=True,
                                  creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            name,memory,capability=result.stdout.strip().split(",")
            return {"name":name.strip(),"vramMiB":int(memory.strip()),"computeCapability":capability.strip(),
                    "available":float(capability)>=8}
    except (OSError,ValueError,subprocess.SubprocessError):
        pass
    return {"name":None,"vramMiB":None,"available":False}


def native_device():
    return _device(int(time.monotonic()//60)).copy()


def models():
    import film_training_nf4 as nf4
    import film_training_distilled as distilled
    device=native_device()
    installed_nf4=nf4.status() and device["available"]
    installed_distilled=distilled.status() and device["available"]
    try:
        check_sd()
        ready=device["available"]
    except Exception as exc:
        if getattr(exc,"code",None)!="training_model":
            raise
        ready=False
    return [
        {"id":"sd15","name":"Stable Diffusion 1.5 · character reference images","available":ready,
         "trainable":ready,"prepare":False,"family":"sd15","baseSha256":SD_HASH,"device":device,
         "defaults":{k:v for k,v in nf4.MODES["sd15"].items() if k!="family"},
         "engine":"ComfyUI TrainLoRA · AdamW","usage":"reference-images","license":"CreativeML Open RAIL-M",
         "source":f"https://huggingface.co/Comfy-Org/stable-diffusion-1.5/tree/{SD_REVISION}"},
        {"id":distilled.MODEL,"name":"LTX 2.5 · installed distilled base, local NF4 training","available":installed_distilled,
         "trainable":installed_distilled,"prepare":False,"family":"ltx25","device":device,"baseSha256":distilled.BASE,
         "defaults":{k:v for k,v in nf4.MODES[distilled.MODEL].items() if k!="family"},"usage":"video",
         "engine":"Native Comfy conditioning · AcademiaSD optimizer with NF4/RAM block swap","license":"LTX-2.x Community License",
         "setupCommand":"python tools/film_training_setup.py distilled",
         "reason":None if installed_distilled else "Prepare the local NF4 training representation and a BF16-capable CUDA GPU.",
         "source":f"https://github.com/AcademiaSD/AcademiaSD_LoRAlab-TrainerStudio/tree/{nf4.TRAINER}"},
        {"id":"ltx25-nf4","name":"LTX 2.5 · full/dev NF4 video character LoRA","available":installed_nf4,
         "trainable":installed_nf4,"prepare":False,"family":"ltx25","device":device,
         "defaults":{k:v for k,v in nf4.MODES["ltx25-nf4"].items() if k!="family"},"usage":"video",
         "engine":"AcademiaSD LoRAlab · NF4 block swap to RAM/SSD","baseSha256":nf4.MANIFEST,
         "setupCommand":"python tools/film_training_setup.py full-dev",
         "reason":None if installed_nf4 else "Optional separate full/dev NF4 model download (26.34 GB) and BF16-capable CUDA GPU.",
         "license":"LTX-2.x Community License","source":f"https://huggingface.co/{nf4.REPOSITORY}/tree/{nf4.REVISION}"},
        {"id":"ltx25","name":"LTX 2.5 · native video LoRA training kit","available":True,"trainable":False,
         "prepare":True,"family":"ltx25","baseSha256":LTX_DEV,"usage":"training-kit","device":device,
         "license":"LTX-2.x Community License","engine":"Lightricks ltx-trainer (Linux/CUDA)",
         "source":f"https://github.com/Lightricks/LTX-2/tree/{LTX_TRAINER}/packages/ltx-trainer",
         "requirement":"The official INT8 recipe targets a compatible Linux/CUDA host with about 32 GB VRAM."},
    ]


def tables(repo):
    with repo.store.connection() as con:
        con.executescript("""
            CREATE TABLE IF NOT EXISTS film_training_jobs (
                id TEXT PRIMARY KEY, character TEXT NOT NULL, revision TEXT NOT NULL,
                created TEXT NOT NULL, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS film_trained_adapters (
                id TEXT PRIMARY KEY, job TEXT NOT NULL UNIQUE, character TEXT NOT NULL,
                created TEXT NOT NULL, body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS film_training_kits (
                id TEXT PRIMARY KEY, character TEXT NOT NULL, created TEXT NOT NULL, body TEXT NOT NULL);
        """)


def projection_side(key, shape, rank, ltx):
    if ltx:
        match=LTX_PROJECTION.fullmatch(key)
        if not match or int(match[2])>=LTX_BLOCKS:
            raise ValueError()
        # Gate output has one value per attention head. Other projections use the full visual width.
        output_width=LTX_HEADS if match[3]=="gate_logits" else LTX_WIDTH
        down=match[4]=="A"
        if shape!=([rank,LTX_WIDTH] if down else [output_width,rank]):
            raise ValueError()
        return match[1],"down" if down else "up"
    for side,axis in (("down",0),("up",1)):
        suffix=f".lora_{side}.weight"
        if key.endswith(suffix):
            if len(shape)!=2 or shape[axis]!=rank:
                raise ValueError()
            return key.removesuffix(suffix),side
    if key.endswith(".alpha") and shape==[]:
        return None
    if key.endswith((".diff",".diff_b")) and len(shape)==1:
        return None
    raise ValueError()


def adapter_info(path, expected, rank):
    try:
        size=path.stat().st_size
        if (type(rank) is not int or rank not in RANKS or expected.get("studio.model") not in {"sd15","ltx25"}
                or path.is_symlink() or not path.is_file() or not 4096 <= size <= MAX_ADAPTER):
            raise ValueError()
        with path.open("rb") as file:
            header_size=struct.unpack("<Q",file.read(8))[0]
            if not 2 <= header_size <= min(size-8, 2*1024**2):
                raise ValueError()
            fields=json.loads(file.read(header_size))
        if not isinstance(fields,dict) or not isinstance(fields.get("__metadata__"),dict):
            raise ValueError()
        metadata=fields.pop("__metadata__")
        if (any(metadata.get(k)!=v for k,v in expected.items()) or
                any(metadata[k]!=str(rank) for k in ("studio.rank","ss_network_dim") if k in metadata)):
            raise ValueError()
        if not 2 <= len(fields) <= 6000:
            raise ValueError()
        intervals=[]
        pairs={"up":set(),"down":set()}
        ltx=expected.get("studio.model")=="ltx25"
        for key,values in fields.items():
            if (not key.startswith("diffusion_model.") or len(key)>240 or values["dtype"]!=("BF16" if ltx else "F16")
                    or not isinstance(values["shape"],list) or len(values["shape"])>5):
                raise ValueError()
            count=1
            for length in values["shape"]:
                if type(length) is not int or not 1 <= length <= 100000:
                    raise ValueError()
                count*=length
            first,last=values["data_offsets"]
            if type(first) is not int or type(last) is not int or first<0 or last-first!=2*count:
                raise ValueError()
            intervals.append((first,last))
            projection=projection_side(key, values["shape"], rank, ltx)
            if projection:
                layer,side=projection
                pairs[side].add(layer)
        intervals.sort()
        if not pairs["up"] or pairs["up"]!=pairs["down"]:
            raise ValueError()
        if ltx and len(pairs["up"])!=LTX_BLOCKS*2*5:
            raise ValueError()
        if intervals[0][0]!=0 or intervals[-1][1]!=size-8-header_size:
            raise ValueError()
        if any(a[1]!=b[0] for a,b in zip(intervals,intervals[1:])):
            raise ValueError()
        return {"bytes":size,"tensors":len(fields),"projections":len(pairs["up"]),"sha256":checked_hash(path)}
    except (OSError,ValueError,TypeError,KeyError,struct.error,OverflowError) as exc:
        raise fault("The trained safetensors adapter failed its model or integrity checks.","training_artifact") from exc


def metadata(character, revision, trigger, steps, model="sd15", training_model=None):
    from film_training_distilled import BASE,MODEL
    from film_training_nf4 import MANIFEST
    base=SD_HASH if model=="sd15" else (BASE if training_model==MODEL else MANIFEST)
    return {"format":"ltx25_lora" if model=="ltx25" else "pt","studio.model":model,
            "studio.base_sha256":base,"studio.character":character,
            "studio.dataset_revision":revision,"studio.trigger":trigger,"studio.steps":str(steps)}


def boundary_dir(base,name,create=False):
    path=base / name
    if path.is_symlink() or path.resolve()!=base.resolve()/name:
        raise fault("The Film training storage path could not be verified.","training_path")
    if create:
        path.mkdir(exist_ok=True)
    return path


def resolve_adapter(repo, adapter_id, model="sd15", character_id=None):
    identifier(adapter_id,"Select a trained adapter from this Film.")
    tables(repo)
    with repo.store.connection() as con:
        row=con.execute("SELECT body FROM film_trained_adapters WHERE id=?",(adapter_id,)).fetchone()
    if not row:
        raise fault("This trained adapter is unavailable in this Film.","training_adapter",404)
    item=json.loads(row["body"])
    if model!=item["model"] or (character_id is not None and character_id!=item["characterId"]):
        raise fault("The selected adapter does not match the character or generation model.","training_compatibility",409)
    path=repo.path(item["url"])
    wanted=metadata(item["characterId"],item["revision"],item["trigger"],item["steps"],item["model"],item.get("trainingModel"))
    info=adapter_info(path,wanted,item.get("rank"))
    if item["baseSha256"]!=wanted["studio.base_sha256"] or item["sha256"]!=info["sha256"]:
        raise fault("The registered character adapter changed on disk.","training_artifact")
    return {**item,"path":path}


@contextmanager
def comfy_adapter(repo, adapter_id, model="sd15", character_id=None):
    """Give one native Comfy request a verified ephemeral filename; its Studio original stays private and immutable."""
    item=resolve_adapter(repo,adapter_id,model,character_id)
    root=comfy_root()/"models/loras"
    root.mkdir(parents=True,exist_ok=True)
    scope=hashlib.sha256(str(repo.store.root.resolve()).encode()).hexdigest()[:24]
    container=boundary_dir(root,"Simplibator-Characters",True)
    parent=boundary_dir(container,scope,True)
    path=parent/(uuid4().hex+".safetensors")
    try:
        # A copy keeps possible edits by the external ComfyUI process away from the project original.
        with item["path"].open("rb") as source, path.open("xb") as output:
            shutil.copyfileobj(source,output,1024*1024)
        if hash_file(path)!=item["sha256"]:
            raise fault("The temporary Comfy adapter failed verification.","training_artifact")
        yield {**item,"comfyName":str(path.relative_to(root))}
    finally:
        path.unlink(missing_ok=True)

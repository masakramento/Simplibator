"""Asynchronous, cancellable project training jobs and adapter registration."""
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from uuid import uuid4

import bridges
from film_characters import CharacterLibrary
from film_core import identifier, integer
from film_training_data import prepare_samples, prepare_video_samples
from film_training_models import (COMFY_REVISION, RANKS, adapter_info, boundary_dir, check_sd, comfy_adapter,
                                 comfy_root, fault, metadata, models, native_device, resolve_adapter, tables)
from store import now
import film_training_nf4 as nf4
import film_training_distilled as distilled


TERMINAL={"completed","cancelled","failed","interrupted"}
ACTIVE={}
GUARD=threading.RLock()


def parameters(payload):
    model=payload.get("model","sd15")
    if not isinstance(model,str) or model not in nf4.MODES:
        raise fault("Choose an installed local training model or prepare an LTX training kit.","training_model",409)
    defaults=nf4.MODES[model]
    rank=payload.get("rank",defaults["rank"])
    size=payload.get("resolution",defaults["resolution"])
    rate=payload.get("learningRate",defaults["learningRate"])
    if type(rank) is not int or rank not in RANKS or type(size) is not int or size not in (256,384,512):
        raise fault("Choose a supported LoRA rank and image resolution.")
    if type(rate) not in (int,float) or not math.isfinite(rate) or not .00001 <= rate <= .002:
        raise fault("Set the learning rate between 0.00001 and 0.002.")
    return {"steps":integer(payload.get("steps",defaults["steps"]),1,1200,"Choose 1 to 1200 optimizer steps."),"rank":rank,
            "resolution":size,"learningRate":float(rate),
            "seed":integer(payload.get("seed",42),0,2147483647,"Enter a supported training seed.")}


def paths(repo):
    return boundary_dir(repo.store.root,"film-training",True)


def job_body(repo,key):
    identifier(key,"Select a training job from this Film.")
    with repo.store.connection() as con:
        row=con.execute("SELECT body FROM film_training_jobs WHERE id=?",(key,)).fetchone()
    if not row:
        raise fault("Training job not found in this Film.","training_job",404)
    return json.loads(row["body"])


def change(repo,key,**fields):
    with repo.store.connection() as con:
        con.execute("BEGIN IMMEDIATE")
        row=con.execute("SELECT body FROM film_training_jobs WHERE id=?",(key,)).fetchone()
        current=json.loads(row["body"])
        if current["state"] not in TERMINAL:
            current.update(fields,updated=now())
            con.execute("UPDATE film_training_jobs SET body=? WHERE id=?",(json.dumps(current),key))
    return current


def lease(repo,key):
    from filelock import FileLock
    folder=boundary_dir(paths(repo),"leases",True)
    return FileLock(folder/(key+".lock"),thread_local=False)


def job(repo,key):
    from filelock import Timeout
    tables(repo)
    item=job_body(repo,key)
    token=(repo.store.root.resolve(),key)
    with GUARD:
        if item["state"] in TERMINAL or token in ACTIVE:
            return item
    try:
        with lease(repo,key).acquire(timeout=0):
            return change(repo,key,state="interrupted",phase="interrupted",
                          error="The Studio process ended during training. Start a fresh job from the same revision.")
    except Timeout:
        return item


def view(repo):
    tables(repo)
    with repo.store.connection() as con:
        keys=[r["id"] for r in con.execute("SELECT id FROM film_training_jobs ORDER BY rowid DESC LIMIT 60")]
        adapters=[]
        for row in con.execute("SELECT body FROM film_trained_adapters ORDER BY rowid DESC"):
            record=json.loads(row["body"])
            adapters.append({"family":record["model"],"trainingModel":record["model"],**record})
        kits=[json.loads(r["body"]) for r in con.execute("SELECT body FROM film_training_kits ORDER BY rowid DESC LIMIT 20")]
    return {"models":models(),"jobs":[job(repo,key) for key in keys],"adapters":adapters,"packages":kits,
            "defaults":{"model":"sd15",**parameters({})}}


class Stopped(Exception):
    pass


def check_cancel(repo,key):
    if job_body(repo,key).get("cancelRequested"):
        raise Stopped()


def cancel(repo,key):
    current=job(repo,key)
    if current["state"] in TERMINAL:
        return current
    return change(repo,key,cancelRequested=True,phase="cancelling")


def start(repo,payload):
    allowed={"characterId","revision","model","steps","rank","resolution","learningRate","seed"}
    if not isinstance(payload,dict) or payload.keys()-allowed:
        raise fault("Choose training controls listed by Studio.")
    cfg=parameters(payload)
    model=payload.get("model","sd15")
    if model=="sd15":
        check_sd()
    elif not (distilled.status() if model==distilled.MODEL else nf4.status()):
        raise fault("Install the reviewed local LTX NF4 trainer and model first.","training_model",409)
    if not native_device()["available"]:
        raise fault("The reviewed trainer needs a CUDA GPU with BF16 support.", "training_device", 409)
    cid=identifier(payload.get("characterId"),"Choose a character from this Film.")
    rev=identifier(payload.get("revision"),"Select a fixed character dataset revision.")
    data=CharacterLibrary(repo).get(cid,rev)
    accepted=sum(row["state"]=="accepted" for row in data["items"])
    if not accepted:
        raise fault("Accept at least one image or video before starting training.","training_dataset")
    tables(repo)
    key=uuid4().hex
    token=(repo.store.root.resolve(),key)
    lock=lease(repo,key)
    stamp=now()
    entry={"id":key,"characterId":cid,"revision":rev,"name":data["name"],"trigger":data["trigger"],"model":model,
           "options":cfg,"steps":cfg["steps"],"step":0,"loss":None,"adapterId":None,"error":None,
           "state":"queued","phase":"queued","created":stamp,"updated":stamp,"acceptedSamples":accepted}
    with GUARD:
        lock.acquire(timeout=0)
        try:
            with repo.store.connection() as con:
                con.execute("BEGIN IMMEDIATE")
                records=con.execute("SELECT body FROM film_training_jobs WHERE character=? AND revision=?",(cid,rev))
                for record in records:
                    prior=json.loads(record["body"])
                    if prior["model"]==model and prior["options"]==cfg and prior["state"] not in TERMINAL and not prior.get("cancelRequested"):
                        # Repeated clicks on an active configuration share a single optimizer process.
                        current=prior
                        break
                else:
                    current=None
                if not current:
                    con.execute("INSERT INTO film_training_jobs VALUES (?,?,?,?,?)",(key,cid,rev,stamp,json.dumps(entry)))
            if current:
                lock.release()
                existing=job(repo,current["id"])
                if existing["state"]=="interrupted":
                    return start(repo,payload)
                return existing
            ACTIVE[token]=lock
            thread=threading.Thread(target=work,args=(repo,entry,lock),daemon=True,name="film-lora-"+key[:8])
            thread.start()
        except Exception:
            ACTIVE.pop(token,None)
            lock.release()
            raise
    return entry


def run_native(repo,item,workdir,spec):
    (workdir/"worker.json").write_text(json.dumps(spec,ensure_ascii=False),encoding="utf8")
    if nf4.MODES[item["model"]]["family"]=="ltx25":
        worker=Path(__file__).with_name("film_training_nf4_worker.py").resolve()
        for mode in ("precache","train"):
            run_process(repo,item,workdir,worker,[mode])
    else:
        worker=Path(__file__).with_name("film_training_native.py").resolve()
        run_process(repo,item,workdir,worker,[])


def worker_environment():
    from film_profile_runtime import worker_environment as local_environment
    env=local_environment()
    for key in ("STUDIO_TRAINING_COMFY","STUDIO_TRAINING_NF4"):
        if key in os.environ:
            env[key]=os.environ[key]
    env.update(HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",HF_HUB_DISABLE_TELEMETRY="1",
               HF_HUB_DISABLE_IMPLICIT_TOKEN="1",WANDB_MODE="disabled",TOKENIZERS_PARALLELISM="false",PYTHONUTF8="1")
    return env


def run_process(repo,item,workdir,worker,arguments):
    key=item["id"]
    with (workdir/"native.log").open("ab") as logfile:
        process=subprocess.Popen([sys.executable,"-I","-X","utf8",str(worker),str(workdir),*arguments,"--managed",str(os.getpid())],
                                 env=worker_environment(),cwd=workdir,stdin=subprocess.DEVNULL,stdout=logfile,stderr=logfile,
                                 creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        try:
            deadline=time.monotonic()+6*3600
            previous={}
            while process.poll() is None:
                check_cancel(repo,key)
                if time.monotonic()>deadline:
                    raise fault("The native training process exceeded the job limit.","training_timeout")
                try:
                    progress=json.loads((workdir/"progress.json").read_text(encoding="utf8"))
                    step=progress["step"]
                    if progress["phase"] not in ("loading","training","encoding","saving") or type(step) is not int or not 0<=step<=item["steps"]:
                        raise ValueError()
                    if progress!=previous:
                        change(repo,key,**{k:v for k,v in progress.items() if k in ("phase","step","loss","encoded","totalSamples")})
                        previous=progress
                except (FileNotFoundError,PermissionError):
                    pass
                time.sleep(.35)
            check_cancel(repo,key)
            if process.returncode:
                text=log_tail(workdir/"native.log",6000).decode("utf8","replace")
                if "out of memory" in text.lower():
                    raise fault("CUDA ran out of memory. Reduce rank or resolution and close competing GPU jobs.","training_memory")
                raise fault("The local trainer failed during "+(previous or {"phase":"startup"})["phase"]+
                            ". Check the native worker log in this project's training folder.","training_native")
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(8)


def log_tail(path, limit):
    with path.open("rb") as inp:
        inp.seek(0,os.SEEK_END)
        inp.seek(max(0,inp.tell()-limit))
        return inp.read(limit)


@contextmanager
def gpu_slot(repo,key):
    from filelock import FileLock, Timeout
    disk=FileLock(Path(tempfile.gettempdir())/"Simplibator-local-training-GPU.lock")
    while True:
        check_cancel(repo,key)
        try:
            disk.acquire(timeout=.3)
            break
        except Timeout:
            continue
    try:
        while not bridges.GPU_LOCK.acquire(timeout=.3):
            check_cancel(repo,key)
        try:
            check_cancel(repo,key)
            yield
        finally:
            bridges.GPU_LOCK.release()
    finally:
        disk.release()


def work(repo,item,lock):
    key=item["id"]
    scratch=None
    try:
        with tempfile.TemporaryDirectory(prefix=".native-"+key[:8]+"-",dir=paths(repo)) as temp:
            scratch=Path(temp)
            dataset=CharacterLibrary(repo).dataset(item["characterId"],item["revision"])
            def tick(): check_cancel(repo,key)
            change(repo,key,state="running",phase="preparing")
            cfg=item["options"]
            family=nf4.MODES[item["model"]]["family"]
            ltx=family=="ltx25"
            local_base=item["model"]==distilled.MODEL
            encoder=bridges.executable("FFmpeg","ffmpeg.exe")
            prepare=prepare_video_samples if ltx else prepare_samples
            samples,used=prepare(dataset,scratch,cfg["resolution"],encoder,tick)
            meta=metadata(item["characterId"],item["revision"],item["trigger"],cfg["steps"],family,item["model"])
            license_name="LTX-2.x Community License" if ltx else "CreativeML Open RAIL-M"
            license_url=("https://github.com/Lightricks/LTX-2/blob/c3a7efb18256cba2d76cc32f5b47811d7c9ad642/LICENSE-2_x"
                         if ltx else "https://huggingface.co/spaces/CompVis/stable-diffusion-license")
            meta.update({"studio.rank":str(cfg["rank"]),"studio.base_license":license_name,"studio.base_license_url":license_url})
            spec={"options":cfg,"samples":samples,"metadata":meta}
            if ltx:
                (distilled.status if local_base else nf4.status)(full=True)
                spec.update(nf4=str(nf4.root()),distilled=local_base,ffmpeg=str(encoder) if encoder else None)
            else:
                spec.update(checkpoint=str(check_sd(full=True)),comfy=str(comfy_root()))
            images=sum(s.get("frames",1)==1 for s in samples)
            change(repo,key,phase="waiting-gpu",trainingImages=images,trainingClips=len(samples)-images,
                   trainingSamples=len(samples),validationSamples=len(dataset.get("validationItems",[])))
            try:
                with gpu_slot(repo,key):
                    change(repo,key,phase="loading")
                    run_native(repo,item,scratch,spec)
            except Exception:
                log=scratch/"native.log"
                if log.is_file():
                    notes=boundary_dir(paths(repo),"diagnostics",True)
                    (notes/(key+".log")).write_bytes(log_tail(log,32768))
                raise
            check_cancel(repo,key)
            result=json.loads((scratch/"result.json").read_text(encoding="utf8"))
            source=scratch/"adapter.safetensors"
            info=adapter_info(source,meta,cfg["rank"])
            if result["steps"]!=cfg["steps"] or info["tensors"]!=result["tensors"]:
                raise fault("The optimization receipt and trained weights disagree.","training_artifact")
            aid=uuid4().hex
            out=scratch/"publish"
            out.mkdir()
            source.replace(out/"adapter.safetensors")
            record={"id":aid,"jobId":key,"characterId":item["characterId"],"revision":item["revision"],"name":item["name"],
                    "model":family,"family":family,"trainingModel":item["model"],"baseSha256":meta["studio.base_sha256"],
                    "baseHashType":"manifest-sha256" if ltx and not local_base else "file-sha256",
                    "trainerRevision":nf4.TRAINER if ltx else COMFY_REVISION,"trigger":item["trigger"],
                    "steps":cfg["steps"],"rank":cfg["rank"],"resolution":cfg["resolution"],"seed":cfg["seed"],
                    "learningRate":cfg["learningRate"],"created":now(),
                    "license":license_name,"licenseUrl":license_url,
                    "usage":"video" if ltx else "reference-images","url":f"/media/{aid}/adapter.safetensors",**info}
            proof={**record,"sampleManifest":used,"validationItems":[{"id":s["id"],"sha256":s["sha256"]} for s in dataset.get("validationItems",[])],
                   "lossHistory":result["losses"],"gpu":result["gpu"],"peakMemoryBytes":result["peakMemoryBytes"],
                   "torchVersion":result["torchVersion"],"optimizer":"PagedAdamW8bit" if ltx else "AdamW","gradientCheckpointing":True,
                   "modelTrainingDtype":"NF4 frozen/BF16" if ltx else "bf16","adapterFileDtype":"bf16" if ltx else "fp16",
                   "trainingImages":images,"trainingClips":len(samples)-images,"trainingSamples":len(samples)}
            if ltx:
                proof.update(residency="VRAM-aware block swap to RAM/SSD",audioTraining=False)
                if local_base:
                    proof.update(baseFile=distilled.FILES["transformer"][0],conditioning="Installed Comfy LTX encoder and VAE",
                                 derivedTrainingSha256=json.loads((nf4.root()/"distilled/ready.json").read_text("utf8"))["digest"])
                else:
                    proof.update(baseRevision=nf4.REVISION)
            (out/"training-receipt.json").write_text(json.dumps(proof,ensure_ascii=False,indent=2),encoding="utf8")
            record["receiptUrl"]=f"/media/{aid}/training-receipt.json"
            with repo.store.connection() as con:
                con.execute("BEGIN IMMEDIATE")
                current=json.loads(con.execute("SELECT body FROM film_training_jobs WHERE id=?",(key,)).fetchone()["body"])
                if current.get("cancelRequested"):
                    raise Stopped()
                con.execute("INSERT INTO film_trained_adapters VALUES (?,?,?,?,?)",
                            (aid,key,item["characterId"],record["created"],json.dumps(record,ensure_ascii=False)))
                current.update(state="completed",phase="completed",step=cfg["steps"],loss=result["losses"][-1],encoded=len(samples),
                               adapterId=aid,updated=now(),peakMemoryBytes=result["peakMemoryBytes"])
                con.execute("UPDATE film_training_jobs SET body=? WHERE id=?",(json.dumps(current,ensure_ascii=False),key))
                out.rename(repo.store.media/aid)
    except Stopped:
        change(repo,key,state="cancelled",phase="cancelled",error=None)
    except Exception as error:
        message=str(error) if getattr(error,"code",None) else "Training could not finish. Review the local runtime and dataset."
        change(repo,key,state="failed",phase="failed",error=message[:400])
    finally:
        with GUARD:
            ACTIVE.pop((repo.store.root.resolve(),key),None)
            lock.release()

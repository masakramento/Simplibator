"""Reviewed Irish CTC decoder and speech-activity gate for Gaeilge."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from film_core import film_error
from film_clip_audio_download import download_weights
from film_clip_audio_engine import VAD,descriptor,install
from film_clip_audio_process import run_cpu
from film_clip_audio_vad import speech_spans,vad_root
from stage_advisor_install import complete,fetch_file


def spec():
    return json.loads(Path(__file__).with_name("film_clip_audio_irish_manifest.json").read_text(encoding="utf-8"))


def destination():
    return Path(os.environ.get("STUDIO_CLIP_IRISH") or "C:/AI-Studio/engines/clip-asr-blas-irish").absolute()


def irish_status():
    raw=spec()
    root=destination()
    runtime=all(importlib.util.find_spec(k) for k in ("torch","transformers","safetensors","numpy"))
    clean=root.is_dir() and root.resolve()==root
    if clean:
        try:
            clean={p.name for p in root.iterdir()}=={f["name"] for f in raw["files"]}
        except OSError:
            clean=False
    model_ok=bool(clean and complete(root,raw["files"]))
    model_bytes=sum(f["bytes"] for f in raw["files"])
    gate=descriptor(VAD)
    gate_root=vad_root()
    return {**{k:raw[k] for k in ("id","name","modelRevision","source")},
            "license":"Apache-2.0 · Blas-IE weights; MIT · Silero VAD and whisper.cpp",
            "destination":str(root),"vadDestination":gate["destination"],"activeVadDestination":str(gate_root) if gate_root else None,
            "device":"cpu","languages":["ga"],"compatible":bool(runtime and gate["compatible"]),
            "runtime":"PyTorch, Transformers Wav2Vec2ForCTC, safetensors and ggml Silero VAD",
            "installed":bool(runtime and model_ok and gate_root),"modelInstalled":model_ok,"vadInstalled":bool(gate_root),
            "modelBytes":model_bytes,"vadDownloadBytes":gate["downloadBytes"],"downloadBytes":model_bytes+gate["downloadBytes"],
            "remainingBytes":(0 if model_ok else model_bytes)+(0 if gate_root else gate["downloadBytes"]),
            "vadRevision":gate["modelRevision"],"vadManifestSha256":gate["manifestSha256"],
            "manifestSha256":hashlib.sha256(json.dumps([raw,str(root),gate["manifestSha256"]],sort_keys=True).encode()).hexdigest()}


def install_model(root,raw,info,progress):
    if root.exists() or root.is_symlink():
        raise film_error("The Irish model destination contains a different installation.","clip_audio_install",409)
    if shutil.disk_usage(root.parent).free<2*info["modelBytes"]+32*1024**2:
        raise film_error("Free disk space for the Irish speech model.","clip_audio_install",422)
    with TemporaryDirectory(prefix=".clip-irish-",dir=root.parent) as folder:
        package=Path(folder)/"model"
        package.mkdir()
        done=0
        for item in raw["files"]:
            target=package/item["name"]
            if item["bytes"]>=16*1024**2:
                download_weights(item,target,root.parent/".clip-audio-ranges",
                                 lambda count,total: progress(done+count,info["remainingBytes"]) if progress else None)
            else:
                fetch_file(target,item["name"],item["bytes"],item["sha256"],source_url=item["url"])
            done+=item["bytes"]
            if progress:
                progress(done,info["remainingBytes"])
        if not complete(package,raw["files"]):
            raise film_error("The downloaded Irish model failed hash verification.","clip_audio_install",422)
        os.rename(package,root)


def irish_install(expected_digest,consent,progress=None):
    from filelock import FileLock,Timeout
    info=irish_status()
    if consent is not True or expected_digest!=info["manifestSha256"]:
        raise film_error("Approve the reviewed Irish acoustic model and Silero voice detector.","clip_audio_consent",403)
    if not info["compatible"]:
        raise film_error("Install Studio's Windows x64 CPU runtime with PyTorch, Transformers and safetensors.","clip_audio_install",422)
    root=destination()
    root.parent.mkdir(parents=True,exist_ok=True)
    if root.parent.resolve()!=root.parent:
        raise film_error("The Irish speech package must use a local engine directory.","clip_audio_install",422)
    try:
        with FileLock(str(root.parent/(root.name+".install.lock")),timeout=1):
            info=irish_status()
            if not info["modelInstalled"]:
                install_model(root,spec(),info,progress)
            if not info["vadInstalled"]:
                initial=0 if info["modelInstalled"] else info["modelBytes"]
                def detector_progress(received,total):
                    if progress:
                        progress(initial+received,info["remainingBytes"])
                install(info["vadManifestSha256"],True,detector_progress,engine=VAD)
    except Timeout:
        raise film_error("An Irish speech model installation is already running.","clip_audio_install",409) from None
    return irish_status()


def recognize_irish(wav,work,selected):
    if not irish_status()["installed"]:
        raise film_error("Install the Irish acoustic model and voice detector first.","clip_audio_missing",409)
    start=selected["startMs"]
    length=selected["endMs"]-start
    began=time.monotonic()
    output=work/"irish.json"
    env={k:v for k,v in os.environ.items() if k.upper() in {"SYSTEMROOT","WINDIR","TEMP","TMP","PATH","LOCALAPPDATA","USERPROFILE","APPDATA"}}
    env.update(HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",OMP_NUM_THREADS="4",MKL_NUM_THREADS="4",CUDA_VISIBLE_DEVICES="-1")
    cmd=[sys.executable,"-I","-X","utf8",str(Path(__file__).with_name("film_clip_audio_irish_worker.py")),
         str(destination()),str(wav),str(output)]
    try:
        spans,vad_sha,vad_usage=speech_spans(vad_root(),wav,work,length)
        raw_bytes=b"[]"
        usage=vad_usage
        if spans:
            usage=run_cpu(cmd,work,env,min(3600,120+length*.006))
            if usage["exitCode"] or not output.is_file() or output.stat().st_size>2*1024**2:
                raise ValueError()
            raw_bytes=output.read_bytes()
        lines=json.loads(raw_bytes)
        seen=[c for c in lines if any(c["endMs"]>lo and c["startMs"]<hi for lo,hi in spans)]
    except (OSError,ValueError,TypeError,KeyError,subprocess.TimeoutExpired):
        raise film_error("The local Irish speech detector or acoustic model could not complete the selected audio.","clip_audio_asr",422) from None
    runtime={"device":"cpu","wallSeconds":round(time.monotonic()-began,3)}
    samples=[vad_usage,usage] if spans else [vad_usage]
    if all("peakRssBytesSampled" in i for i in samples):
        runtime.update(peakRssBytesSampled=max(i["peakRssBytesSampled"] for i in samples),
                       cpuSecondsSampled=round(sum(i["cpuSecondsSampled"] for i in samples),3),samplingMs=120)
    return {"$runtime":runtime,"$sourceEvidence":{"format":"silero-vad-and-blas-ctc","clock":"selection-start-ms",
             "decoderRan":bool(spans),"vadSha256":vad_sha,"outputSha256":hashlib.sha256(raw_bytes).hexdigest(),"segments":lines},
            "language":"ga" if seen else None,"outcome":"speech" if seen else "no-speech",
            "segments":[{"startMs":start+c["startMs"],"endMs":min(selected["endMs"],start+c["endMs"]),"text":c["text"]} for c in seen]}


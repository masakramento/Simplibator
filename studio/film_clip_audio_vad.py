"""Run the reviewed native Silero voice-activity gate for local CPU recognizers."""
import hashlib
import os
from pathlib import Path
import re

from film_clip_audio_engine import PARAKEET,VAD,destination,installed
from film_clip_audio_process import run_cpu


def vad_root():
    for engine in (VAD,PARAKEET):
        if installed(engine):
            return destination(engine)
    return None


def worker_env(root):
    env={key:value for key,value in os.environ.items() if key.upper() in {"SYSTEMROOT","WINDIR","TEMP","TMP"}}
    env["PATH"]=os.pathsep.join([str(root),str(Path(env.get("SYSTEMROOT","C:/Windows"))/"System32")])
    return env


def parse_vad(raw,duration_ms):
    text=raw.decode("utf-8")
    count=re.search(r"Detected (\d+) speech segments",text)
    rows=re.findall(r"(?m)^Speech segment (\d+): start = (\d+(?:\.\d+)?), end = (\d+(?:\.\d+)?)",text)
    if not count or int(count.group(1))!=len(rows) or len(rows)>2000:
        raise ValueError("Invalid VAD report.")
    result=[]
    for i,(number,first,last) in enumerate(rows):
        if int(number)!=i:
            raise ValueError("Invalid native VAD segment number.")
        start=max(round(float(first)*10),result[-1][1] if result else 0)
        end=min(duration_ms,round(float(last)*10))
        if start<end:
            result.append((start,end))
    return result


def speech_spans(root,wav,work,duration_ms):
    command=[root/"whisper-vad-speech-segments.exe","-vm",root/"ggml-silero-v6.2.0.bin","-f",wav,
             "-t",str(max(1,min(4,os.cpu_count() or 1))),"-vt","0.55","-vspd","250","-vsd","500","-vp","100","-vmsd","20","-np"]
    vad=work/"speech-intervals.txt"
    with vad.open("xb") as out:
        usage=run_cpu(command,work,worker_env(root),min(120,20+duration_ms/1000),output=out)
    if usage["exitCode"] or vad.stat().st_size>350000:
        raise ValueError("Local speech activity processing failed.")
    trace=vad.read_bytes()
    return parse_vad(trace,duration_ms),hashlib.sha256(trace).hexdigest(),usage

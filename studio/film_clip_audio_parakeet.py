"""CPU-only language-automatic NVIDIA Parakeet decoding guided by local Silero speech intervals."""
import hashlib
import json
import os
import subprocess
import time
import wave

from film_core import film_error
from film_clip_audio_engine import PARAKEET,destination,installed,manifest
from film_clip_audio_process import run_cpu
from film_clip_audio_vad import speech_spans,worker_env


def recognize_parakeet(wav,work,selected,lang):
    if not installed(PARAKEET):
        raise film_error("Install the local Parakeet and Silero CPU pack first.","clip_audio_missing",409)
    root=destination(PARAKEET)
    spec=manifest(PARAKEET)
    env=worker_env(root)
    threads=str(max(1,min(4,os.cpu_count() or 1)))
    clip_ms=selected["endMs"]-selected["startMs"]
    began=time.monotonic()
    deadline=began+min(3600,90+8*clip_ms/1000)
    cpu=peak=0
    evidence=[]
    cues=[]
    try:
        with wave.open(str(wav),"rb") as source:
            if (source.getnchannels(),source.getsampwidth(),source.getframerate())!=(1,2,16000):
                raise ValueError()
            spans,trace_hash,usage=speech_spans(root,wav,work,min(clip_ms,round(source.getnframes()/16)))
            cpu+=usage.get("cpuSecondsSampled",0)
            peak=usage.get("peakRssBytesSampled",0)
            for left,right in spans:
                if time.monotonic()>=deadline:
                    raise ValueError("Recognition deadline exceeded.")
                # One source and one decoded text in the private staging directory at a time.
                excerpt=work/"parakeet-input.wav"
                with wave.open(str(excerpt),"wb") as dest:
                    dest.setparams((1,2,16000,0,"NONE",""))
                    source.setpos(left*16)
                    dest.writeframes(source.readframes((right-left)*16))
                output=work/"parakeet"
                txt=output.with_suffix(".txt")
                command=[root/"parakeet-cli.exe","-m",root/spec["files"][0]["name"],"-f",excerpt,"-ng","-t",threads,
                         "-otxt","-of",output,"-np"]
                usage=run_cpu(command,work,env,min(deadline-time.monotonic(),35+7*(right-left)/1000))
                if usage["exitCode"] or not txt.is_file() or txt.stat().st_size>20000:
                    raise ValueError()
                data=txt.read_bytes()
                txt.unlink()
                words=" ".join(data.decode("utf-8").split())
                evidence.append({"startMs":left,"endMs":right,"text":words,"outputSha256":hashlib.sha256(data).hexdigest()})
                if words and any(c.isalpha() for c in words):
                    cues.append({"startMs":left+selected["startMs"],"endMs":right+selected["startMs"],"text":words})
                cpu+=usage.get("cpuSecondsSampled",0)
                peak=max(peak,usage.get("peakRssBytesSampled",0))
    except (OSError,ValueError,wave.Error,subprocess.TimeoutExpired):
        raise film_error("The local Parakeet or Silero processor could not complete the selected soundtrack.",
                         "clip_audio_asr",422) from None
    runtime={"wallSeconds":round(time.monotonic()-began,3),"device":"cpu"}
    if peak:
        runtime.update(cpuSecondsSampled=round(cpu,3),peakRssBytesSampled=peak,samplingMs=120)
    raw={"format":"silero-vad-and-parakeet-text","clock":"selection-start-ms","segments":evidence,
         "vadSha256":trace_hash}
    raw["outputSha256"]=hashlib.sha256(json.dumps(raw,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return {"$runtime":runtime,"$sourceEvidence":raw,"language":lang if cues and lang!="auto" else None,
            "outcome":"speech" if cues else "no-speech","segments":cues}

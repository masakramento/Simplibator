"""Install and execute the pinned offline CPU speech recognizer for Music Video."""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
from tempfile import TemporaryDirectory
from urllib import parse, request
import zipfile

from film_core import film_error
from film_clip_audio_download import download_weights
from film_clip_audio_process import run_cpu
from stage_advisor_install import complete, fetch_file


WHISPER="whisper-small-cpu"
PARAKEET="parakeet-eu-cpu"
VAD="silero-vad-cpu"
NATIVE={
    VAD:(None,"STUDIO_CLIP_VAD","clip-asr-silero-b5907"),
    WHISPER:("film_clip_audio_manifest.json","STUDIO_CLIP_WHISPER","clip-asr-whisper-b5907-small-q5"),
    PARAKEET:("film_clip_audio_parakeet_manifest.json","STUDIO_CLIP_PARAKEET","clip-asr-parakeet-b5907-q4k"),
}


def destination(engine=WHISPER):
    _,setting,folder=NATIVE[engine]
    return Path(os.environ.get(setting) or Path("C:/AI-Studio/engines")/folder).absolute()


@lru_cache(maxsize=3)
def manifest(engine=WHISPER):
    if engine==VAD:
        raw=manifest(PARAKEET)
        return {**{key:raw[key] for key in ("release","runtimeRevision","vadRevision","archive")},
                "id":VAD,"name":"Silero VAD · ggml CPU","license":"MIT · Silero VAD and whisper.cpp",
                "modelRevision":raw["vadRevision"],"files":[f for f in raw["files"]
                    if f["name"] in ("ggml-silero-v6.2.0.bin","silero-vad-LICENSE.txt","whisper-cpp-LICENSE.txt")],
                "members":[f for f in raw["members"] if not f["name"].startswith("parakeet")]}
    filename=NATIVE[engine][0]
    return json.loads(Path(__file__).with_name(filename).read_text(encoding="utf-8"))


def descriptor(engine=WHISPER):
    spec=manifest(engine)
    info={key:spec[key] for key in ("id","name","license","release","runtimeRevision","modelRevision","vadRevision")}
    info.update(destination=str(destination(engine)),compatible=os.name=="nt" and platform.machine().lower() in {"amd64","x86_64"},
                downloadBytes=spec["archive"]["bytes"]+sum(f["bytes"] for f in spec["files"]),
                installedBytes=sum(f["bytes"] for f in [*spec["members"],*spec["files"]]),
                source="https://github.com/ggml-org/whisper.cpp/releases/tag/"+spec["release"],
                modelSource=spec["files"][0]["url"],vadSource=next(f["url"] for f in spec["files"] if f["name"]=="ggml-silero-v6.2.0.bin"),device="cpu")
    source_model=next((item for item in spec["files"] if item["name"]=="NVIDIA-MODEL-CARD.md"),None)
    if source_model:
        info["sourceModelRevision"]=source_model["url"].split("/resolve/",1)[1].split("/",1)[0]
    info["manifestSha256"]=hashlib.sha256(json.dumps([spec,info["destination"]],sort_keys=True).encode()).hexdigest()
    return info


def installed(engine=WHISPER):
    root=destination(engine)
    if not root.is_dir() or root.is_symlink() or root.resolve()!=root:
        return False
    entries=manifest(engine)["members"]+manifest(engine)["files"]
    try:
        if {p.name for p in root.iterdir()}!={f["name"] for f in entries}:
            return False
    except OSError:
        return False
    return complete(root,entries)


def status(engine=WHISPER):
    return {**descriptor(engine),"installed":installed(engine)}


class ReleaseRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url=parse.urlsplit(newurl)
        if url.scheme!="https" or url.username or url.password or url.port not in (None,443) or url.hostname not in {
                "github.com","release-assets.githubusercontent.com","objects.githubusercontent.com"}:
            raise film_error("The official speech runtime redirected outside its release hosts.","clip_audio_install",502)
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def fetch_archive(target,spec):
    client=request.build_opener(request.ProxyHandler({}),ReleaseRedirect())
    with client.open(request.Request(spec["url"],headers={"Accept-Encoding":"identity"}),timeout=45) as response:
        data=response.read(spec["bytes"]+1)
    if len(data)!=spec["bytes"] or hashlib.sha256(data).hexdigest()!=spec["sha256"]:
        raise film_error("The Whisper CPU archive failed its verification.","clip_audio_install",422)
    with target.open("xb") as out:
        out.write(data)


def copy_reviewed(cache,target,item):
    """An internal offline cache may supply bytes, never a checksum or destination. HTTP accepts no paths."""
    src=(cache or {}).get(item["name"])
    if src is None:
        return False
    src=Path(src)
    if src.is_symlink() or not src.is_file() or src.stat().st_size!=item["bytes"]:
        raise film_error("Cached speech installer bytes do not match their manifest.","clip_audio_install",422)
    digest=hashlib.sha256()
    received=0
    with src.open("rb") as stream, target.open("xb") as out:
        while block:=stream.read(1024**2):
            received+=len(block)
            if received>item["bytes"]:
                raise film_error("Cached speech installer bytes exceed their manifest.","clip_audio_install",422)
            digest.update(block)
            out.write(block)
    if digest.hexdigest()!=item["sha256"]:
        raise film_error("Cached speech installer bytes failed verification.","clip_audio_install",422)
    return True


def install(expected_digest,consent,progress=None,*,engine=WHISPER,verified_cache=None):
    from filelock import FileLock, Timeout
    info=descriptor(engine)
    if consent is not True or expected_digest!=info["manifestSha256"]:
        raise film_error("Approve the reviewed local speech package before installing it.","clip_audio_consent",403)
    if not info["compatible"]:
        raise film_error("This pinned CPU package requires 64-bit Windows.","clip_audio_install",422)
    root=destination(engine)
    root.parent.mkdir(parents=True,exist_ok=True)
    if root.parent.resolve()!=root.parent:
        raise film_error("Choose a local speech installation directory without redirected components.","clip_audio_install",422)
    spec=manifest(engine)
    try:
        with FileLock(str(root.parent/(root.name+".install.lock")),timeout=1):
            if installed(engine):
                return status(engine)
            if root.exists() or root.is_symlink():
                raise film_error("The speech destination contains a different or incomplete installation.","clip_audio_install",409)
            if shutil.disk_usage(root.parent).free < info["downloadBytes"]+info["installedBytes"]+16*1024**2:
                raise film_error("Free disk space for the speech package and its temporary download.","clip_audio_install",422)
            with TemporaryDirectory(prefix=".clip-speech-",dir=root.parent) as local:
                stage=Path(local)
                packaged=stage/"package"
                packaged.mkdir()
                arch=stage/"release.zip"
                if not copy_reviewed(verified_cache,arch,spec["archive"]):
                    fetch_archive(arch,spec["archive"])
                done=spec["archive"]["bytes"]
                if progress:
                    progress(done,info["downloadBytes"])
                with zipfile.ZipFile(arch) as z:
                    for member in spec["members"]:
                        info_member=z.getinfo(member["member"])
                        if info_member.file_size!=member["bytes"]:
                            raise film_error("The speech runtime member has the wrong size.","clip_audio_install",422)
                        data=z.read(info_member)
                        if hashlib.sha256(data).hexdigest()!=member["sha256"]:
                            raise film_error("The speech executable differs from its release.","clip_audio_install",422)
                        with (packaged/member["name"]).open("xb") as out:
                            out.write(data)
                for item in spec["files"]:
                    target=packaged/item["name"]
                    if not copy_reviewed(verified_cache,target,item):
                        if item["bytes"]>=16*1024**2:
                            download_weights(item,target,root.parent/".clip-audio-ranges",
                                             lambda count,total: progress(done+count,info["downloadBytes"]) if progress else None)
                        else:
                            fetch_file(target,item["name"],item["bytes"],item["sha256"],source_url=item["url"])
                    done+=item["bytes"]
                    if progress:
                        progress(done,info["downloadBytes"])
                if not complete(packaged,spec["members"]+spec["files"]):
                    raise film_error("The staged speech package failed its final verification.","clip_audio_install",422)
                # Windows refuses an existing target. Only complete reviewed directories are visible.
                os.rename(packaged,root)
    except Timeout:
        raise film_error("A speech model installation is already running.","clip_audio_install",409) from None
    return status(engine)


def recognize(wav,work,language,seconds):
    if not installed():
        raise film_error("Install the local Whisper CPU package before transcribing.","clip_audio_missing",409)
    root=destination()
    threads=max(1,min(4,os.cpu_count() or 1))
    prefix=work/"speech"
    cmd=[root/"whisper-cli.exe","-m",root/manifest()["files"][0]["name"],"-vm",root/manifest()["files"][1]["name"],
         "--vad","-vt","0.55","-vspd","250","-vsd","270","-vp","100","-vmsd","26","-ng","-t",str(threads),
         "-l",language,"-f",wav,"-oj","-of",prefix,"-np","-nf","-tp","0"]
    env={key:value for key,value in os.environ.items() if key.upper() in {"SYSTEMROOT","WINDIR","TEMP","TMP"}}
    env["PATH"]=os.pathsep.join([str(root),str(Path(env.get("SYSTEMROOT","C:/Windows"))/"System32")])
    try:
        usage=run_cpu(cmd,work,env,min(3600,90+8*seconds))
        result=prefix.with_suffix(".json")
        if usage["exitCode"] or not result.is_file() or result.stat().st_size>4*1024**2:
            raise ValueError
        raw_bytes=result.read_bytes()
        body=json.loads(raw_bytes)
        if not isinstance(body,dict):
            raise ValueError()
        return {**body,"$runtime":usage,"$outputSha256":hashlib.sha256(raw_bytes).hexdigest()}
    except (OSError,subprocess.TimeoutExpired,ValueError,RecursionError):
        raise film_error("Local CPU transcription did not complete. Check the audio and the Whisper installation.",
                         "clip_audio_asr",422) from None


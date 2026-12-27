"""Resume pinned public acoustic models across Studio restarts with a verified final hash."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path
import re
import threading
from urllib import error,parse,request

from film_core import film_error
from stage_advisor_install import ModelRedirect

CHUNK=8*1024**2


def public_client():
    return request.build_opener(request.ProxyHandler({}),ModelRedirect())


def download_weights(item,target,cache,progress=None,*,client=public_client,chunk_size=CHUNK):
    url=parse.urlsplit(item["url"])
    if (url.scheme!="https" or url.hostname!="huggingface.co" or url.username or url.password or url.query or url.fragment
            or url.port not in (None,443) or not re.fullmatch(r"[a-f0-9]{64}",item["sha256"])):
        raise film_error("The speech model does not match a pinned public source.","clip_audio_install",422)
    total=item["bytes"]
    digest=item["sha256"]
    folder=Path(cache)/digest
    folder.mkdir(parents=True,exist_ok=True)
    if folder.resolve()!=folder.absolute() or folder.is_symlink():
        raise film_error("The speech download cache points outside its location.","clip_audio_install",409)
    regions=[(i,pos,min(pos+chunk_size,total)-1) for i,pos in enumerate(range(0,total,chunk_size))]
    positions={}
    notify_lock=threading.Lock()
    stop=threading.Event()
    def notify(i,n):
        with notify_lock:
            positions[i]=n
            if progress:
                progress(sum(positions.values()),total)
    def fetch(region):
        index,start,end=region
        size=end-start+1
        part=folder/f"{index:05d}.part"
        for attempt in range(4):
            if stop.is_set():
                raise OSError("Interrupted speech model transfer.")
            if part.is_symlink() or (part.exists() and (not part.is_file() or part.resolve()!=part.absolute() or part.stat().st_nlink!=1 or part.stat().st_size>size)):
                raise film_error("Unexpected data in the verified model range cache.","clip_audio_install",409)
            count=part.stat().st_size if part.exists() else 0
            notify(index,count)
            if count==size:
                return part
            # A distinct cache key prevents public CDN caches from mixing two range responses.
            pos=start+count
            req=request.Request(item["url"]+f"?studioClipRange={pos}",headers={"Range":f"bytes={pos}-{end}","Accept-Encoding":"identity"})
            try:
                with client().open(req,timeout=38) as res:
                    if res.status!=206 or res.headers.get("Content-Range")!=f"bytes {pos}-{end}/{total}":
                        raise OSError("The public source returned a mismatched range.")
                    with part.open("ab") as out:
                        while count<size:
                            data=res.read(min(256*1024,size-count))
                            if not data:
                                raise OSError("The public model range was interrupted.")
                            out.write(data)
                            count+=len(data)
                            notify(index,count)
                        out.flush()
                        os.fsync(out.fileno())
                return part
            except (OSError,error.URLError):
                if attempt==3:
                    stop.set()
                    raise
                stop.wait(.4*(attempt+1))
    try:
        with ThreadPoolExecutor(max_workers=4,thread_name_prefix="clip-model") as executor:
            parts=list(executor.map(fetch,regions))
    except (OSError,error.URLError):
        raise film_error("The speech model download was interrupted. Retry to resume its saved ranges.",
                         "clip_audio_install",503) from None
    sha=hashlib.sha256()
    created=False
    try:
        with Path(target).open("xb") as output:
            created=True
            for part in parts:
                with part.open("rb") as src:
                    while block:=src.read(1024**2):
                        sha.update(block)
                        output.write(block)
        if sha.hexdigest()!=digest or Path(target).stat().st_size!=total:
            for part in parts:
                part.unlink()
            raise film_error("The assembled speech weights failed verification. Retry a clean download.",
                             "clip_audio_install",422)
    except Exception:
        if created:
            Path(target).unlink(missing_ok=True)
        raise
    else:
        for part in parts:
            part.unlink()
        try:
            folder.rmdir()
        except OSError:
            pass

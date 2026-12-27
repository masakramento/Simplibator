"""Local transcription jobs and immutable ASR draft normalization for a selected Music Video interval."""
import json
from pathlib import Path
import re
import tempfile
import threading
import time
from uuid import uuid4

from director_core import stable_hash
from film_clip_audio import ClipAudio, language_code
from film_clip_audio_engine import PARAKEET, WHISPER, descriptor, installed, recognize
from film_clip_audio_media import pinned
from film_core import film_error
from film_ffmpeg import run
from project_core import WorkspaceError
from store import Conflict, now

VERSION=2
HOST_LOCK_DIR=Path(tempfile.gettempdir())


def clean_result(result,selected,language):
    rows=result.get("transcription")
    detected=(result.get("result") or {}).get("language")
    if not isinstance(rows,list) or len(rows)>2000:
        raise film_error("Whisper returned an unreadable transcript.","clip_audio_asr",422)
    normalized=[]
    start,end=selected["startMs"],selected["endMs"]
    for row in rows:
        if not isinstance(row,dict) or not isinstance(row.get("text"),str) or not isinstance(row.get("offsets"),dict):
            raise film_error("Whisper returned an invalid lyric segment.","clip_audio_asr",422)
        offsets=row["offsets"]
        if type(offsets.get("from")) is not int or type(offsets.get("to")) is not int:
            raise film_error("Whisper returned inconsistent timestamp units.","clip_audio_asr",422)
        value=" ".join(row["text"].split())
        # Whisper sometimes marks applause/music with standalone bracketed cues. Those are not sung lyrics.
        if not any(c.isalpha() for c in value) or re.fullmatch(r"[\[(][^\])]+[\])]",value):
            continue
        left=max(start+(offsets["from"]),normalized[-1]["endMs"] if normalized else start)
        right=min(end,start+offsets["to"])
        if right>left:
            normalized.append({"startMs":left,"endMs":right,"text":value})
    detected=detected if isinstance(detected,str) and re.fullmatch(r"[a-z]{2,3}",detected) else None
    return {"language":(detected if language=="auto" else language) if normalized else None,
            "outcome":"speech" if normalized else "no-speech","segments":normalized}


def prepare_pcm(repo,film,selected,work):
    file,_=pinned(repo,selected["asset"],selected["sha256"])
    # 16 kHz mono PCM is the only data passed to the local Whisper process.
    result=work/"recognition.wav"
    start,end=selected["startMs"],selected["endMs"]
    filt=f"aresample=16000,atrim=start_sample={start*16}:end_sample={end*16},asetpts=PTS-STARTPTS"
    run([film.encoder,"-v","error","-nostdin","-xerror",*film.input_options(file.path),"-i",file.path,
         "-map","0:a:0","-vn","-map_metadata","-1","-af",filt,"-ac","1","-ar","16000","-c:a","pcm_s16le",
         result],work,120,"The selected audio could not be decoded for local transcription.")
    return result


IRISH="blas-irish-cpu"


def engine_for(language,requested=None):
    if requested is None:
        return {"ga":IRISH,"mt":PARAKEET}.get(language,WHISPER)
    if not isinstance(requested,str) or requested not in (IRISH,PARAKEET,WHISPER) or (language=="ga")!=(requested==IRISH):
        raise film_error("Choose a recognition engine that supports the selected language.","clip_audio_engine",422)
    return requested


def transcribe(director,expected,lang,engine=None):
    store=ClipAudio(director.repo)
    edition=store.read()
    if edition["revision"]!=expected:
        raise Conflict("The chosen soundtrack edition changed.")
    selected=store.selected(edition)
    lang=language_code(lang,allow_auto=True)
    chosen=engine_for(lang,engine)
    if chosen==IRISH:
        from film_clip_audio_irish import recognize_irish, irish_status
        model=irish_status()
        if not model["installed"]:
            raise film_error("Install the Irish acoustic model before recognizing Irish lyrics.","clip_audio_missing",409)
    else:
        model=descriptor(chosen)
        if not installed(chosen):
            raise film_error("Install the selected local CPU recognition package before transcribing.","clip_audio_missing",409)
    key=stable_hash([VERSION,model["manifestSha256"],lang,selected["asset"],selected["sha256"],selected["startMs"],selected["endMs"]])
    cached=store.use_cached(expected,key)
    if cached:
        return {"edition":cached["revision"],"transcriptRevision":cached["transcriptRevision"],"cached":True}
    start=time.monotonic()
    with director.repo.staging() as work:
        pcm=prepare_pcm(director.repo,director.media.film,selected,work)
        if chosen==IRISH:
            result=recognize_irish(pcm,work,selected)
        elif chosen==PARAKEET:
            from film_clip_audio_parakeet import recognize_parakeet
            result=recognize_parakeet(pcm,work,selected,lang)
        else:
            raw=recognize(pcm,work,lang,(selected["endMs"]-selected["startMs"])/1000)
            result=clean_result(raw,selected,lang)
            result["$runtime"]=raw["$runtime"]
            result["$sourceEvidence"]={"format":"whisper.cpp-json","clock":"selection-start-ms",
                   "outputSha256":raw["$outputSha256"],"detectedLanguage":(raw.get("result") or {}).get("language"),
                   "segments":[{"startMs":r["offsets"]["from"],"endMs":r["offsets"]["to"],"text":r["text"]}
                               for r in raw["transcription"]]}
    receipt={k:model[k] for k in ("id","name","release","license","runtimeRevision","modelRevision","sourceModelRevision","vadRevision","manifestSha256") if k in model}
    receipt.update(device="cpu",worker=result.pop("$runtime"),elapsedSeconds=round(time.monotonic()-start,3),requiresReview=True)
    if chosen==PARAKEET:
        receipt["languageMode"]="automatic-acoustic-model"
    saved=store.save_transcript(expected,result,machine=receipt,cache_key=key)
    return {"edition":saved["revision"],"transcriptRevision":saved["transcriptRevision"],"cached":False}


def write_job(repo,job):
    with repo.store.connection() as db:
        db.execute("INSERT INTO film_clip_asr_jobs VALUES(?,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body",
                   (job["id"],json.dumps(job,ensure_ascii=False)))


def current_job(repo):
    from filelock import FileLock, Timeout
    with repo.store.connection() as db:
        row=db.execute("SELECT body FROM film_clip_asr_jobs ORDER BY rowid DESC LIMIT 1").fetchone()
    if not row:
        return None
    job=json.loads(row[0])
    if job["state"]=="running":
        try:
            with FileLock(repo.store.root/".clip-audio-job.lock",timeout=0):
                # A worker holds this OS lock from before persisting the row until after its final update.
                with repo.store.connection() as db:
                    db.execute("BEGIN IMMEDIATE")
                    latest=json.loads(db.execute("SELECT body FROM film_clip_asr_jobs WHERE id=?",(job["id"],)).fetchone()[0])
                    if latest["state"]=="running":
                        latest.update(state="interrupted",finished=now(),error="The Studio process ended before the local job completed.")
                        db.execute("UPDATE film_clip_asr_jobs SET body=? WHERE id=?",(json.dumps(latest),latest["id"]))
                    return latest
        except Timeout:
            pass
    return job


def start_job(director,kind,identity,worker,*,track_bytes=False):
    from filelock import FileLock, Timeout
    repo=director.repo
    ClipAudio(repo)
    project_lock=FileLock(repo.store.root/".clip-audio-job.lock",timeout=0,thread_local=False)
    try:
        project_lock.acquire()
    except Timeout:
        job=current_job(repo)
        if job and job["state"]=="running" and job["kind"]==kind and job["request"]==identity:
            return job
        raise film_error("This Film already has an audio job in progress.","clip_audio_busy",409) from None
    host_lock=FileLock(HOST_LOCK_DIR/("simplibator-clip-"+kind+".lock"),timeout=0,thread_local=False)
    try:
        host_lock.acquire()
    except Timeout:
        project_lock.release()
        raise film_error("The local audio engine is in use by another Film.","clip_audio_busy",409) from None
    job={"id":uuid4().hex,"kind":kind,"request":identity,"state":"running","started":now()}
    progress_lock=threading.Lock()
    previous=0.
    def progress(received,total):
        nonlocal previous
        with progress_lock:
            timestamp=time.monotonic()
            if timestamp-previous>=1 or received==total:
                previous=timestamp
                job.update(receivedBytes=received,totalBytes=total)
                write_job(repo,job)
    def perform():
        try:
            result=worker(progress) if track_bytes else worker()
            job.update(result=result,state="completed")
        except (WorkspaceError,Conflict) as exc:
            job.update(error=str(exc),code=getattr(exc,"code","clip_audio_conflict"),state="failed")
        except Exception:
            job.update(error="The local audio job could not finish. Check the source and installed runtime.",
                       code="clip_audio_job",state="failed")
        finally:
            try:
                job["finished"]=now()
                write_job(repo,job)
            finally:
                host_lock.release()
                project_lock.release()
    try:
        write_job(repo,job)
        returned=dict(job)
        threading.Thread(target=perform,name="clip-audio-"+kind,daemon=True).start()
        return returned
    except Exception:
        host_lock.release()
        project_lock.release()
        raise


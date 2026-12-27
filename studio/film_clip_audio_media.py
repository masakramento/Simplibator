"""Project-scoped, bounded FFmpeg reads for the Music Video master and its sample-accurate excerpts."""
from fractions import Fraction
import hashlib
import os
from pathlib import Path
import tempfile
import wave

from director_core import MediaRef
from film_core import film_error, integer
from film_ffmpeg import duration, run

RATE = 48000
MAX_SOURCE_MS = 3600000
MAX_CLIP_MS = 600000
MAX_BYTES = 128*1024**2
MIMES = ("audio/wav","audio/mpeg")


def pinned(repo, ref, expected_sha=None):
    if not isinstance(ref, MediaRef):
        ref=MediaRef.parse(ref)
    if ref is None:
        raise film_error("Choose an imported audio revision in this Film.","clip_audio_source")
    file,url=repo.pin(ref,MIMES,MAX_BYTES,True)
    if expected_sha is not None and file.sha256!=expected_sha:
        raise film_error("The recorded soundtrack digest differs from its original.","clip_audio_source",409)
    return file,url


def inspect(repo, film, raw):
    ref=MediaRef.parse(raw)
    file,url=pinned(repo,ref)
    with repo.staging() as work:
        _,audio,fmt=film.source_info({"master": (file.path,"audio")},work)[file.path]
        length=duration(audio,fmt)
        if length is None or length<=0 or length>Fraction(MAX_SOURCE_MS+1000,1000):
            raise film_error("Choose a soundtrack with a positive duration of up to one hour.","clip_audio_duration",422)
        # MP3 metadata may include encoder delay and trailing padding. Count the decoded audio clock.
        progress=run([film.encoder,"-v","error","-nostdin","-xerror",*film.input_options(file.path),"-i",file.path,
                      "-map","0:a:0","-ar",str(RATE),"-ac","1","-t","3600.1","-c:a","pcm_s16le",
                      "-progress","pipe:1","-nostats","-f","null","-"],work,120,"The soundtrack could not be decoded.")
    values=[v.removeprefix(b"out_time_us=") for v in progress.splitlines() if v.startswith(b"out_time_us=")]
    if not values or not values[-1].isdigit():
        raise film_error("The local decoder could not measure this soundtrack.","clip_audio_duration",422)
    ms=(int(values[-1])+500)//1000
    if not 42<=ms<=MAX_SOURCE_MS:
        raise film_error("Select an audio file from one video frame to one hour.","clip_audio_duration",422)
    return {"asset":ref.dto(),"sha256":file.sha256,"durationMs":ms,"url":url,"codec":audio.get("codec_name"),
            "mime":repo.media.find(ref.asset,ref.revision)["mime"]}


def interval(start,end,source_ms):
    start=integer(start,0,source_ms-1,"Choose a valid beginning in the original soundtrack.")
    end=integer(end,start+1,source_ms,"The selection must end within the original soundtrack.")
    if not 42<=end-start<=MAX_CLIP_MS:
        raise film_error("Select between one video frame and ten minutes of audio.","clip_audio_range",422)
    return start,end


def export_pcm(repo,film,target,ref,source_sha,start,end,*,tail_ms=0):
    """Write a fresh stereo 48 kHz WAV from absolute master milliseconds. Infrastructure owns target."""
    if type(start) is not int or type(end) is not int or not 0<=start<end<=MAX_SOURCE_MS+42 or end-start>MAX_CLIP_MS+42:
        raise film_error("The requested audio window falls outside the soundtrack limits.","clip_audio_range",422)
    source,_=pinned(repo,ref,source_sha)
    target=Path(target)
    if target.suffix.lower()!=".wav" or target.exists() or target.is_symlink():
        raise film_error("The audio excerpt must use a new WAV destination.","clip_audio_destination",409)
    if type(tail_ms) is not int or not 0<=tail_ms<=42:
        raise film_error("A clip may only pad its final frame.","clip_audio_range",422)
    expected=(end-start+tail_ms)*(RATE//1000)
    with tempfile.TemporaryDirectory(prefix=".clip-pcm-",dir=target.parent) as tmp:
        work=Path(tmp)
        wav=work/"sound.wav"
        filt=f"aresample={RATE},atrim=start_sample={start*48}:end_sample={end*48},asetpts=PTS-STARTPTS"
        run([film.encoder,"-v","error","-nostdin","-xerror",*film.input_options(source.path),"-i",source.path,
             "-map","0:a:0","-vn","-map_metadata","-1","-af",filt,"-ac","2","-ar",str(RATE),
             "-c:a","pcm_s16le","-f","wav",wav],work,max(60,int((end-start)/1000)+20),
            "The selected soundtrack interval could not be decoded.")
        with wave.open(str(wav),"rb") as reader:
            count=reader.getnframes()
            if (reader.getframerate(),reader.getsampwidth(),reader.getnchannels())!=(RATE,2,2) or count<1:
                raise film_error("The decoder returned an empty or incompatible soundtrack interval.","clip_audio_decode",422)
        missing=expected-count
        if missing<0 or missing>25+tail_ms*48:
            raise film_error("The selected soundtrack interval exceeds the decoded original.","clip_audio_range",422)
        # FFmpeg's output may include ancillary chunks. Re-emit a canonical RIFF and pad only the explicitly allowed tail.
        canonical=work/"master.wav"
        with wave.open(str(wav),"rb") as src, wave.open(str(canonical),"wb") as out:
            out.setparams((2,2,RATE,0,"NONE",""))
            remaining=count
            while remaining:
                data=src.readframes(min(32768,remaining))
                if not data or len(data)%4:
                    raise film_error("The generated audio excerpt is incomplete.","clip_audio_decode",422)
                out.writeframesraw(data)
                remaining-=len(data)//4
            if missing:
                out.writeframesraw(bytes(missing*4))
        with canonical.open("rb") as src:
            checksum=hashlib.file_digest(src,"sha256").hexdigest()
        if os.name=="nt":
            os.rename(canonical,target)
        else:
            os.link(canonical,target)
    return {"path":target,"sha256":checksum,"sourceSha256":source.sha256,"startMs":start,"endMs":end,
            "durationMs":end-start+tail_ms,"sampleRate":RATE,"samples":expected,"paddedSamples":missing}


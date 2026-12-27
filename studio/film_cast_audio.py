"""Render only assigned Film dialogue, preserving timeline positions, rights and transfer scope."""
from array import array
from collections import defaultdict
from math import ceil
import wave

from director_core import MediaRef, stable_hash
from film_cast import code, resolve
from film_cast_voices import CAST_VERSION, CONTOURS
from film_core import film_error
from film_ffmpeg import duration, run
from stage_runners_audio import synthesize_dialogue

RATE = 48000
PER_FRAME = RATE // 24
CAPTURE = ("audio/wav","audio/mpeg")


def stage_cue(cue):
    return not cue["recording"] and cue["choice"]["engine"]=="stage"


def batches(cues, options, template):
    """A remote receives only inherited spoken lines, grouped by explicitly selected provider voice."""
    by_voice=defaultdict(list)
    for cue in cues:
        if stage_cue(cue):
            profile=cue["profile"]
            if profile.get("providerTemplate") and profile["providerTemplate"]!=template:
                raise film_error("This character uses a different provider. Review the saved voice.","film_cast_provider",409)
            by_voice[profile.get("providerVoice")].append(cue)
    for voice,selected in by_voice.items():
        saved=options
        if voice:
            saved={**options,"voiceId" if template=="eleven-voice-api" else "speaker":voice}
        batch,seconds=[],0
        for cue in selected:
            length=ceil((cue["end"]-cue["start"])/24)
            if batch and (len(batch)>=144 or seconds+length>600):
                yield packet(batch,saved)
                batch,seconds=[],0
            batch.append((cue,length))
            seconds+=length
        if batch:
            yield packet(batch,saved)


def packet(batch,options):
    duration=sum(length for _,length in batch)
    public={k:v for k,v in options.items() if not k.startswith("$") and k not in {"filmLanguage","asset"}}
    data={"seconds":duration,"fps":24,"frames":duration*24,"shots":[{"seconds":n,"caption":c["text"]} for c,n in batch],
          "options":public}
    if "filmLanguage" in options:
        data["language"]=code(options["filmLanguage"])
    return batch,data


def actual(cue,template,options,language):
    choice=cue["choice"]
    if not stage_cue(cue):
        return choice["engine"],choice.get("speaker"),cue["profile"]["pace"],cue["profile"]["expression"]
    if template in {"piper","holos","supertonic"}:
        from stage_runners import local_speaker
        return template,local_speaker(template,options),options.get("pace",100),options.get("expression","natural")
    return template,None,100,"natural"


def inputs(plan, cast, language, template, options, model_identity, *, strict=True):
    cues=resolve(plan,cast,language,strict=strict)
    models,rows={},[]
    for c in cues:
        recording=c["recording"]
        pick=c["choice"]
        data=[c["shot"],c["line"],c["start"],c["end"],c["actor"],c["name"],c["profile"],c.get("missing",False)]
        if recording:
            data.extend(["performance",recording])
        elif pick["engine"]!="stage":
            ident=(pick["engine"],pick["speaker"])
            if ident not in models:
                models[ident]=model_identity(ident[0],{"speaker":ident[1],"filmLanguage":code(language)})
            data.extend([ident,pick.get("contour")])
        rows.append(data)
    # Only active voices/language enter this fingerprint. Other language editions and unused actors remain independent.
    return {"version":CAST_VERSION,"filmLanguage":code(language),"lines":rows,
            "models":[[list(k),v] for k,v in sorted(models.items())]}


def preflight(plan,template,options,repo):
    from stage_runners import local_speaker,pinned_audio
    lang=code(options.get("filmLanguage","uk"))
    cues=resolve(plan,options["$cast"],lang)
    if not cues:
        raise film_error("Add spoken dialogue to the saved shots before using the cast.","film_cast_line",409)
    for c in cues:
        if stage_cue(c) and c["profile"].get("providerTemplate") not in {None,template}:
            raise film_error("This character uses a different provider. Review the saved voice.","film_cast_provider",409)
        if c["recording"]:
            if repo:
                ref=MediaRef.parse(c["recording"]["asset"])
                asset,_=repo.pin(ref,CAPTURE,64*1024**2,True)
                if asset.sha256!=c["recording"]["sha256"]:
                    raise film_error("The authorized recording changed.","film_cast_recording",422)
        elif not stage_cue(c) and not c["choice"].get("installed"):
            raise film_error("Install this character's selected local voice in Templates.","film_cast_voice",409)
        elif stage_cue(c) and template=="import-voice":
            if repo:
                pinned_audio(repo,options)
        elif stage_cue(c) and template in {"piper","holos","supertonic"}:
            local_speaker(template,options)
    return cues


def decode(film,source,work,*,offset=0,limit=15):
    options=film.input_options(source)
    return run([film.encoder,"-v","error","-nostdin","-xerror",*options,"-ss",f"{offset:.8f}","-i",source,
                "-t",f"{limit:.8f}","-map","0:a:0","-map_metadata","-1","-ar",str(RATE),"-ac","1",
                "-f","s16le","-"],work,35,"Could not decode the selected line's audio.")


def fit(film, work, raw, frames, contour, padded=False):
    count=frames*PER_FRAME
    if padded:
        samples=array("h",raw)
        last=next((i for i in range(len(samples)-1,-1,-1) if abs(samples[i])>64),None)
        if last is None:
            raise film_error("The selected voice returned silence for a spoken line.","film_cast_audio",422)
        raw=raw[:2*(last+1+RATE//15)]
    seconds=len(raw)/(2*RATE)
    speed=max(1.,seconds/max(.08,count/RATE-min(.09,count/RATE*.06)))
    if not raw or speed>1.65:
        raise film_error("Shorten the spoken line or extend the shot so the performance fits intelligibly.",
                         "film_cast_timing",422)
    source=work/"current-line.wav"
    with wave.open(str(source),"wb") as f:
        f.setparams((1,2,RATE,0,"NONE",""))
        f.writeframes(raw)
    filters=[]
    if contour:
        ratio=CONTOURS[contour]
        filters.extend([f"asetrate={int(RATE*ratio)}",f"aresample={RATE}",f"atempo={1/ratio:.8f}"])
    filters.extend([f"atempo={speed:.8f}","apad",f"atrim=end_sample={count}"])
    pcm=run([film.encoder,"-v","error","-nostdin","-protocol_whitelist","file","-f","wav","-i",source,
             "-af",",".join(filters),"-ac","1","-ar",str(RATE),"-f","s16le","-"],work,25,
            "Could not fit the character performance into its line.")
    if len(pcm)!=count*2:
        raise film_error("Character performance duration did not match the line.","film_cast_audio",422)
    return pcm,{"spokenSeconds":round(seconds,3),"fitTempo":round(speed,4)}


def render(path,film,repo,plan,template,options,callback=None):
    from stage_runners import api_result,pinned_audio,response_file,verify_wav
    lang=code(options.get("filmLanguage","uk"))
    cast=options["$cast"]
    cues=preflight(plan,template,options,repo)
    work=path.parent/"cast-lines"
    work.mkdir()
    grouped=defaultdict(list)
    sources,details={},{}
    for i,cue in enumerate(cues):
        if cue["recording"]:
            ref=MediaRef.parse(cue["recording"]["asset"])
            asset,_=repo.pin(ref,CAPTURE,64*1024**2,True)
            _,audio,fmt=film.source_info({"performance":(asset.path,"audio")},work)[asset.path]
            full=duration(audio,fmt) if audio else None
            if not full or not 0<float(full)<=15:
                raise film_error("Choose a complete performance up to 15 seconds for one line.","film_cast_recording",422)
            sources[i]=(asset.path,0,15,True)
            details[i]={"engine":"authorized-recording","asset":ref.dto(),"sha256":asset.sha256,
                        "authorizedAt":cue["recording"].get("authorizedAt"),
                        "rights":"Project owner confirmed performance permission for this exact line."}
            continue
        engine,speaker,pace,expression=actual(cue,template,options,lang)
        if engine=="import-voice":
            asset,ref=pinned_audio(repo,options)
            sources[i]=(asset.path,cue["start"]/24,(cue["end"]-cue["start"])/24,False)
            details[i]={"engine":"project-track","asset":ref.dto(),"sha256":asset.sha256}
        elif not engine.endswith("-api"):
            grouped[engine,speaker,pace,expression].append((i,cue))
    for group,((engine,speaker,pace,expression),rows) in enumerate(grouped.items()):
        for batch in range(0,len(rows),144):
            chunk=rows[batch:batch+144]
            base=work/f"g{group}-{batch}"
            _,receipt=synthesize_dialogue(base,[c["text"] for _,c in chunk],speaker,pace,template=engine,
                                          language=lang,expression=expression)
            for n,(i,c) in enumerate(chunk):
                sources[i]=(base/f"line-{n}.wav",0,15,False)
                choice=c["choice"]
                if stage_cue(c):
                    from film_cast_voices import catalog
                    choice=next((row for row in catalog(lang) if row.get("engine")==engine and row.get("speaker")==speaker
                                 and not row.get("contour")),choice)
                details[i]={k:receipt[k] for k in ("modelRevision","modelSha256","engineVersion","voicePack","quality","fallback","datasetLicense","attribution") if k in receipt}
                details[i].update(engine=receipt.get("engine") or choice.get("renderer") or engine,runner=engine,speaker=speaker,
                                  pace=pace,expression=expression,rights=receipt.get("datasetLicense") or choice.get("rights"),
                                  attribution=receipt.get("attribution") or choice.get("attribution"),
                                  notice=receipt.get("notice") or choice.get("notice"),sourcePreset=choice.get("sourcePreset"),
                                  processing=choice.get("processing"),contour=choice.get("contour"))
    indexes={(c["shot"],c["line"]):i for i,c in enumerate(cues)}
    if template.endswith("-api"):
        for batch_id,(batch,data) in enumerate(batches(cues,options,template)):
            result=api_result(callback,"voice",data,{})
            returned=work/f"remote-{batch_id}.wav"
            returned.write_bytes(response_file(result,"audio",128*1024**2))
            verify_wav(returned,data["seconds"])
            offset=0
            for c,seconds in batch:
                i=indexes[c["shot"],c["line"]]
                sources[i]=(returned,offset,seconds,True)
                from stage_settings import spec_options
                from stage_commercial import MODELS
                schema=spec_options("voice",template,data.get("language","uk"))
                key="voiceId" if template=="eleven-voice-api" else "speaker"
                resolved_voice=data["options"].get(key) or schema.get(key,{}).get("default")
                from film_cast_azure import voice_locale
                locale=voice_locale(lang,resolved_voice) if template=="azure-api" else None
                details[i]={"engine":template,"rights":"Selected provider terms","speaker":resolved_voice,
                            "voiceGroup":c["choice"]["group"],"speakerLocale":locale,
                            "notice":c["choice"].get("notice"),
                            "endpointId":result.get("endpointId") or options.get("$endpointId"),
                            "model":result.get("data",{}).get("model") or MODELS.get(template),
                            "providerResultKey":result.get("data",{}).get("resultKey")}
                offset+=seconds
    end=0
    receipt=[]
    with wave.open(str(path),"wb") as stem:
        stem.setparams((1,2,RATE,0,"NONE",""))
        for i,c in enumerate(cues):
            gap=c["start"]-end
            if gap:
                stem.writeframesraw(bytes(gap*PER_FRAME*2))
            rawpath,offset,limit,padded=sources[i]
            raw=decode(film,rawpath,work,offset=offset,limit=limit)
            if details[i]["engine"]=="project-track":
                # Keep the original performance at its Film timeline position, including intentional silence.
                count=(c["end"]-c["start"])*PER_FRAME*2
                pcm=raw[:count].ljust(count,b"\0")
                met={}
            else:
                pcm,met=fit(film,work,raw,c["end"]-c["start"],details[i].get("contour"),padded=padded)
            stem.writeframesraw(pcm)
            receipt.append({"shot":c["shot"],"line":c["line"],"actor":c["actor"],"name":c["name"],
                            "startFrame":c["start"],"endFrame":c["end"],"profile":c["profile"],
                            "profileDigest":stable_hash([lang,c["actor"],c["profile"]]),**details[i],**met})
            end=c["end"]
        stem.writeframesraw(bytes((plan.frames-end)*PER_FRAME*2))
    return {"casting":True,"castRevision":cast["revision"],"language":lang,"sampleRate":RATE,"cues":receipt}

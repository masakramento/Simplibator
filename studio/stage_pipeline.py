"""Freeze a Film's selected stages and consent for one Director request/job."""
import secrets
import threading
import time
from uuid import uuid4

from director import READY
from director_core import MediaRef, Plan, equal_spans, required_text, stable_hash
from film_core import film_error
from film_ffmpeg import run
from stage_api import STAGE_APIS, check_content
from stage_commercial import COMMERCIAL
from stage_runners import check_stage_inputs, render_stages, story_data
from stage_cache import KINDS as CACHEABLE, StageCache
from stage_settings import POST, WORKERS, StageSettings, behavior, default, effective, select_spec, signature

def issue(message, code="stage_preflight"):
    return film_error(message, code, 409)

def connection(project, sid, tid):
    mode=select_spec(sid,tid)["mode"]
    if mode=="commercial":
        return COMMERCIAL.status(project,sid,tid)
    if mode=="selfhost":
        return STAGE_APIS.status(project,sid,tid)
    return {}

def local_model_identity(template, options):
    if template == "piper":
        from film_voice_packs import PIPER_VERSION, selected_voice
        voice = selected_voice(options.get("filmLanguage", "uk"), options.get("speaker", "auto"))
        identity = {"engine": voice["engine"], "speaker": voice["id"]}
        if voice["engine"] == "piper":
            identity.update(version=PIPER_VERSION, model=voice["modelSha256"])
        else:
            identity["version"] = "1.52.0"
        return identity
    if template in {"supertonic", "holos"}:
        from stage_advisor_install import manifest
        package = manifest("supertonic-3" if template == "supertonic" else "holos-uk-int8")
        return {"revision": package["revision"], "files": [file["sha256"] for file in package["files"]]}
    if template == "ace-step":
        from stage_music_ace_install import REVISION, SHA256
        return {"revision": REVISION, "model": SHA256}
    return None

class RunConsents:
    """One use; bound to this plan, settings, inputs, account destinations and action."""
    def __init__(self):
        self.lock=threading.Lock()
        self.pending={}

    def create(self, binding):
        with self.lock:
            now=time.monotonic()
            self.pending={key:v for key,v in self.pending.items() if v[0]>now}
            if len(self.pending)>=256:
                raise issue("Close old approval dialogs and retry in five minutes.")
            token=secrets.token_urlsafe(32)
            self.pending[token]=(now+300,binding)
            return token

    def consume(self, grant, binding, costs):
        if not isinstance(grant,dict) or grant.get("transfer") is not True or (costs and grant.get("costs") is not True):
            raise issue("Review the data transfer and provider charges for this run.", "stage_consent")
        token=grant.get("token")
        if not isinstance(token,str):
            raise issue("A fresh run approval is required.","stage_consent")
        with self.lock:
            record=self.pending.pop(token,None)
        if not record or record[0]<time.monotonic() or record[1]!=binding:
            raise issue("The approval expired or the run changed. Review it again.","stage_consent")

CONSENTS=RunConsents()

def clean_guide_files(film, files, work):
    """Send only decoded pixels from references, keeping project originals and hashes local."""
    clean=dict(files)
    for role in ("frame","first","last"):
        if role not in files:
            continue
        source=files[role]
        film.source_info({role:(source,"image")},work)
        target=work/(role+"-pixels.png")
        run([film.encoder,"-v","error","-nostdin","-xerror",*film.input_options(source),"-i",source,
             "-map","0:v:0","-frames:v","1","-map_metadata","-1","-map_chapters","-1","-pix_fmt","rgba",
             "-threads","1","-f","image2",target],work,30,"Could not prepare a reference image for transfer.")
        if target.stat().st_size>32*1024*1024:
            raise issue("The decoded reference image exceeds the transfer limit.")
        clean[role]=target
    return clean

class StagePipeline:
    def __init__(self, project, repo):
        self.project,self.repo=project,repo
        self.store=StageSettings(repo)
        self.revision,raw=self.store.read()
        self.settings=effective(raw)
        self.language=raw.get("$language","auto")
        self.cast=raw.get("$cast") or {}
        self.cache=StageCache(repo)
        self.reused={}
        self.finishing_job=None
        self.allowance={}
        self.approved=[]
        self.plan=None
        self._opening=None
        self._needs_video=True

    def export_signature(self):
        saved, _ = self.repo.snapshot()
        plan_data = saved.get("plan") or {}
        if plan_data.get("treatment") == "clip":
            return stable_hash(["clip-master-v1", plan_data["audioRevision"], self.settings["captions"]["enabled"]])
        selected=dict(self.settings)
        dependencies = []
        for sid in ("voice", "music"):
            row = self.settings[sid]
            if row["enabled"]:
                cfg = {**row["options"], "filmLanguage": "uk" if self.language == "auto" else self.language}
                if sid=="voice" and self.cast.get("enabled"):
                    from film_cast import resolve
                    from film_cast_audio import inputs, stage_cue
                    state,_=self.repo.snapshot()
                    if state["plan"]:
                        plan=Plan.parse(state["plan"])
                        dependencies.append(inputs(plan,self.cast,self.language,row["template"],cfg,local_model_identity,
                                                   strict=False))
                        if not any(stage_cue(c) for c in resolve(plan,self.cast,self.language,strict=False)):
                            selected["voice"]={**row,"template":"character-cast","options":{}}
                            selected["voice"].pop("endpointId",None)
                            continue
                identity = local_model_identity(row["template"], cfg)
                if identity:
                    dependencies.append(identity)
        if self.language != "auto":
            dependencies.append(self.language)
        stage_key=signature(selected,POST)
        return stable_hash([stage_key, *dependencies]) if dependencies else stage_key

    def shot_signature(self, shot, style, base):
        video=self.settings["video"]
        additions=[]
        from film_profiles import signature as profile_signature
        profile=profile_signature(self.store,video)
        if profile is not None:
            additions.append(profile)
        if video["template"] not in {"ltx-default","ltx-custom"}:
            additions.append(behavior("video",video))
        guide=self.settings["guides"]
        if guide["template"]!="project-png":
            if self._opening is None:
                state,_=self.repo.snapshot()
                self._opening=(state["plan"] or {}).get("shots",[{}])[0].get("id")
            if (not shot.first and shot.id==self._opening) or (shot.first and guide["template"].endswith("-api")):
                additions.append(behavior("guides",guide))
        chain=self.settings["continuity"]
        if not shot.first and chain["template"].endswith("-api"):
            additions.append(behavior("continuity",chain))
        return stable_hash([base,*additions]) if additions else base

    def affected(self,director,mode,plan,state,only):
        rows=director.shot_rows(plan,state)
        if mode=="export":
            return []
        pending=[shot for shot,row in zip(plan.shots,rows) if shot.id==only or (not only and row["state"] not in READY)]
        if pending and getattr(plan, "treatment", None) == "shorts" and self.settings["video"]["template"] not in {"ltx-default","ltx-custom","cog-api"}:
            raise issue("Choose local LTX 2.5 or a portrait-capable Cog worker for Shorts.", "shorts_video")
        if self.settings["video"]["template"] not in {"ltx-default","ltx-custom"} and any(
                getattr(shot,"adapter",None) for shot in pending):
            raise issue("This shot has a local LTX character adapter. Select a local LTX template or remove its adapter.",
                        "film_shot_adapter")
        return pending

    def review(self,director,operation,payload):
        # Preflight has no file transfer and never opens a provider connection.
        limits={}
        if operation=="script":
            if payload.get("mode")=="story":
                limits["script"]=1
            state_digest=stable_hash({k:v for k,v in payload.items() if k!="consent"})
        else:
            if operation not in {"render","export"}:
                raise issue("Unknown Director operation.")
            state,_=self.repo.snapshot()
            if not state["plan"] or state["revision"]!=payload.get("expectedRevision"):
                raise issue("Save or reload the Director plan before generating.")
            plan=Plan.parse(state["plan"])
            self._opening=plan.shots[0].id
            only=payload.get("shot")
            pending=self.affected(director,operation,plan,state,only)
            if pending and plan.treatment=="clip" and self.settings["video"]["template"] not in {"ltx-default","ltx-custom"}:
                raise issue("Choose local LTX 2.5 for audio-conditioned music video shots.","direction_clip_engine")
            if only and not any(s.id==only for s in plan.shots):
                raise issue("The selected shot does not belong to this plan.")
            limits.update(video=len(pending), guides=sum(s.first is not None or s.id==self._opening for s in pending),
                          continuity=sum(not s.first and s.id!=self._opening for s in pending))
            receipt=state.get("export") or {}
            same=(receipt.get("assembly")==2 and receipt.get("revision")==state["revision"] and
                  receipt.get("stageSignature")==self.export_signature() and
                  receipt.get("takes")=={k:v["id"] for k,v in state["takes"].items()})
            draft_review = operation == "render" and state.get("review", {}).get("enabled", False)
            if not only and not draft_review and (pending or not same) and plan.treatment!="clip":
                limits.update({s:1 for s in POST})
                if self.settings["voice"]["template"] in {"azure-api","eleven-voice-api"}:
                    limits["voice"]=sum(bool(s.caption.strip()) for s in plan.shots)
                if self.settings["effects"]["template"]=="eleven-effects-api":
                    limits["effects"]=len(plan.shots)
            state_digest=stable_hash([operation,state["revision"],[(k,v["id"]) for k,v in sorted(state["takes"].items())],
                                      only,payload.get("keepEnd",False),receipt.get("id")])
        rows=[]
        for sid,count in limits.items():
            cfg=self.settings[sid]
            tid=cfg["template"]
            spec=select_spec(sid,tid)
            if not cfg["enabled"] or count==0 or spec["mode"]=="local":
                continue
            billable_characters=None
            if sid=="voice" and self.cast.get("enabled"):
                from film_cast import resolve
                from film_cast_audio import batches
                options=self.localized()[sid]["options"]
                calls=[data for _,data in batches(resolve(plan,self.cast,self.language),options,tid)
                       if not self.cache.entry(self.cache.key(sid,cfg,data))]
                if not calls:
                    continue
                count=(sum(len(group["shots"]) for group in calls) if tid in {"azure-api","eleven-voice-api"}
                       else len(calls))
                billable_characters=sum(len(line["caption"]) for group in calls for line in group["shots"])
            elif sid in CACHEABLE:
                inputs=story_data(plan,sid,self.localized()[sid]["options"])
                if self.cache.entry(self.cache.key(sid,cfg,inputs)):
                    continue
            binding=connection(self.project,sid,tid)
            if not binding.get("bound") or binding["endpointId"]!=cfg.get("endpointId"):
                raise issue("Reconnect and select the saved account for "+sid+".","stage_key")
            endpoint=binding["endpoint"]
            if tid=="azure-api":
                endpoint="https://"+cfg["options"].get("region","westeurope")+".tts.speech.microsoft.com"
            units={}
            rate=None
            if tid=="ltx-api":
                units={"videoSeconds":sum(s.seconds for s in pending)}
                rate=round(units["videoSeconds"]*.12,2)
            elif tid in {"eleven-voice-api","azure-api"}:
                units={"characters":billable_characters if billable_characters is not None else sum(len(s.caption.strip()) for s in plan.shots)}
            elif tid=="eleven-music-api":
                units={"musicSeconds":max(3,plan.frames//24)}
            elif tid=="eleven-effects-api":
                units={"effectSeconds":plan.frames//24}
            elif tid=="image-api":
                units={"images":count}
            elif tid=="claude-api":
                spans=equal_spans(payload.get("seconds"),payload.get("shotSeconds"))
                units={"storyCharacters":len(required_text(payload.get("script"),8000))+len(str(payload.get("style",""))),
                       "maxOutputTokens":min(16384,max(1024,len(spans)*135))}
            rows.append({"units":units,"estimateUSD":rate,"stage":sid,"template":tid,"provider":spec["engine"],"mode":spec["mode"],"calls":count,
                         "destination":endpoint,"endpointId":binding["endpointId"]})
        bound=stable_hash([self.project,self.revision,operation,state_digest,rows])
        return rows,bound

    def preview(self,director,payload):
        operation=payload.get("operation")
        args=payload.get("request",{})
        if not isinstance(args,dict):
            raise issue("Invalid operation inputs.")
        rows,bound=self.review(director,operation,args)
        return {"stages":rows,"token":CONSENTS.create(bound) if rows else None}

    def authorize(self,director,operation,payload):
        rows,bound=self.review(director,operation,payload)
        if rows:
            CONSENTS.consume(payload.get("consent"),bound,any(r["mode"]=="commercial" for r in rows))
        self.approved=rows
        self.allowance={r["stage"]:r["calls"] for r in rows}

    def job_receipt(self):
        if self.plan and self.plan.treatment == "clip":
            templates = {sid:self.settings[sid]["template"] for sid in ("guides","continuity")}
            templates.update(video="ltx25-a2v", music="recording-master", mix="recording-master",
                             captions="timed-lyrics" if self.settings["captions"]["enabled"] else "off",
                             export="ffmpeg-master", qc="ffprobe-master",script=self.writer_receipt(self.plan)["template"])
            return {"stageRevision":self.revision,"templates":templates,"approved":self.approved}
        return {"stageRevision":self.revision,"castRevision":self.cast.get("revision") if self.cast.get("enabled") else None,
                "templates":{sid:cfg["template"] for sid,cfg in self.settings.items() if cfg["enabled"]},
                "approved":self.approved}

    def debit(self,sid):
        if self.allowance.get(sid,0)<1:
            raise issue("The approved request count has been reached.","stage_consent")
        self.allowance[sid]-=1

    def dispatch(self,sid,payload,film):
        self.progress(sid)
        if sid in CACHEABLE and not payload.get("files"):
            result=self.cache.use(sid,self.settings[sid],payload,lambda:self._dispatch(sid,payload,film))
            self.reused[sid]=result["data"]["reuse"]
            return result
        files=payload.get("files",{})
        if any(role in files for role in ("frame","first","last")):
            with self.repo.staging() as work:
                return self._dispatch(sid,{**payload,"files":clean_guide_files(film,files,work)},film)
        return self._dispatch(sid,payload,film)

    def _dispatch(self,sid,payload,film):
        cfg=self.settings[sid]
        tid=cfg["template"]
        if tid in WORKERS:
            self.debit(sid)
            bound=connection(self.project,sid,tid)
            if not bound.get("bound") or bound["endpointId"]!=cfg.get("endpointId"):
                raise issue("The approved worker connection changed.","stage_key")
            return STAGE_APIS.run(self.project,sid,tid,payload,consent=True,expected_endpoint_id=cfg["endpointId"])
        return COMMERCIAL.run(self.project,sid,tid,cfg.get("endpointId"),payload,film,self.debit)

    def parse(self,director,payload):
        tid=self.settings["script"]["template"]
        if self.language!="auto" and payload.get("mode")=="story":
            from film_languages import language
            payload={**payload,"captionLanguage":language(self.language)["name"]["en"]}
        if payload.get("mode")!="story" or not tid.endswith("-api"):
            draft=director.parse(payload)
            self.store.record_draft(draft["shots"],"timed" if payload.get("mode")=="timed" else "ollama")
            return draft
        spans=equal_spans(payload.get("seconds"),payload.get("shotSeconds"))
        story=required_text(payload.get("script"),8000)
        if payload.get("style"):
            story=required_text(payload["style"],1300)+"\n"+story
        self.authorize(director,"script",{k:v for k,v in payload.items() if k!="captionLanguage"})
        data={"story":story,"spans":spans}
        if self.language!="auto":
            data["language"]=self.language
        result=self.dispatch("script",{"data":data,"files":{}},director.media.film)["data"].get("shots")
        if not isinstance(result,list) or len(result)!=len(spans) or not all(isinstance(row,dict) for row in result):
            raise issue("The planner did not return one shot for each time span.")
        shots=[{"id":uuid4().hex,"seconds":end-start,"prompt":required_text(row.get("prompt"),2200),
                          "caption":required_text(row["caption"],280) if row.get("caption") else ""}
                         for (start,end),row in zip(spans,result)]
        self.store.record_draft(shots,tid)
        return {"shots":shots}

    def prepare(self,director,payload,mode,plan,state,shot_id,keep_end):
        self.plan=plan
        self.film=director.media.film
        self._opening=plan.shots[0].id
        pending=self.affected(director,mode,plan,state,shot_id)
        self._needs_video=bool(pending)
        draft_review = mode == "render" and state.get("review", {}).get("enabled", False)
        if not shot_id and not draft_review and plan.treatment!="clip":
            check_stage_inputs(plan,self.localized(),self.repo)
        for shot in pending:
            if self.settings["continuity"]["template"]=="pinned" and not (shot.first and shot.last):
                raise issue("Pin first and last images to each shot selected for fixed-frame continuity.")
            if self.settings["video"]["template"]=="ltx-custom" and not shot.workflow:
                raise issue("Save or select a ComfyUI workflow for the shots to generate.")
            if self.settings["video"]["template"]=="ltx-api" and shot.seconds not in (6,8):
                raise issue("Hosted LTX 2.5 accepts only 6- or 8-second Director shots.")
            if self.settings["guides"]["template"]=="extract-png" and shot.id==self._opening and not shot.first:
                self.video_ref()
        self.authorize(director,mode,payload)

    def video_ref(self):
        ref=MediaRef.parse(self.settings["guides"]["options"].get("asset"))
        if not ref:
            raise issue("Choose a project video to extract the opening frame.")
        value,_=self.repo.pin(ref,("video/mp4","video/webm"),128*1024*1024,True)
        return value

    def native_first_pending(self, shot, opening, start):
        if self.settings["video"]["template"].endswith("-api"):
            raise issue("Choose a local LTX stage to open its upcoming ComfyUI workflow.")
        guide=self.settings["guides"]["template"]
        if start and start.get("type")=="previous":
            return self.settings["continuity"]["template"].endswith("-api")
        return (guide.endswith("-api") and (bool(shot.first) or opening)) or (guide=="extract-png" and opening and not shot.first)

    def available(self,engine):
        if self._needs_video and not self.settings["video"]["template"].endswith("-api"):
            engine.available()

    def guides(self,director,shot,first,start,last,end):
        sid=None
        guide=self.settings["guides"]
        if start and start.get("type")=="previous":
            if self.settings["continuity"]["template"].endswith("-api"):
                sid="continuity"
        elif shot.first or shot.id==self._opening:
            if guide["template"].endswith("-api") or (guide["template"]=="extract-png" and not first):
                sid="guides"
        if not sid:
            return first,start,last,end
        with self.repo.staging() as work:
            path=work/"frame.png"
            tid=self.settings[sid]["template"]
            lineage={}
            if tid=="extract-png":
                source=self.video_ref()
                index=guide["options"].get("index",0)
                director.media.frame(source.path,index,path)
                lineage={"videoSha256":source.sha256,"sourceFrameIndex":index}
            else:
                data={} if sid=="continuity" else {"prompt":shot.prompt,"style":self.plan.style,"index":0}
                response=self.dispatch(sid,{"data":data,"files":{"frame":first.path} if first else {}},director.media.film)
                raw=response["files"]["frame"]
                check_content("frame",raw)
                path.write_bytes(raw)
            asset=self.repo.publish_frame(work,path.stat().st_size,"Guide "+shot.id[:8]+".png")
            ref=MediaRef.parse({"asset":asset["id"],"revision":asset["revision"]})
            normalized,url=self.repo.pin(ref,"image/png",32*1024*1024,True)
            detail=(start or {"type":"stage"}) | {"url":url,"reference":ref.dto(),"sha256":normalized.sha256,
                            "stage":sid,"template":tid,**lineage}
            if first:
                detail["sourceSha256"]=first.sha256
            return normalized,detail,last,end

    def render_shot(self,engine,ready,take_id,shot,style,first,last,**kwargs):
        cfg=self.settings["video"]
        if not cfg["template"].endswith("-api"):
            return engine.render(ready,take_id,shot,style,first,last,**kwargs)
        started=time.monotonic()
        native = shot.bound_prompt(style)
        worker = cfg["template"] in WORKERS
        data={"prompt":native or shot.action_text(),"style":"" if native else style,
              "seconds":shot.seconds,"seed":shot.seed}
        if worker and native:
            data["verbatim"]=True
            if shot.treatment == "shorts":
                data["treatment"] = "shorts"
        elif worker and shot.treatment:
            data.update(treatment=shot.treatment, sourcePrompt=shot.prompt,
                        direction=shot.direction.dto() if shot.direction else None)
        response=self.dispatch("video",{"data":data,
                              "files":{k:v.path for k,v in (("first",first),("last",last)) if v}},
                              self.film)
        raw=response["files"]["video"]
        check_content("video",raw)
        (ready/"clip.mp4").write_bytes(raw)
        meta=response["data"]
        return {"profile":cfg["template"],"model":select_spec("video",cfg["template"])["engine"],"seed":meta.get("seed"),
                "endpointId":cfg["endpointId"],"jobId":str(meta.get("jobId",""))[:120],
                "elapsedSeconds":round(time.monotonic()-started,2)}

    def writer_receipt(self,plan):
        writers={s.direction_source.provider for s in plan.shots if s.direction_source}
        if writers and all(s.direction_source for s in plan.shots):
            template="direction-"+next(iter(writers)) if len(writers)==1 else "mixed"
        else:
            template=self.store.draft_template(plan) or "saved-plan"
        return {"template":template,"state":"used","shots":len(plan.shots)}

    def assemble(self,director,plan,cut,paths,work,output):
        snapshot,job=self.repo.snapshot()
        self.finishing_job=job["id"] if job and job["state"]=="running" else None
        def keep_stem(sid,template,options,path,generate):
            self.progress(sid)
            inputs = story_data(plan, sid, options)
            if sid != "voice":
                inputs.pop("language", None)
            if sid == "effects":
                inputs["shotIds"] = [shot.id for shot in plan.shots]
            configuration=self.settings[sid]
            if sid=="voice" and self.cast.get("enabled"):
                from film_cast import resolve
                from film_cast_audio import inputs as cast_inputs, stage_cue
                inputs["casting"]=cast_inputs(plan,self.cast,self.language,template,options,local_model_identity)
                used=any(stage_cue(c) for c in resolve(plan,self.cast,self.language))
                identity=local_model_identity(template,options) if used else None
                if not used:
                    inputs["options"]={}
                    configuration={"template":"character-cast","variant":configuration.get("variant",0)}
            else:
                identity=local_model_identity(template,options)
            if identity:
                inputs["model"]=identity
            return self.cache.local_stem(sid, configuration, inputs, path, generate)
        if plan.treatment=="clip":
            from film_clip_master import assemble
            self.progress("mix")
            receipt=assemble(director,plan,cut,paths,work,output,self.settings["captions"]["enabled"])
        else:
            receipt=render_stages(director.media,self.repo,plan,cut,paths,work,output,self.localized(),
                                  stage_callback=lambda sid,p:self.dispatch(sid,p,director.media.film),stem_cache=keep_stem)
        if self.language!="auto":
            receipt["filmLanguage"]=self.language
        for sid,source in self.reused.items():
            if sid=="voice" and self.cast.get("enabled"):
                receipt["stageReceipts"][sid]["providerArtifactSource"]=source
            else:
                receipt["stageReceipts"][sid]["artifactSource"]=source
        records=receipt["stageReceipts"]
        if records["voice"].get("casting"):
            records["voice"]["sourceCastRevision"]=records["voice"].get("castRevision")
            records["voice"]["castRevision"]=self.cast["revision"]
        music = self.settings["music"]
        if plan.treatment!="clip" and music["enabled"] and music["template"] == "ace-step" and music.get("workflow"):
            records["music"]["studioWorkflow"] = {"revision": music["workflow"]}
        records["script"]=self.writer_receipt(plan)
        takes=list(snapshot["takes"].values())
        supplied=sum(1 for t in takes if (t.get("start") or {}).get("reference"))
        joins=sum(1 for t in takes if (t.get("start") or {}).get("type")=="previous")
        profiles={}
        for summary in takes:
            engine=self.repo.take(summary["id"]).get("engine",{})
            profile=engine.get("profile","unknown")
            profile="ltx-custom" if engine.get("studioWorkflow") else "ltx-default" if profile.startswith("ltx25-director") else profile
            profiles[profile]=profiles.get(profile,0)+1
        records["guides"]={"state":"used" if supplied else "skipped","template":self.settings["guides"]["template"],"referenceStarts":supplied}
        records["continuity"]={"state":"used","template":self.settings["continuity"]["template"],"inheritedStarts":joins}
        records["video"]={"state":"used","template":next(iter(profiles)) if len(profiles)==1 else "mixed","takes":profiles}
        if plan.treatment=="clip":
            records["video"]["template"]="ltx25-a2v"
            records["video"]["audioRevision"]=plan.audio_revision
        self.progress("qc")
        return receipt

    def progress(self,sid):
        if self.finishing_job:
            self.repo.alter_job(self.finishing_job,{"currentStage":sid})

    def localized(self):
        cfg=dict(self.settings)
        if self.language!="auto":
            for sid in POST:
                cfg[sid]={**cfg[sid],"options":{**cfg[sid]["options"],"filmLanguage":self.language}}
        if self.cast.get("enabled"):
            cfg["voice"]={**cfg["voice"],"options":{**cfg["voice"]["options"],"$cast":self.cast,
                                                    "$endpointId":cfg["voice"].get("endpointId")}}
        if cfg["music"]["template"]=="ace-step" and cfg["music"].get("workflow"):
            from stage_music_graph import resolved_options
            cfg["music"]={**cfg["music"],"options":resolved_options(self.repo,cfg["music"])}
        if cfg["music"]["template"]=="ace-step" and cfg["music"].get("variant"):
            opts=cfg["music"]["options"]
            cfg["music"]={**cfg["music"],"options":{**opts,"seed":(opts.get("seed",42)+cfg["music"]["variant"]*65537)%(2**31)}}
        return cfg

"""Local character-sheet image generation and scoped progress reporting."""
from contextlib import nullcontext
from pathlib import Path
import json
import os
import re
import secrets
import shutil
import threading
import time
from urllib.parse import urlencode
from uuid import uuid4

import bridges
from director_core import MediaRef
from film_character_plan import directions, group_values
from film_characters import CharacterLibrary
from film_core import film_error, identifier, integer
from film_ffmpeg import run
from project_core import text
from store import Conflict, now

PROCESS = str(os.getpid()) + ":" + uuid4().hex
IMAGE_TYPES = ("image/png","image/jpeg","image/webp")
CLIP_TYPES = ("video/mp4","video/webm")

def owner_alive(owner):
    if owner == PROCESS:
        return True
    try:
        pid = int(owner.split(":", 1)[0])
    except (ValueError,AttributeError):
        return False
    if pid == os.getpid() or pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        handle = kernel.OpenProcess(0x1000,False,pid)
        if not handle:
            return ctypes.get_last_error()==5
        try:
            code = wintypes.DWORD()
            return not kernel.GetExitCodeProcess(handle,ctypes.byref(code)) or code.value==259
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True

def to_png(film, source, target, frame=None):
    film.source_info({"reference":(source,"video" if frame is not None else "image")},target.parent)
    filters=[f"select=eq(n\\,{frame})"] if frame is not None else []
    filters.extend(["scale=512:512:force_original_aspect_ratio=decrease",
                    "pad=512:512:(ow-iw)/2:(oh-ih)/2:color=0xe1dfdc","setsar=1"])
    run([film.encoder,"-v","error","-nostdin","-xerror",*film.input_options(source),"-i",source,
         "-map","0:v:0","-vf",",".join(filters),"-map_metadata","-1","-frames:v","1","-threads","1",target],
        target.parent,45,"Could not extract the reference image or selected clip frame.")
    if not target.is_file() or not target.stat().st_size:
        raise film_error("There is no image at the selected frame.","character_frame",422)

def render_picture(repo, prompt, seed, prefix, source, adapter, strength, target, denoise):
    if adapter:
        from film_training import comfy_adapter
        context=comfy_adapter(repo,adapter["id"],model="sd15",character_id=adapter["character"])
    else:
        context=nullcontext(None)
    with context as chosen:
        uploaded=bridges.upload_reference(source) if source else None
        graph=bridges.image_graph(prompt,seed,"StudioCharacters/"+prefix,uploaded)
        if not source:
            graph["4"]["inputs"].update(width=512,height=512)
        else:
            graph["5"]["inputs"]["denoise"]=denoise
        if chosen:
            graph["12"]=bridges.node("LoraLoaderModelOnly",model=["1",0],lora_name=chosen["comfyName"],strength_model=strength)
            graph["5"]["inputs"]["model"]=["12",0]
        from uuid import UUID
        submitted=bridges.read_json(bridges.COMFY+"/prompt",{"prompt":graph,"client_id":uuid4().hex})
        job=str(UUID(submitted["prompt_id"]))
        until=time.monotonic()+420
        while time.monotonic()<until:
            entry=bridges.read_json(bridges.COMFY+"/history/"+job).get(job)
            if entry:
                break
            time.sleep(.5)
        else:
            raise film_error("The character image job timed out.","character_engine",503)
        if entry.get("status",{}).get("status_str")!="success":
            raise film_error("The local character image workflow failed. Check ComfyUI history.","character_engine",422)
        files=entry.get("outputs",{}).get("7",{}).get("images",[])
        if len(files)!=1:
            raise film_error("ComfyUI did not return a single reference image.","character_engine",422)
        result=files[0]
        if (result.get("type")!="output" or result.get("subfolder")!="StudioCharacters" or
                not re.fullmatch(re.escape(prefix)+r"_\d+_?\.png",result.get("filename",""))):
            raise film_error("The character image receipt did not match the requested output.","character_engine",422)
        query=urlencode({k:result[k] for k in ("filename","subfolder","type")})
        with bridges.HTTP.open(bridges.COMFY+"/view?"+query,timeout=30) as response:
            data=response.read(32*1024*1024+1)
        if len(data)>32*1024*1024 or not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise film_error("The local character image output is invalid.","character_engine",422)
        target.write_bytes(data)
        return {"type":"generation","engine":"ComfyUI / SD 1.5","job":job,"seed":seed,"prompt":prompt,
                "checkpoint":bridges.CHECKPOINT,"adapter":adapter["id"] if chosen else None,
                "strength":strength if chosen else None,"denoise":denoise if source else 1.0}

def decimal(value,minimum,maximum):
    if type(value) not in (float,int) or not minimum<=value<=maximum:
        raise film_error("Choose a value in the displayed range.","character_setting")
    return float(value)

class CaptureJobs:
    def __init__(self,director):
        self.director=director
        self.repo=director.repo
        self.chars=CharacterLibrary(self.repo)
        with self.repo.store.connection() as con:
            con.execute("""CREATE TABLE IF NOT EXISTS film_capture_jobs (
                id TEXT PRIMARY KEY, character TEXT NOT NULL, process TEXT NOT NULL, state TEXT NOT NULL,
                done INTEGER NOT NULL, total INTEGER NOT NULL, detail TEXT NOT NULL, created TEXT NOT NULL)""")
            owners = con.execute("""SELECT DISTINCT process FROM film_capture_jobs WHERE process<>?
                                 AND state IN ('queued','running','stopping')""",(PROCESS,)).fetchall()
            for row in owners:
                if not owner_alive(row["process"]):
                    con.execute("""UPDATE film_capture_jobs SET state='interrupted' WHERE process=?
                                AND state IN ('queued','running','stopping')""",(row["process"],))

    @staticmethod
    def dto(row):
        return {k:row[k] for k in ("id","character","state","done","total","detail","created")}

    def list(self):
        with self.repo.store.connection() as con:
            return [self.dto(r) for r in con.execute("SELECT * FROM film_capture_jobs ORDER BY rowid DESC LIMIT 20")]

    def state(self,key):
        with self.repo.store.connection() as con:
            row=con.execute("SELECT * FROM film_capture_jobs WHERE id=?",(key,)).fetchone()
            if not row:
                raise film_error("The reference generation job is unavailable.","character_job",404)
            return self.dto(row)

    def cancel(self,key):
        identifier(key,"Choose a reference generation job.")
        with self.repo.store.connection() as con:
            con.execute("UPDATE film_capture_jobs SET state='stopping' WHERE id=? AND state IN ('queued','running')",(key,))
        return self.state(key)

    def update(self,key,state,done,detail=""):
        with self.repo.store.connection() as con:
            con.execute("""UPDATE film_capture_jobs SET state=CASE WHEN state='stopping' AND ?='running'
                THEN 'stopping' ELSE ? END, done=?,detail=? WHERE id=?""",(state,state,done,detail[:300],key))

    def start(self,data):
        char=self.chars.get(data.get("characterId"))
        if char["revision"]!=data.get("revision"):
            raise Conflict("Reload the character sheet before generating references.")
        cat,detail=group_values(data.get("category"),data.get("detail"))
        if cat=="motion":
            raise film_error("Add a project clip or select a saved Film take for the motion group.","character_clip")
        total=integer(data.get("count",1),1,10,"Choose 1–10 images per batch.")
        index=integer(data.get("index",0),0,599,"Choose a valid reference variation.")
        angle=data.get("angle") or None
        directions(char,cat,detail,index,angle)
        override=text(data.get("prompt",""),1200,multiline=True)
        use_anchor = data.get("autoAnchor", True)
        if type(use_anchor) is not bool:
            raise film_error("Choose a valid identity reference mode.","character_setting")
        ref=MediaRef.parse(data.get("reference"))
        if not ref and use_anchor:
            eligible = [item for item in char["items"] if item["kind"]=="image" and item["state"]=="accepted"]
            sample = next((item for item in eligible if item["category"]=="neutral"), next(iter(eligible),None))
            if sample:
                ref=MediaRef.parse(sample["asset"])
        source=self.repo.pin(ref,IMAGE_TYPES,32*1024*1024,True)[0] if ref else None
        adapter=data.get("adapterId")
        amount=decimal(data.get("strength",0.8),0,1.5)
        denoise=decimal(data.get("denoise",0.56),0.15,0.95)
        if adapter:
            from film_training import resolve_adapter
            resolve_adapter(self.repo,adapter,model="sd15",character_id=char["id"])
        locked_seed=data.get("seed")
        seed=secrets.randbelow(2147483647) if locked_seed is None else integer(locked_seed,0,2147483647,"Choose a valid seed.")
        key=uuid4().hex
        with self.repo.store.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            if con.execute("SELECT 1 FROM film_capture_jobs WHERE state IN ('queued','running','stopping')").fetchone():
                raise Conflict("Another character reference batch is running in this Film.")
            if len(char["items"])+total>600:
                raise film_error("This request exceeds the character sheet limit.","character_limit")
            con.execute("INSERT INTO film_capture_jobs VALUES (?,?,?,?,?,?,?,?)",(key,char["id"],PROCESS,"queued",0,total,"",now()))
        def process():
            count=0
            try:
                with self.repo.staging() as work:
                    anchor=work/"anchor.png"
                    anchor_sha=source.sha256 if source else None
                    if source:
                        to_png(self.director.media.film,source.path,anchor)
                    translated={}
                    caption_model=None
                    for n in range(total):
                        self.update(key,"running",count)
                        take=directions(char,cat,detail,index+n,angle)
                        prompt=override+(", "+take["prompt"] if total>1 else "") if override else take["prompt"]
                        if adapter:
                            prompt=char["trigger"]+", "+prompt
                        with bridges.GPU_LOCK:
                            if self.state(key)["state"]=="stopping":
                                self.update(key,"cancelled",count)
                                return
                            path=work/"frame.png"
                            model_prompt=prompt
                            if re.search("[А-Яа-яІіЇїЄєҐґ]",prompt):
                                if prompt not in translated:
                                    from film_planner_models import resolved_choice
                                    caption_model=resolved_choice(getattr(self.director.planner,"model_choice",None))
                                    translated[prompt]=bridges.llm(prompt,"Translate this visual prompt to English for a character reference drawing. Preserve identifiers. Return only the prompt.",500,model=caption_model)
                                model_prompt=translated[prompt]
                            receipt=render_picture(self.repo,model_prompt,(seed+n)%2147483648,uuid4().hex,
                                anchor if anchor_sha else None,{"id":adapter,"character":char["id"]} if adapter else None,
                                amount,path,denoise)
                        if anchor_sha:
                            receipt["referenceSha256"]=anchor_sha
                        receipt["authorPrompt"]=prompt
                        if prompt in translated:
                            receipt["translationModel"]=caption_model
                        receipt["characterRevision"]=char["revision"]
                        asset=self.repo.publish_frame(work,path.stat().st_size,"Reference "+str(n+1)+".png")
                        if use_anchor and not anchor_sha and total>1:
                            shutil.copyfile(path,anchor)
                            anchor_sha=asset["sha256"]
                        self.chars.attach(char["id"],None,{"asset":asset["id"],"revision":asset["revision"]},take,origin=receipt)
                        count+=1
                        self.update(key,"running",count)
                self.update(key,"completed",count)
            except Exception as exc:
                self.update(key,"failed",count,str(exc))
        threading.Thread(target=process,daemon=True,name="film-character-sheet").start()
        return self.state(key)

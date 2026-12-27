"""Fixed official commercial endpoints. Binding a key never submits a generation."""
import base64
import io
import json
import re
import tempfile
import threading
import time
import wave
from pathlib import Path
from urllib import error, request
from urllib.parse import urlsplit
from uuid import uuid4
from xml.sax.saxutils import escape

from film_core import film_error
from film_ffmpeg import duration, run
from stage_api import NoRedirect, check_content
from stage_settings import AZURE_REGIONS, select_spec

ENDPOINTS = {
    "claude-api":"https://api.anthropic.com", "image-api":"https://api.openai.com",
    "ltx-api":"https://api.ltx.io", "eleven-voice-api":"https://api.elevenlabs.io",
    "eleven-music-api":"https://api.elevenlabs.io", "eleven-effects-api":"https://api.elevenlabs.io",
    "azure-api":"Azure Speech",
}
MODELS = {"claude-api":"claude-haiku-5-5", "image-api":"gpt-image-2.5-sunburst", "ltx-api":"ltx-2-5-pro",
          "eleven-voice-api":"eleven_multilingual_v2","eleven-music-api":"music_v1",
          "eleven-effects-api":"eleven_text_to_sound_v2","azure-api":"Azure Speech neural"}
MIB = 1024 ** 2

def fail(message, status=422):
    return film_error(message, "commercial_stage", status)

class CommercialAccounts:
    def __init__(self):
        self.keys = {}
        self.lock = threading.Lock()
        self.http = request.build_opener(request.ProxyHandler({}), NoRedirect())

    def status(self, project, stage, template):
        select_spec(stage,template)
        with self.lock:
            entry = self.keys.get((project,stage,template))
        return {"bound":entry is not None,"endpoint":ENDPOINTS[template], "endpointId":entry[1] if entry else None,
                "engine":MODELS[template],"templateId":template}

    def bind(self, project, stage, template, key):
        if not isinstance(key,str) or not re.fullmatch(r"[!-~]{8,512}",key):
            raise fail("Enter the provider's API key.")
        select_spec(stage, template)
        with self.lock:
            # An opaque account binding survives deliberate key rotation only when re-selected.
            self.keys[project,stage,template] = (key,uuid4().hex)
        return self.status(project,stage,template)

    def forget(self, project, stage, template):
        with self.lock:
            self.keys.pop((project,stage,template),None)

    def call(self, url, headers, body=None, *, limit=16*MIB, kind="json", mime="application/json"):
        if isinstance(body,dict):
            body = json.dumps(body,ensure_ascii=False,allow_nan=False).encode("utf8")
        headers = dict(headers, **({"Content-Type":mime} if body is not None else {}))
        req = request.Request(url,body,headers=headers)
        try:
            with self.http.open(req,timeout=180) as result:
                size = result.headers.get("Content-Length")
                if size and (not size.isdigit() or int(size)>limit):
                    raise fail("Provider output exceeded the stage size limit.")
                data = result.read(limit+1)
                if len(data)>limit:
                    raise fail("Provider output exceeded the stage size limit.")
                if kind == "json":
                    return json.loads(data)
                return data
        except error.HTTPError as exc:
            raise fail(f"Provider returned HTTP {exc.code}. Check the key, model access and provider account. No retry was submitted.",502) from None
        except (error.URLError,TimeoutError,OSError,ValueError) as exc:
            raise fail("The provider response was unavailable or invalid. Check its job history before retrying.",502) from None

    def run(self, project, stage, template, binding, payload, film, charge):
        with self.lock:
            entry = self.keys.get((project,stage,template))
        if entry is None or entry[1] != binding:
            raise fail("Reconnect and reselect the provider account.",409)
        key, data, files = entry[0], payload["data"], payload.get("files",{})
        base, model = ENDPOINTS[template], MODELS[template]
        headers = {"Authorization":"Bearer "+key}
        def send(*args, **kwargs):
            charge(stage)
            return self.call(*args, **kwargs)
        if template == "claude-api":
            schema = {"type":"object","additionalProperties":False,"properties":{"shots":{"type":"array","items":{
                "type":"object","additionalProperties":False,"properties":{"prompt":{"type":"string"},"caption":{"type":"string"}},
                "required":["prompt","caption"]}}},"required":["shots"]}
            result = send(base+"/v1/messages",{"x-api-key":key,"anthropic-version":"2023-06-01"},{
                "model":model,"max_tokens":min(16384, max(1024,len(data["spans"])*135)), "output_config":{"format":{"type":"json_schema","schema":schema}},
                "system":"Create one animated shot per supplied time span in order. Write visual prompts in English. Write dialogue captions in the requested ISO language, or the story's language if unspecified.",
                "messages":[{"role":"user","content":json.dumps(data,ensure_ascii=False)}]})
            try:
                shots = json.loads("".join(c["text"] for c in result["content"] if c["type"]=="text"))["shots"]
            except (KeyError,ValueError,TypeError):
                raise fail("The provider did not return a usable shot list.") from None
            return {"data":{"shots":shots},"files":{}}
        if template == "image-api":
            fields = {"model":model,"prompt":(data.get("style","")+"\n"+data.get("prompt","")).strip(),
                      "size":"1536x864","output_format":"png","n":"1"}
            if files.get("frame"):
                boundary = "Studio"+uuid4().hex
                parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{v}\r\n'.encode("utf8") for name,v in fields.items()]
                img = Path(files["frame"]).read_bytes()
                check_content("frame",img)
                parts.extend([f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="guide.png"\r\nContent-Type: image/png\r\n\r\n'.encode(), img, f"\r\n--{boundary}--\r\n".encode()])
                result = send(base+"/v1/images/edits",headers,b"".join(parts),mime="multipart/form-data; boundary="+boundary,limit=48*MIB)
            else:
                result = send(base+"/v1/images/generations",headers,fields|{"n":1},limit=48*MIB)
            try:
                picture = base64.b64decode(result["data"][0]["b64_json"],validate=True)
            except (TypeError,ValueError,IndexError,KeyError):
                raise fail("The image provider returned invalid PNG data.") from None
            check_content("frame",picture)
            return {"data":{"model":model},"files":{"frame":picture}}
        if template == "ltx-api":
            return self.video(send,headers,data,files,film)
        return self.sound(template,key,data,film,send)

    def video(self, send, headers, data, files, film):
        seconds = data["seconds"]
        if seconds not in (6,8):
            raise fail("Hosted LTX 2.5 requires a 6- or 8-second Director shot.")
        body = {"model":MODELS["ltx-api"],"prompt":(data["style"]+"\n"+data["prompt"]).strip(),
                "duration":seconds,"resolution":"1280x720","fps":24,"generate_audio":True}
        for role, param in (("first","image_uri"),("last","last_frame_uri")):
            if files.get(role):
                raw=Path(files[role]).read_bytes()
                check_content("frame",raw)
                if 4*((len(raw)+2)//3)+22>7_000_000:
                    raise fail("LTX inline PNG inputs must each fit within 7 MB after base64 encoding.")
                body[param]="data:image/png;base64,"+base64.b64encode(raw).decode("ascii")
        route = ENDPOINTS["ltx-api"]+"/v2/"+("image-to-video" if "image_uri" in body else "text-to-video")
        job = send(route,headers,body).get("id")
        if not isinstance(job,str) or not re.fullmatch(r"[a-zA-Z0-9_-]{8,100}",job):
            raise fail("LTX returned no job receipt.",502)
        deadline = time.monotonic()+600
        while time.monotonic()<deadline:
            time.sleep(5)
            try:
                status = self.call(route+"/"+job,headers)
            except Exception as exc:
                raise fail("LTX accepted job "+job+". Its status could not be retrieved. Check this job before retrying.",502) from exc
            if status.get("id") != job:
                raise fail("LTX returned a receipt for a different job.",502)
            if status.get("status") == "completed":
                break
            if status.get("status") not in {"pending","processing","queued","in_progress"}:
                raise fail("LTX did not complete job "+job+". Check it in the provider console.")
        else:
            raise fail("LTX is still processing job "+job+". Check the provider console before retrying.")
        url=(status.get("result") or {}).get("video_url","")
        target=urlsplit(url)
        if (target.scheme!="https" or target.username or target.password or target.port not in {None,443}
            or target.hostname not in {"storage.googleapis.com","api.ltx.io","cdn.ltx.io"}):
            raise fail("LTX returned an unrecognized media download host.")
        try:
            raw=self.call(url,{},kind="bytes",limit=128*MIB)
        except Exception as exc:
            raise fail("LTX completed job "+job+". Retrieve it in the provider console before retrying.",502) from exc
        check_content("video",raw)
        with tempfile.TemporaryDirectory(prefix="stage-ltx-") as tmp:
            root=Path(tmp)
            src=root/"original.mp4"
            src.write_bytes(raw)
            video,audio,fmt=film.source_info({"video":(src,"video")},root)[src]
            length=duration(video,fmt)
            if not audio or not length or abs(float(length)-seconds)>1/24:
                raise fail("The hosted video or its sound did not match the billed shot.")
            out=root/"clip.mp4"
            run([film.encoder,"-v","error","-nostdin",*film.input_options(src),"-i",src,"-map","0:v:0","-map","0:a:0",
                 "-vf",f"fps=24,scale=576:320,tpad=start=1:start_mode=clone,trim=end_frame={seconds*24+1},setsar=1",
                 "-af",f"aresample=48000,adelay=2000S:all=1,apad,atrim=end_sample={(seconds*24+1)*2000}",
                 "-c:v","libx264","-pix_fmt","yuv420p","-threads","2","-c:a","aac","-ar","48000",out],root,120,"Could not conform hosted LTX output.")
            return {"data":{"model":MODELS["ltx-api"],"jobId":job},"files":{"video":out.read_bytes()}}

    def sound(self, template, key, data, film, send):
        opts,shots=data.get("options",{}),data["shots"]
        base=ENDPOINTS[template]
        model=MODELS[template]
        from film_languages import language
        lang=data.get("language") or opts.get("filmLanguage") or "uk"
        speech=language(lang)
        headers={"xi-api-key":key}
        if template=="eleven-music-api":
            brief=(data.get("style","")+"\n"+"\n".join(str(s.get("prompt",""))[:250] for s in shots))[:3800]
            segments=[(data["seconds"],"Instrumental cartoon score. "+brief)]
        else:
            field="caption" if template in {"azure-api","eleven-voice-api"} else "prompt"
            segments=[(s["seconds"],s.get(field,"").strip()) for s in shots]
        with tempfile.TemporaryDirectory(prefix="stage-audio-") as tmp:
            work=Path(tmp)
            out=io.BytesIO()
            with wave.open(out,"wb") as dest:
                dest.setparams((2,2,48000,0,"NONE","not compressed"))
                for index,(seconds,line) in enumerate(segments):
                    if not line:
                        dest.writeframes(bytes(seconds*48000*4))
                        continue
                    ext="mp3"
                    if template=="azure-api":
                        region=opts.get("region","westeurope")
                        voice=opts.get("speaker",speech["azureVoices"][0])
                        from film_cast_azure import voice_locale
                        locale=voice_locale(lang,voice)
                        if region not in AZURE_REGIONS or locale is None:
                            raise fail("Unknown Azure Speech region or voice.")
                        ssml=(f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="{locale}">'
                              +f'<voice name="{voice}">{escape(line)}</voice></speak>').encode("utf8")
                        raw=send("https://"+region+".tts.speech.microsoft.com/cognitiveservices/v1",
                                 {"Ocp-Apim-Subscription-Key":key,"X-Microsoft-OutputFormat":"riff-24khz-16bit-mono-pcm","User-Agent":"SimplibatorStudio"},
                                 ssml,kind="bytes",mime="application/ssml+xml")
                        ext="wav"
                    elif template=="eleven-voice-api":
                        voice=opts.get("voiceId","JBFqnCBsd6RMkjVDRZzb")
                        if not re.fullmatch(r"[A-Za-z0-9]{12,32}",voice):
                            raise fail("Invalid voice ID.")
                        if not speech["elevenV2"]:
                            raise fail("This Film language is unavailable with Eleven Multilingual v2.")
                        params={"text":line,"model_id":model}
                        if data.get("language") or opts.get("filmLanguage"):
                            params["language_code"]=lang
                        raw=send(base+"/v1/text-to-speech/"+voice+"?output_format=mp3_44100_128",headers,params,kind="bytes")
                    elif template=="eleven-music-api":
                        raw=send(base+"/v1/music?output_format=mp3_44100_128",headers,
                                 {"prompt":line,"music_length_ms":max(3000,seconds*1000),"force_instrumental":True,"model_id":model},kind="bytes",limit=48*MIB)
                    else:
                        raw=send(base+"/v1/sound-generation?output_format=mp3_44100_128",headers,
                                 {"text":line[:2000],"duration_seconds":seconds,"model_id":model},kind="bytes")
                    src=work/(str(index)+"."+ext)
                    src.write_bytes(raw)
                    _,audio,fmt=film.source_info({"sound":(src,"audio")},work)[src]
                    length=duration(audio,fmt) if audio else None
                    if not length:
                        raise fail("The provider returned unreadable audio.")
                    speed=max(1.,float(length)/seconds) if template in {"eleven-voice-api","azure-api"} else 1.
                    if speed>1.65:
                        raise fail(f"Dialogue in shot {index+1} needs more time. Shorten the line or lengthen the shot before retrying.")
                    pcm=run([film.encoder,"-v","error","-nostdin",*film.input_options(src),"-i",src,"-map","0:a:0",
                             "-af",f"aresample=48000,atempo={speed:.6f},apad,atrim=end_sample={seconds*48000}",
                             "-ar","48000","-ac","2","-f","s16le","-"],work,180,"Could not align the provider audio to the shot.")
                    if len(pcm)!=seconds*48000*4:
                        raise fail("Provider audio did not align to the timeline.")
                    dest.writeframes(pcm)
            return {"data":{"model":model},"files":{"audio":out.getvalue()}}

COMMERCIAL = CommercialAccounts()

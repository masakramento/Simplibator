"""Reviewed, frame-based production directions and immutable audio intervals."""
from dataclasses import dataclass
import re

from film_core import film_error, identifier, integer
from project_core import text

TREATMENTS=("cartoon","film","clip","shorts")
PRESETS=("performance","instrumental")
SHORTS_MAX_SECONDS = 180
SHORTS_TAKE_SIZE = (576, 1024)
LANDSCAPE_TAKE_SIZE = (576, 320)

def native_size(mode):
    return SHORTS_TAKE_SIZE if mode == "shorts" else LANDSCAPE_TAKE_SIZE

def treatment(value):
    if value is not None and value not in TREATMENTS:
        raise film_error("Choose Cartoon, Film, Music video or Shorts.","director_treatment")
    return value

@dataclass(frozen=True)
class Direction:
    camera: str
    performance: str
    contact: str
    beats: tuple
    continuity: str

    @classmethod
    def parse(cls, data, frames):
        if data is None:
            return None
        names=("camera","performance","contact","continuity")
        if not isinstance(data,dict) or data.keys()-{*names,"beats"}:
            raise film_error("Choose supported shot direction fields.","direction_notes")
        limits={"camera":400,"performance":720,"contact":520,"continuity":520}
        notes={k:text(data.get(k,""),limits[k],multiline=True) for k in names}
        rows=data.get("beats",[])
        if not isinstance(rows,list) or len(rows)>12:
            raise film_error("Use at most 12 action beats in a shot.","direction_beats")
        beats=[]
        for row in rows:
            if not isinstance(row,dict) or set(row)!={"frame","action"}:
                raise film_error("An action beat needs a frame and an action.","direction_beats")
            frame=integer(row["frame"],0,frames-1,"Choose a beat inside this shot.")
            action=text(row["action"],320,multiline=True)
            if not action or (beats and frame<=beats[-1][0]):
                raise film_error("Give actions distinct frames in chronological order.","direction_beats")
            beats.append((frame,action))
        return cls(notes["camera"],notes["performance"],notes["contact"],tuple(beats),notes["continuity"])

    def dto(self):
        return {"camera":self.camera,"performance":self.performance,"contact":self.contact,
                "beats":[{"frame":f,"action":a} for f,a in self.beats],"continuity":self.continuity}

    def prompt(self):
        actions=[f"{frame/24:.2f}s — {action}" for frame,action in self.beats]
        parts=[("Camera",self.camera),("Performance",self.performance),("Contact",self.contact),
               ("Timing"," ".join(actions)),("Continuity",self.continuity)]
        return "\n".join(f"{label}: {value}" for label,value in parts if value)

@dataclass(frozen=True)
class DirectionSource:
    provider: str
    timing: str
    required_frames: tuple
    edited: bool = False

    @classmethod
    def parse(cls,data,frames):
        if data is None:
            return None
        if not isinstance(data,dict) or data.keys()-{"provider","timing","requiredFrames","edited"}:
            raise film_error("Invalid directing source.","direction_source")
        provider, timing, pins = data.get("provider"), data.get("timing"), data.get("requiredFrames")
        if (provider not in ("builtin","ollama","codex") or
                timing not in ("authored","model","distributed-model-actions","distributed-model-sentences") or
                not isinstance(pins,list) or len(pins)>12 or any(type(f) is not int or not 0<=f<frames for f in pins)
                or pins!=sorted(set(pins)) or type(data.get("edited",False)) is not bool):
            raise film_error("Choose a supported source and ordered action frames.","direction_source")
        return cls(provider,timing,tuple(pins),data.get("edited",False))

    def dto(self):
        return {"provider":self.provider,"timing":self.timing,"requiredFrames":list(self.required_frames),
                **({"edited":True} if self.edited else {})}


@dataclass(frozen=True)
class ClipAudio:
    asset: object
    sha256: str
    start_ms: int
    end_ms: int
    preset: str

    @classmethod
    def parse(cls,data,seconds):
        if data is None:
            return None
        from director_core import MediaRef
        if not isinstance(data,dict) or set(data)!={"asset","sha256","startMs","endMs","preset"}:
            raise film_error("Choose the audio interval for this clip shot.","direction_audio")
        ref=MediaRef.parse(data["asset"])
        sha=data["sha256"]
        if not ref or not isinstance(sha,str) or not re.fullmatch(r"[0-9a-f]{64}",sha) or data["preset"] not in PRESETS:
            raise film_error("Select a verified audio source and performance preset.","direction_audio")
        start=integer(data["startMs"],0,86_400_000,"Invalid audio start.")
        end=integer(data["endMs"],start+1,start+seconds*1000,"Audio is outside the shot.")
        if end-start<=(seconds-1)*1000:
            raise film_error("The source interval must match the generated shot length.","direction_audio")
        return cls(ref,sha,start,end,data["preset"])

    @property
    def play_frames(self):
        return ((self.end_ms-self.start_ms)*24+999)//1000

    def dto(self):
        return {"asset":self.asset.dto(),"sha256":self.sha256,"startMs":self.start_ms,"endMs":self.end_ms,"preset":self.preset}

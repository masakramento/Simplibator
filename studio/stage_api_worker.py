"""Self-hosted, bearer-authenticated Studio stage worker (BentoML or Cog wire format)."""
import argparse
import hashlib
import hmac
import json
import os
import re
import shutil
import sys
import threading
from fractions import Fraction
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

# The portable Windows runtime uses an isolated ._pth that omits the script directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bridges
from director_core import LocalFrame, Shot
from director_engine import LtxDirector, OllamaStoryPlanner
from director_media import DirectorMedia
from film_core import Cut, Scene, integer
from film_ffmpeg import FFmpegFilm, duration, run, subtitles
from stage_api import (DATA_LIMIT, HEX, INPUTS, OUTPUTS, PROVIDERS, WIRE_LIMIT, compact,
                       invalid, pack_files, unpack_files)


ENGINES = {"script": "Ollama-Qwen2.5-7B", "guides": "Studio-PNG-ComfyUI", "video": "ComfyUI-LTX-2.5",
           "continuity": "FFmpeg-frame", "voice": "Piper-1.8.0", "music": "Studio-score",
           "effects": "Studio-foley", "mix": "FFmpeg-amix", "captions": "Studio-SRT",
           "qc": "FFprobe-count-frames", "export": "FFmpeg-H264"}
SUFFIXES = {"frame": ".png", "first": ".png", "last": ".png", "video": ".mp4", "captions": ".srt"}


def assets_module():
    import stage_runners_audio
    return stage_runners_audio


def encoder():
    return bridges.executable("FFmpeg", "ffmpeg.exe") or shutil.which("ffmpeg")


def available(stage):
    if stage == "script":
        return bool(bridges.tools_status()["chat"])
    if stage == "video":
        return bool(bridges.tools_status()["video"])
    if stage == "voice":
        return bool(encoder() and assets_module().piper_status()["speakers"])
    if stage in {"mix", "qc", "export", "continuity", "guides"}:
        return bool(encoder())
    if stage in {"effects", "music"}:
        return bool(assets_module())
    return True


def checked_text(value, length, optional=False):
    if value is None and optional:
        return ""
    if not isinstance(value, str) or len(value) > length or "\x00" in value or not optional and not value.strip():
        raise invalid("Invalid stage text.")
    return value


def worker_shots(data):
    raw = data.get("shots")
    if not isinstance(raw, list) or not 1 <= len(raw) <= 144:
        raise invalid("Send 1 to 144 timed shots.")
    result = []
    for i, item in enumerate(raw, start=1):
        if not isinstance(item, dict):
            raise invalid("Invalid shot.")
        result.append(Shot(f"{i:032x}", integer(item.get("seconds"), 1, 8, "Invalid shot duration."),
                           checked_text(item.get("prompt"), 2200, True), checked_text(item.get("caption"), 280, True)))
    if sum(shot.seconds for shot in result) > 600:
        raise invalid("The stage exceeds the maximum film duration.")
    return result


def story_result(data):
    story = checked_text(data.get("story"), 10000)
    spans = data.get("spans")
    if not isinstance(spans, list) or not 1 <= len(spans) <= 144:
        raise invalid("Provide a list of timed story spans.")
    cursor = 0
    for pair in spans:
        if (not isinstance(pair, (tuple, list)) or len(pair) != 2 or any(type(n) is not int for n in pair)
                or pair[0] != cursor or not 1 <= pair[1] - cursor <= 8 or pair[1] > 600):
            raise invalid("The story spans must be contiguous and bounded.")
        cursor = pair[1]
    if data.get("language"):
        from film_languages import language
        return {"shots": OllamaStoryPlanner().draft(story, spans, language(data["language"])["name"]["en"])}, {}
    return {"shots": OllamaStoryPlanner().draft(story, spans)}, {}


def get_choice(data, key, choices, fallback):
    opts = data.get("options", {})
    if not isinstance(opts, dict):
        raise invalid("Invalid options.")
    value = opts.get(key, data.get(key, fallback))
    if value not in choices:
        raise invalid("A worker parameter is outside its supported range.")
    return value


def shot_result(data, paths, scratch):
    raw = {"id": uuid4().hex, "seconds": data.get("seconds"), "prompt": data.get("prompt"), "seed": data.get("seed")}
    style = checked_text(data.get("style"), 1300, True)
    verbatim=data.get("verbatim",False)
    if type(verbatim) is not bool:
        raise invalid("Choose whether the approved conditioning is verbatim.")
    if verbatim:
        raw["prompt"] = "Native conditioning"
    if data.get("treatment"):
        if data["treatment"] not in ("film","cartoon","shorts"):
            raise invalid("Select a supported remote video treatment.")
        raw["treatment"] = data["treatment"]
        if not verbatim:
            raw.update(prompt=data.get("sourcePrompt"), direction=data.get("direction"))
    shot = Shot.parse(raw)
    if verbatim:
        shot = Shot.parse({**shot.dto(),"promptOverride":[shot.prompt_key(style),checked_text(data.get("prompt"),12000)]})
    if (shot.bound_prompt(style) or shot.action_text()) != data.get("prompt"):
        raise invalid("The approved shot prompt differs from its directing notes.")
    def frame(key):
        path = paths.get(key)
        return LocalFrame(path, hashlib.sha256(path.read_bytes()).hexdigest()) if path else None
    machine = LtxDirector()
    machine.available()
    result = machine.render(scratch, uuid4().hex, shot, style, frame("first"), frame("last"))
    receipt = {k: result[k] for k in ("model", "revision", "seed", "profile", "effectivePrompt") if k in result}
    if result.get("workflow"):
        receipt["workflowSha256"] = hashlib.sha256(compact(result["workflow"])).hexdigest()
    return receipt, {"video": scratch / "clip.mp4"}


def video_info(film, path, scratch):
    info = film.inspect(path, scratch)
    stream = next((s for s in info["streams"] if s["codec_type"] == "video"), {})
    # Refuse unbounded work before decoding the full file.
    length = duration(stream, info.get("format", {}))
    if (not length or length > 601 or not 0 < stream.get("width", 0) <= 4096
            or not 0 < stream.get("height", 0) <= 4096):
        raise invalid("The worker requires a timed video of up to 600 seconds and up to 4096 px per side.")
    return stream, length


def guide_result(stage, data, paths, scratch):
    if "frame" in paths:
        return {"source": "provided PNG"}, {"frame": paths["frame"]}
    if "video" in paths:
        film = FFmpegFilm(encoder())
        stream, _ = video_info(film, paths["video"], scratch)
        count = int(stream.get("nb_frames", "0"))
        fallback = max(0, count - 1) if stage == "continuity" else 0
        index = integer(data.get("index", fallback), 0, min(14400, max(0, count - 1)), "Invalid guide frame index.")
        target = scratch / "selected.png"
        DirectorMedia(film).frame(paths["video"], index, target)
        return {"index": index}, {"frame": target}
    if stage == "guides" and data.get("prompt"):
        result = bridges.generate("image", checked_text(data.get("prompt"), 2200), scratch)
        return {"source": result["source"]}, {"frame": scratch / result["url"]}
    raise invalid("Supply a still or a video for this frame operation.")


def sound_result(stage, data, paths, scratch, provider):
    out = scratch / "produced.wav"
    if stage == "mix":
        seconds = integer(data.get("seconds"), 1, 600, "Invalid audio duration.")
        tracks = [p for k in ("source", "voice", "music", "effects") if (p := paths.get(k))]
        if not tracks:
            raise invalid("Supply at least one audio track to mix.")
        command = [encoder(), "-v", "error", "-nostdin", "-xerror"]
        for p in tracks:
            command.extend(["-protocol_whitelist", "file", "-f", "wav", "-i", p])
        graph = f"amix=inputs={len(tracks)}:duration=longest:normalize=1,apad,atrim=duration={seconds}"
        if provider == "bento-api":
            graph += f",loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000,apad,atrim=end_sample={seconds*48000}"
        command.extend(["-filter_complex", graph, "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", out])
        run(command, scratch, 180, "The worker could not mix the stems.")
        return {"stems": len(tracks), "seconds": seconds}, {"audio": out}
    audio = assets_module()
    shots = worker_shots(data)
    if stage == "voice":
        from film_languages import language
        from film_voice_packs import selected_voice
        lang=language(data.get("language","uk"))["id"]
        voice=selected_voice(lang,data.get("options",{}).get("speaker","auto"))
        if not voice["installed"]:
            raise invalid("Install a compatible voice for this Film language on the worker.")
        result = audio.voice_stem(out, shots, voice["id"],get_choice(data,"pace",range(75,136),100),
                                  encoder(),run,language=lang)
    elif stage == "effects":
        result = audio.foley(out, shots, get_choice(data, "cue", ("auto", *audio.EFFECTS), "auto"))
    else:
        total = sum(shot.seconds for shot in shots)
        result = audio.score(out, total, get_choice(data, "tempo", range(60, 181), 120),
                             get_choice(data, "mood", audio.MOODS, "upbeat"))
    return result, {"audio": out}


def film_result(stage, data, paths, scratch, provider):
    if "video" not in paths:
        raise invalid("Supply the assembled film to the finishing stage.")
    source = paths["video"]
    film = FFmpegFilm(encoder())
    stream, length = video_info(film, source, scratch)
    if stage == "qc":
        args = [film.probe, "-v", "error", "-threads", "2", "-select_streams", "v:0", "-count_frames",
                "-show_entries", "stream=nb_read_frames", "-of", "default=nokey=1:noprint_wrappers=1",
                *film.input_options(source), source]
        frames = int(run(args, scratch, 600, "Could not count the film frames on this worker.").strip())
        expected = integer(data.get("frames", frames), 1, 14401, "Invalid expected frame count.")
        rate = Fraction(stream.get("avg_frame_rate", "0"))
        if provider == "bento-api":
            from stage_runners import full_decode
            full_decode(film, source, expected, scratch)
        return {"passed": frames == expected and rate == 24, "frames": frames, "seconds": float(length),
                "decodedAll": provider == "bento-api"}, {}
    output = scratch / "finished.mp4"
    # The upstream Director already stamped both streams; preserve their timeline.
    encode = ["-c:v","copy"] if provider == "bento-api" else ["-c:v","libx264","-crf","18","-preset","veryfast","-pix_fmt","yuv420p"]
    cmd = [film.encoder, "-v", "error", "-nostdin", "-xerror", *film.input_options(source), "-i", source,
           "-map", "0:v:0", "-map", "0:a:0?", "-map_metadata", "-1", *encode, "-c:a", "copy", "-movflags", "+faststart", output]
    run(cmd, scratch, 600, "The self-hosted encoder could not finish the film.")
    _, produced = video_info(film, output, scratch)
    if abs(produced - length) > Fraction(1, 48):
        raise invalid("The worker's finished film has a different duration.", 422)
    outputs = {"video": output}
    if "captions" in paths:
        outputs["captions"] = paths["captions"]
    return {"seconds": float(produced), "codec": "H.264"}, outputs


def process_stage(stage, data, paths, scratch, provider="cog-api"):
    if stage == "script":
        return story_result(data)
    if stage == "video":
        return shot_result(data, paths, scratch)
    if stage in {"guides", "continuity"}:
        info, result = guide_result(stage, data, paths, scratch)
        if stage == "continuity" and provider == "bento-api":
            film = FFmpegFilm(encoder())
            source = result["frame"]
            film.source_info({"input":(source,"image")},scratch)
            output = scratch/"decoded-join.png"
            run([film.encoder,"-v","error","-nostdin","-xerror",*film.input_options(source),"-i",source,
                 "-map_metadata","-1","-frames:v","1","-threads","1",output],scratch,30,"Could not verify join pixels.")
            return {**info,"verifiedPixels":True},{"frame":output}
        return info, result
    if stage in {"voice", "music", "effects", "mix"}:
        return sound_result(stage, data, paths, scratch, provider)
    if stage == "captions":
        shots = worker_shots(data)
        import textwrap
        def caption(shot):
            if provider == "cog-api":
                return shot.caption
            return "\n".join(textwrap.fill(line, width=38, break_long_words=False, break_on_hyphens=False)
                             for line in shot.caption.splitlines())
        cut = Cut(scenes=tuple(Scene(s.id, s.id, 0, s.frames, "", caption(s)) for s in shots))
        return {"cues": sum(bool(shot.caption) for shot in shots)}, {"captions": subtitles(cut).encode("utf-8")}
    return film_result(stage, data, paths, scratch, provider)


def worker_job(job, worker_id, provider="cog-api"):
    if not isinstance(job, dict) or job.get("protocol") != 1 or job.get("stage") not in INPUTS:
        raise invalid("Unknown stage worker contract.")
    stage, call = job["stage"], job.get("call")
    engine = ENGINES[stage] + "/" + provider + "-v2"
    base = {"protocol": 1, "call": call, "stage": stage, "workerId": worker_id, "engine": engine}
    if call == "describe":
        return {**base, "available": available(stage)}
    if call != "run" or not isinstance(job.get("project"), str) or not HEX.fullmatch(job["project"]):
        raise invalid("A run must select a Film project.")
    data = job.get("data")
    if not isinstance(data, dict) or len(compact(data)) > DATA_LIMIT:
        raise invalid("Invalid stage parameters.")
    packets = unpack_files(job.get("files"), INPUTS[stage])
    with TemporaryDirectory(prefix="studio-stage-worker-") as directory:
        scratch = Path(directory)
        paths = {}
        for key, raw in packets.items():
            path = scratch / (key + SUFFIXES.get(key, ".wav"))
            path.write_bytes(raw)
            paths[key] = path
        out, files = process_stage(stage, data, paths, scratch, provider)
        return {**base, "project": job["project"], "data": out,
                "files": pack_files(files, set(OUTPUTS[stage]) | ({"captions"} if stage == "export" else set()))}


class WorkerHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def output(self, status, body):
        data = compact(body)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if self.path != PROVIDERS[self.server.provider]:
            return self.output(404, {"error": "Unknown route."})
        tokens = self.headers.get_all("Authorization") or []
        if len(tokens) != 1 or not hmac.compare_digest(tokens[0].encode("utf-8"), self.server.bearer):
            return self.output(401, {"error": "Worker authentication required."})
        sizes = self.headers.get_all("Content-Length") or []
        if (len(sizes) != 1 or not sizes[0].isdigit() or len(sizes[0]) > 10
                or not 0 < int(sizes[0]) <= WIRE_LIMIT or self.headers.get("Transfer-Encoding")
                or self.headers.get_content_type() != "application/json"):
            return self.output(400, {"error": "Invalid JSON request length or type."})
        if not self.server.lane.acquire(blocking=False):
            return self.output(409, {"error": "A worker stage is already running."})
        try:
            self.connection.settimeout(60)
            envelope = json.loads(self.rfile.read(int(sizes[0])))
            if self.server.provider == "cog-api":
                job = json.loads(envelope["input"]["job"])
            else:
                job = envelope["job"]
            result = worker_job(job, self.server.worker_id, self.server.provider)
            self.output(200, {"status": "succeeded", "output": result} if self.server.provider == "cog-api" else result)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, RecursionError, ImportError, ZeroDivisionError):
            self.output(422, {"error": "The selected stage could not be completed."})
        finally:
            self.server.lane.release()


def make_server(provider, port, worker_id, key):
    if provider not in PROVIDERS or not re.fullmatch(r"[\w .:/@+-]{1,100}", worker_id, re.ASCII):
        raise ValueError("Select a supported provider and stable worker ID.")
    if not isinstance(key, str) or not re.fullmatch(r"[\x21-\x7e]{8,512}", key):
        raise ValueError("Set STUDIO_STAGE_WORKER_KEY to a private worker bearer token.")
    server = ThreadingHTTPServer(("127.0.0.1", port), WorkerHandler)
    server.provider, server.worker_id = provider, worker_id
    server.bearer, server.lane = ("Bearer " + key).encode("ascii"), threading.Lock()
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", required=True, choices=tuple(PROVIDERS))
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--worker-id", required=True)
    args = parser.parse_args()
    with make_server(args.provider, args.port, args.worker_id, os.getenv("STUDIO_STAGE_WORKER_KEY")) as server:
        server.serve_forever()

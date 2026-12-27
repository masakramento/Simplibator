"""Generate a bounded instrumental score with local, native ACE-Step 1.5 ComfyUI nodes.

The upstream native workflow is credited in RECIPE. Its MIT notice is in stage_music_ace_recipe_LICENSE.txt.
"""
from array import array
from fractions import Fraction
from functools import lru_cache
import hashlib
import json
import math
import re
import sys
import time
from urllib import parse, request
from uuid import UUID, uuid4
import wave

import bridges
from film_core import film_error, integer
from film_ffmpeg import run
from stage_music_ace_edit import apply, clean_settings, editable_fields
import stage_music_ace_install as package


RATE = 48000
MAX_DURATION = 600
RECIPE = "https://github.com/Comfy-Org/workflow_templates/blob/3e0d149bff40f931538b918f0d6df7e232fcc17b/templates/audio_ace_step_1_5_checkpoint.json"
CUES = {
    "upbeat": ("C major", "Cheerful, nimble cartoon chamber score. Bright marimba and pizzicato strings trade a "
                         "short syncopated four-note hook over upright bass and crisp brushed drums. "
                         "Playful accents, springy motion, sunny resolved cadences."),
    "gentle": ("F major", "Tender, warm chamber score. Muted plucked strings and soft piano trade an unhurried "
                         "melody over swaying brushed percussion and a warm upright bass. Leave room for dialogue."),
    "curious": ("D minor", "Mischievous cartoon mystery score. Pizzicato double bass walks under a short "
                          "staccato clarinet motif. Marimba answers with little syncopations and wooden percussion."),
}
NODES = ("CheckpointLoaderSimple", "TextEncodeAceStepAudio1.5", "ConditioningZeroOut", "ModelSamplingAuraFlow",
         "EmptyAceStep1.5LatentAudio", "KSampler", "VAEDecodeAudio", "SaveAudio")


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


LOCAL_HTTP = request.build_opener(request.ProxyHandler({}), NoRedirect())


def comfy_json(endpoint, data=None):
    body = json.dumps(data).encode() if data is not None else None
    req = request.Request(bridges.COMFY + endpoint, body, headers={"Content-Type":"application/json"})
    try:
        with LOCAL_HTTP.open(req, timeout=12) as response:
            raw = response.read(4 * 1024 * 1024 + 1)
        if len(raw) > 4 * 1024 * 1024:
            raise ValueError("Oversized ComfyUI response")
        record = json.loads(raw)
        if isinstance(record, dict):
            return record
    except (OSError, ValueError) as exc:
        raise film_error("The local ComfyUI music service could not complete the request.", "stage_comfy", 503) from exc
    raise film_error("ComfyUI returned invalid music job details.", "stage_comfy", 422)


def music_options(values):
    mood = values.get("mood", "upbeat")
    if not isinstance(mood, str) or mood not in CUES:
        raise film_error("Choose an available ACE-Step score mood.", "stage_option")
    tempo = integer(values.get("tempo", 120), 80, 168, "Choose a score tempo from 80 to 168 BPM.")
    seed = integer(values.get("seed", 42), 0, 2**31-1, "Choose a supported music seed.")
    prompt = values.get("musicPrompt", "")
    if not isinstance(prompt, str) or len(prompt) > 1000 or any(ord(char) < 32 and char not in "\n\t\r" for char in prompt):
        raise film_error("Enter a music direction of up to 1,000 characters.", "stage_option")
    return mood, tempo, seed, " ".join(prompt.split())


def check_inputs(options):
    music_options(options)
    clean_settings(options.get("workflowSettings", {}))
    if not package.available():
        raise film_error("Install the reviewed ACE-Step 1.5 Turbo checkpoint from Templates first.", "stage_music_missing", 409)
    checkpoint_name()


def checkpoint_name():
    info = comfy_json("/object_info/CheckpointLoaderSimple")
    names = info.get("CheckpointLoaderSimple", {}).get("input", {}).get("required", {}).get("ckpt_name", [[]])[0]
    if isinstance(names, list):
        for name in names:
            if isinstance(name, str) and name.replace("\\", "/") == package.COMFY_NAME:
                native_nodes(int(time.monotonic() // 30))
                return name
    raise film_error("ComfyUI has not registered the installed ACE-Step checkpoint.", "stage_music_missing", 409)


@lru_cache(maxsize=2)
def native_nodes(interval):
    for kind in NODES[1:]:
        if kind not in comfy_json("/object_info/" + parse.quote(kind)):
            raise film_error("The local ComfyUI installation is missing native ACE-Step node " + kind + ".",
                             "stage_music_missing", 409)
    return True


def segment_plan(seconds, tempo):
    integer(seconds, 1, MAX_DURATION, "Use an ACE-Step timeline between 1 and 600 seconds.")
    integer(tempo, 80, 168, "Choose a score tempo from 80 to 168 BPM.")
    total = RATE * seconds
    bar = Fraction(240 * RATE, tempo)
    # Use whole four-bar phrases where possible; equalize the duration of long sections
    # to avoid replacing the last few seconds with an unrelated one-bar coda.
    max_bars = int((60 * RATE - bar) / (4 * bar)) * 4
    max_advance = int(max_bars * bar)
    count = 1 if seconds <= 60 else math.ceil((total - bar) / max_advance)
    starts = [0]
    for index in range(1, count):
        boundary_bars = round(total * index / (count * 4 * bar)) * 4
        # Clamp at both ends so all remaining sections fit the memory bound.
        minimum = math.ceil((total - bar - (count-index) * max_advance) / (4 * bar)) * 4
        maximum = round(Fraction(starts[-1], 1) / bar) + max_bars
        starts.append(round(min(max(boundary_bars, minimum), maximum) * bar))
    overlap = round(bar)
    parts = []
    for index, start in enumerate(starts):
        end = total if index + 1 == count else starts[index+1] + overlap
        samples = end - start
        parts.append({"startSample": start, "samples": samples, "overlapSamples": overlap if index else 0,
                      "generatedSeconds": min(60, max(10, math.ceil(Fraction(samples, RATE))))})
    return parts


def workflow(checkpoint, mood, bpm, prompt, seed, seconds, prefix):
    key, direction = CUES[mood]
    tags = ("Instrumental background music for animation. " + direction + " Acoustic instrumental ensemble throughout. "
            "No vocals, no spoken words, no choir. " + prompt).strip()
    node = bridges.node
    return {
        "1":node("CheckpointLoaderSimple", ckpt_name=checkpoint),
        "2":node("TextEncodeAceStepAudio1.5", clip=["1",1], tags=tags, lyrics="[Instrumental]",
                 seed=seed, bpm=bpm, duration=float(seconds), timesignature="4", language="unknown", keyscale=key,
                 generate_audio_codes=True, cfg_scale=2.0, temperature=0.85, top_p=0.9, top_k=0, min_p=0.0),
        "3":node("ConditioningZeroOut", conditioning=["2",0]),
        "4":node("ModelSamplingAuraFlow", model=["1",0], shift=3.0),
        "5":node("EmptyAceStep1.5LatentAudio", seconds=float(seconds), batch_size=1),
        "6":node("KSampler", model=["4",0], positive=["2",0], negative=["3",0], latent_image=["5",0],
                 seed=seed, steps=8, cfg=1.0, sampler_name="euler", scheduler="simple", denoise=1.0),
        "7":node("VAEDecodeAudio", samples=["6",0], vae=["1",2]),
        "8":node("SaveAudio", audio=["7",0], filename_prefix="audio/" + prefix),
    }


def build_graph(options, seconds, *, section=0, checkpoint=None, prefix="Studio-ACE-Preview"):
    mood, tempo, seed, prompt = music_options(options)
    parts = segment_plan(seconds, tempo)
    integer(section, 0, len(parts)-1, "Choose an existing ACE-Step music section.")
    graph = workflow(checkpoint or package.COMFY_NAME, mood, tempo, prompt, (seed+section*65537)%2**31,
                     parts[section]["generatedSeconds"], prefix)
    return apply(graph, options.get("workflowSettings", {}))


def download_flac(descriptor, prefix, path):
    filename = descriptor.get("filename", "")
    if (descriptor.get("subfolder") != "audio" or descriptor.get("type") != "output"
            or not isinstance(filename, str) or not re.fullmatch(re.escape(prefix) + r"_\d{5,8}_?\.flac", filename)):
        raise film_error("ComfyUI returned a music file from another job.", "stage_music_output", 422)
    query = parse.urlencode({"filename": filename, "subfolder": "audio", "type": "output"})
    limit = 32*1024*1024
    with LOCAL_HTTP.open(bridges.COMFY + "/view?" + query, timeout=30) as response, path.open("xb") as out:
        size = response.headers.get("Content-Length")
        if size and not 0 < int(size) <= limit:
            raise film_error("ComfyUI returned an oversized audio file.", "stage_music_output", 422)
        total = 0
        while block := response.read(256*1024):
            total += len(block)
            if total > limit:
                raise film_error("The ComfyUI music result exceeds the section limit.", "stage_music_output", 422)
            out.write(block)
    with path.open("rb") as source:
        if source.read(4) != b"fLaC":
            raise film_error("The ComfyUI result is not lossless FLAC audio.", "stage_music_output", 422)


def run_section(graph, prefix, path):
    response = comfy_json("/prompt", {"prompt":graph, "client_id":str(uuid4())})
    try:
        job = str(UUID(response["prompt_id"]))
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        raise film_error("ComfyUI did not accept the ACE-Step recipe.", "stage_music_job", 422) from exc
    deadline = time.monotonic() + 1800
    while time.monotonic() < deadline:
        record = comfy_json("/history/" + job).get(job)
        if record:
            status = record.get("status", {})
            if status.get("status_str") != "success" or not status.get("completed"):
                raise film_error(f"Local ACE-Step generation failed. Check ComfyUI job {job}.", "stage_music_job", 422)
            outputs = record.get("outputs", {}).get("8", {}).get("audio", [])
            if len(outputs) != 1 or not isinstance(outputs[0], dict):
                raise film_error(f"ComfyUI job {job} returned no single music section.", "stage_music_output", 422)
            download_flac(outputs[0], prefix, path)
            return job
        time.sleep(1.25)
    raise film_error(f"ComfyUI music job {job} did not finish in 30 minutes.", "stage_music_job", 504)


def inspect_flac(film, path, seconds, work):
    args = ["-protocol_whitelist", "file", "-max_streams", "1", "-f", "flac"]
    blob = run([film.probe, "-v", "error", *args, "-show_entries",
                "stream=codec_name,channels,sample_rate,duration_ts,time_base", "-of", "json", path],
               work, 15, "Could not read the ACE-Step audio section.")
    try:
        tracks = json.loads(blob)["streams"]
        info = tracks[0]
        length = int(info["duration_ts"]) * Fraction(info["time_base"])
        if (len(tracks) != 1 or info["codec_name"] != "flac" or int(info["sample_rate"]) != RATE
                or info["channels"] not in (1,2) or abs(length - seconds) > Fraction(1, 10)):
            raise ValueError()
    except (KeyError, IndexError, ValueError, ZeroDivisionError) as exc:
        raise film_error("The returned ACE-Step section has the wrong duration or audio format.", "stage_music_output", 422) from exc
    return args, round(length * RATE)


def assemble(film, paths, parts, target, seconds):
    inputs, filters = [], []
    for index, (path, part) in enumerate(zip(paths, parts)):
        opts, generated = inspect_flac(film, path, part["generatedSeconds"], target.parent)
        part["generatedSamples"] = generated
        inputs += [*opts, "-i", path]
        # A sub-latent rounding discrepancy at the end is under 100 ms.
        filters.append(f"[{index}:a:0]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                       f"apad,atrim=end_sample={part['samples']},asetpts=N/SR/TB[s{index}]")
    current = "s0"
    for index, part in enumerate(parts[1:],1):
        filters.append(f"[{current}][s{index}]acrossfade=ns={part['overlapSamples']}:c1=qsin:c2=qsin[b{index}]")
        current = f"b{index}"
    total = seconds * RATE
    fade = min(RATE // 2, total // 4)
    filters.append(f"[{current}]afade=t=in:ss=0:ns={min(2400,fade)},afade=t=out:ss={total-fade}:ns={fade},"
                   f"alimiter=limit=0.95:level=0:latency=1,atrim=end_sample={total}[out]")
    run([film.encoder, "-nostdin", "-v", "error", "-xerror", *inputs, "-filter_complex", ";".join(filters),
         "-map", "[out]", "-map_metadata", "-1", "-map_chapters", "-1", "-ac", "2", "-ar", str(RATE),
         "-c:a", "pcm_s16le", target], target.parent, 180, "Could not assemble the ACE-Step music sections.")
    peak = 0
    # Inspect each section's own interior. A valid opening and ending must not mask a silent middle section.
    for part in parts:
        part["peakPcm16"] = 0
    with wave.open(str(target), "rb") as stream:
        if (stream.getnchannels(), stream.getsampwidth(), stream.getframerate(), stream.getnframes()) != (2,2,RATE,total):
            raise film_error("The ACE-Step soundtrack does not match the film timeline.", "stage_music_output", 422)
        index, position = 0, 0
        while raw := stream.readframes(RATE):
            pcm = array("h")
            pcm.frombytes(raw)
            if sys.byteorder == "big":
                pcm.byteswap()
            window_peak = max(abs(min(pcm)), max(pcm))
            peak = max(peak, window_peak)
            stop = position + len(pcm)//2
            while index+1 < len(parts) and position >= parts[index+1]["startSample"]:
                index += 1
            part = parts[index]
            end = parts[index+1]["startSample"] if index+1 < len(parts) else total
            if position >= part["startSample"] + part["overlapSamples"] and stop <= end:
                part["peakPcm16"] = max(part["peakPcm16"], window_peak)
            position = stop
    for index, part in enumerate(parts):
        if part["peakPcm16"] < 64:
            raise film_error(f"ACE-Step section {index+1} is silent. Try another seed or music direction.",
                             "stage_music_output", 422)
    return peak


def render_score(target, plan, options, film):
    check_inputs(options)
    if not package.verify_install():
        raise film_error("The ACE-Step model or license files failed integrity verification.", "stage_music_missing", 409)
    checkpoint = checkpoint_name()
    mood, tempo, seed, prompt = music_options(options)
    seconds = sum(shot.seconds for shot in plan.shots)
    parts = segment_plan(seconds, tempo)
    scratch = target.parent / "ace-step"
    scratch.mkdir()
    sources = []
    for index, part in enumerate(parts):
        part_seed = (seed + index * 65537) % 2**31
        prefix = "Studio-ACE-" + uuid4().hex
        graph = build_graph(options, seconds, section=index, checkpoint=checkpoint, prefix=prefix)
        source = scratch / f"section-{index+1}.flac"
        with bridges.GPU_LOCK:
            job = run_section(graph, prefix, source)
        graph_hash = hashlib.sha256(json.dumps(graph,sort_keys=True).encode()).hexdigest()
        part.update(seed=part_seed, comfyJob=job, graphSha256=graph_hash, workflow=graph)
        sources.append(source)
    peak = assemble(film, sources, parts, target, seconds)
    return {"engine":"ACE-Step 1.5 Turbo", "modelSha256":package.SHA256, "modelRevision":package.REVISION,
            "recipe":RECIPE, "steps":graph["6"]["inputs"]["steps"], "sampler":graph["6"]["inputs"]["sampler_name"],
            "audioCodes":graph["2"]["inputs"]["generate_audio_codes"], "instrumental":True,
            "seed":seed, "mood":mood, "tempo":tempo, "musicPrompt":prompt, "sampleRate":RATE,
            "samples":RATE*seconds, "channels":2, "peakPcm16":peak, "sections":parts}

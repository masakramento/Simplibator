"""Condition both LTX 2.5 denoising stages on a pinned, local performance recording."""

import json
import re
import wave
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from urllib import request
from urllib.parse import urlsplit
from uuid import uuid4

import bridges
from director_core import FPS, MAX_SHOT_SECONDS
from film_core import film_error
from film_ffmpeg import FFmpegFilm

MODEL = "ltx25-a2v"
RECIPE = "db476dacc1469b2f17ccc5735693916afcb6fac1"
LICENSE = "LTX-2.x Community License"
RATE = 48000
PRESETS = {
    "performance": (
        "One visible performer articulates the supplied voice in time. Keep the lips readable, close them "
        "during rests, and follow the recorded syllables and breathing. Keep the face natural and recognizable."
    ),
    "instrumental": (
        "Let the performed movement follow the supplied music's rhythm, accents and rests. "
        "The action can continue through instrumental passages."
    ),
}
MAX_WAVE = RATE * MAX_SHOT_SECONDS * 4 + 65536


def invalid(message):
    return film_error(message, "director_clip_audio", 422)


def prompt_for(preset):
    if preset not in PRESETS:
        raise invalid("Select a supported audio performance preset.")
    return PRESETS[preset]


def condition(graph, audio):
    """The original wave goes to CreateVideo. Zero-masked source latents enter both AV samplers."""
    node = bridges.node
    graph["601"] = node("LoadAudio", audio=audio["masterUpload"])
    conditioning = ["601", 0]
    if audio["conditioningUpload"] != audio["masterUpload"]:
        graph["605"] = node("LoadAudio", audio=audio["conditioningUpload"])
        conditioning = ["605", 0]
    graph["602"] = node("LTXVAudioVAEEncode", audio=conditioning, audio_vae=["386", 0])
    graph["603"] = node("SolidMask", value=0.0, width=64, height=64)
    graph["604"] = node("SetLatentNoiseMask", samples=["602", 0], mask=["603", 0])
    for concat in ("377", "340"):
        graph[concat]["inputs"]["audio_latent"] = ["604", 0]
    graph["370"]["inputs"]["audio"] = ["601", 0]
    del graph["366"], graph["358"]
    return graph


def local_worker(endpoint):
    endpoint = endpoint or bridges.COMFY
    origin = urlsplit(endpoint)
    if (
        origin.scheme != "http"
        or origin.hostname not in {"localhost", "127.0.0.1", "::1"}
        or origin.username
        or origin.password
        or origin.path not in {"", "/"}
        or origin.query
        or origin.fragment
    ):
        raise invalid("Select a local ComfyUI worker for the performance recording.")
    return endpoint.rstrip("/")


def require_audio_nodes(endpoint):
    endpoint = local_worker(endpoint)
    for name, ports in (
        ("LTXVAudioVAEEncode", {"audio", "audio_vae"}),
        ("SetLatentNoiseMask", {"samples", "mask"}),
        ("SolidMask", {"value", "width", "height"}),
    ):
        try:
            node = bridges.read_json(f"{endpoint}/object_info/{name}", timeout=4)
            if not ports <= node[name]["input"]["required"].keys():
                raise KeyError(name)
        except (KeyError, ValueError, TypeError, AttributeError, OSError) as exc:
            raise film_error(
                f"The local ComfyUI worker needs {name} for audio-driven LTX 2.5.", "director_clip_engine", 503
            ) from exc


def input_upload(repo, data, endpoint):
    """Content-addressed, Film-scoped name. Comfy's local multipart input also accepts WAV."""
    endpoint = local_worker(endpoint)
    scope = sha256(str(repo.store.root.resolve()).encode()).hexdigest()[:24]
    subfolder = "StudioClipAudio/" + scope
    name = f"studio-clip-{sha256(data).hexdigest()}.wav"
    boundary = uuid4().hex
    header = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="subfolder"\r\n\r\n{subfolder}\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{name}"\r\n'
        "Content-Type: audio/wav\r\n\r\n"
    ).encode()
    req = request.Request(
        endpoint + "/upload/image",
        header + data + f"\r\n--{boundary}--\r\n".encode(),
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary},
    )
    try:
        with bridges.HTTP.open(req, timeout=30) as response:
            result = json.load(response)
    except (OSError, ValueError) as exc:
        raise invalid("The local ComfyUI worker could not receive the verified performance audio.") from exc
    if (
        not isinstance(result, dict)
        or result.get("name") != name
        or result.get("type") != "input"
        or not isinstance(result.get("subfolder"), str)
        or result.get("subfolder", "").replace("\\", "/") != subfolder
    ):
        raise invalid("The local ComfyUI worker did not confirm the expected performance audio.")
    return subfolder + "/" + name


def upload_slice(repo, path, digest, model_samples, endpoint=None):
    """Decode a bounded PCM16 stereo take. Silence padding conditions only the final partial shot."""
    path = Path(path)
    if (
        type(model_samples) is not int
        or not 1 <= model_samples <= RATE * MAX_SHOT_SECONDS
        or path.is_symlink()
        or not path.is_file()
        or not 44 < path.stat().st_size <= MAX_WAVE
    ):
        raise invalid("The performance audio exceeds the size or duration supported by a shot.")
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise invalid("The performance audio changed before local generation.")
    try:
        with wave.open(BytesIO(data)) as recording:
            count = recording.getnframes()
            if (
                recording.getnchannels() != 2
                or recording.getsampwidth() != 2
                or recording.getframerate() != RATE
                or recording.getcomptype() != "NONE"
                or not 1 <= count <= model_samples
            ):
                raise invalid("The performance needs a 48 kHz stereo PCM recording within the shot bounds.")
            pcm = recording.readframes(count)
            if len(pcm) != count * 4:
                raise invalid("The performance audio ended before its declared duration.")
    except (wave.Error, EOFError) as exc:
        raise invalid("The staged performance audio could not be decoded.") from exc
    master = input_upload(repo, data, endpoint)
    conditional = master
    if count < model_samples:
        padded = BytesIO()
        with wave.open(padded, "wb") as output:
            output.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
            output.writeframes(pcm + b"\0" * (4 * (model_samples - count)))
        conditional = input_upload(repo, padded.getvalue(), endpoint)
    return {
        "masterUpload": master,
        "conditioningUpload": conditional,
        "samples": count,
        "modelSamples": model_samples,
    }


def prepare(repo, shot, work, take_id, endpoint=None):
    from film_clip_audio import render_bound_interval

    binding = shot.clip_audio
    prompt_for(binding.preset)
    if not re.fullmatch(r"[0-9a-f]{32}", take_id):
        raise invalid("Select a Film shot for the audio-driven take.")
    require_audio_nodes(endpoint)
    target = work / "clip-audio.wav"
    film = FFmpegFilm(bridges.executable("FFmpeg", "ffmpeg.exe"))
    item = render_bound_interval(repo, film, target, binding)
    info = upload_slice(repo, target, item["sha256"], round(shot.frames * RATE / FPS), endpoint)
    if item["samples"] != info["samples"] or binding.sha256 != item["sourceSha256"]:
        raise invalid("The selected recording does not match the staged performance.")
    return {
        **info,
        "model": MODEL,
        "license": LICENSE,
        "recipeRevision": RECIPE,
        "preset": binding.preset,
        "asset": binding.asset.dto(),
        "sourceSha256": item["sourceSha256"],
        "sha256": item["sha256"],
        "startMs": binding.start_ms,
        "endMs": binding.end_ms,
        "durationMs": item["durationMs"],
        "lastVisibleFrame": (item["durationMs"] * FPS + 999) // 1000 - 1,
        "sampleRate": RATE,
        "url": f"/media/{take_id}/clip-audio.wav",
    }


def restore(repo, receipt):
    """Restore the exact interval to a fresh native session, including the conditioning-only tail."""
    path = repo.verified(receipt["sha256"], receipt["url"])
    info = upload_slice(repo, path, receipt["sha256"], receipt["modelSamples"])
    if info["samples"] != receipt.get("samples") or any(
        info[k][-68:] != receipt.get(k, "")[-68:] for k in ("masterUpload", "conditioningUpload")
    ):
        raise invalid("The saved performance graph and verified audio interval disagree.")
    return info

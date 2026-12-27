"""Fixed local recipes used by Studio commands."""
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path
from threading import Lock, Thread

from video_requests import motion_prompt

ROOT = Path("C:/AI-Studio")
PACKAGE = Path(__file__).resolve().parent
COMFY = "http://127.0.0.1:8188"
OLLAMA = "http://127.0.0.1:11434"
MODEL_DIR = ROOT / "ComfyUI/ComfyUI_windows_portable/ComfyUI/models"
CHECKPOINT = "v1-5-pruned-emaonly-fp16.safetensors"
LLM = "qwen2.5:7b"
LTX_MANIFEST = json.loads((PACKAGE / "ltx25_models.json").read_text(encoding="utf-8"))
GPU_LOCK = Lock()
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def read_json(url, data=None, timeout=8):
    payload = json.dumps(data).encode() if data is not None else None
    request = urllib.request.Request(url, payload, headers={"Content-Type": "application/json"})
    with HTTP.open(request, timeout=timeout) as response:
        return json.load(response)


def portable_ffmpeg():
    if os.getenv("STUDIO_PORTABLE") == "1":
        folder = PACKAGE.parent / "FFmpeg/bin"
        files = [folder / name for name in ("ffmpeg.exe", "ffprobe.exe")]
        try:
            if all(path.is_file() and path.resolve(strict=True) == path and path.stat().st_size for path in files):
                return files[0]
        except (OSError, RuntimeError):
            pass
    return None


def executable(folder, pattern):
    if folder == "FFmpeg" and pattern in ("ffmpeg.exe", "ffprobe.exe"):
        portable = portable_ffmpeg()
        if portable:
            return portable.with_name(pattern)
    return next((ROOT / folder).rglob(pattern), None)


def ltx_files():
    """Prefer the compact Blackwell model and Conv VAE, with official fallbacks."""
    installed = {}
    for role, candidates in LTX_MANIFEST["roles"].items():
        for name in candidates:
            path = MODEL_DIR / name
            try:
                expected_size = LTX_MANIFEST["files"][name][0]
                if path.is_file() and path.stat().st_size == expected_size:
                    installed[role] = path.name
                    break
            except OSError:
                continue
    return installed


def tools_status():
    try:
        comfy = bool(read_json(COMFY + "/system_stats", timeout=1).get("system"))
    except (OSError, ValueError):
        comfy = False
    try:
        models = read_json(OLLAMA + "/api/tags", timeout=1)["models"]
        chat = any(model["name"] == LLM for model in models)
    except (OSError, ValueError, KeyError):
        chat = False
    return {
        "image": comfy and (MODEL_DIR / "checkpoints" / CHECKPOINT).is_file(),
        "video": comfy and ltx_files().keys() == LTX_MANIFEST["roles"].keys(),
        "chat": chat,
        "blender": executable("Blender", "blender.exe") is not None,
    }


def node(kind, **inputs):
    return {"class_type": kind, "inputs": inputs}


def llm(prompt, system, limit, model=None):
    result = read_json(OLLAMA + "/api/chat", {
        "model": model or LLM, "messages": [{"role": "system", "content": system},
                                  {"role": "user", "content": prompt}],
        "keep_alive": 0, "stream": False, "options": {"num_predict": limit}
    }, timeout=120)
    answer = result.get("message", {}).get("content", "").strip()
    if not answer:
        raise RuntimeError("Локальний помічник повернув порожню відповідь.")
    return answer


def image_graph(prompt, seed, prefix, reference=None):
    graph = {
        "1": node("CheckpointLoaderSimple", ckpt_name=CHECKPOINT),
        "2": node("CLIPTextEncode", clip=["1", 1], text=prompt),
        "3": node("CLIPTextEncode", clip=["1", 1], text="watermark, text, low quality"),
        "4": node("EmptyLatentImage", width=640, height=448, batch_size=1),
        "5": node("KSampler", seed=seed, steps=22, cfg=7.0, sampler_name="euler",
                  scheduler="normal", denoise=1.0, model=["1", 0], positive=["2", 0],
                  negative=["3", 0], latent_image=["4", 0]),
        "6": node("VAEDecode", samples=["5", 0], vae=["1", 2]),
        "7": node("SaveImage", images=["6", 0], filename_prefix=prefix),
    }
    if reference:
        graph["8"] = node("LoadImage", image=reference)
        graph["4"] = node("VAEEncode", pixels=["8", 0], vae=["1", 2])
        graph["5"]["inputs"]["denoise"] = 0.55
    return graph


def reference_bytes(path, expected_sha256=None):
    path = Path(path)
    if path.suffix.lower() != ".png" or not path.is_file() or path.stat().st_size > 32 * 1024 * 1024:
        raise ValueError("Для цієї правки потрібне попереднє зображення PNG до 32 МБ.")
    data = path.read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Попередня версія має пошкоджене зображення.")
    if expected_sha256 is not None and hashlib.sha256(data).hexdigest() != expected_sha256:
        raise ValueError("The first frame file has changed. Import it as a new image.")
    return data


def upload_reference(path, expected_sha256=None, *, endpoint=None, filename=None):
    data = reference_bytes(path, expected_sha256)
    filename = filename or ("studio-ref-" + uuid.uuid4().hex + ".png")
    if not re.fullmatch(r"studio-ref-[0-9a-f]{32}\.png", filename):
        raise ValueError("The local guide must use a Studio-generated filename.")
    boundary = uuid.uuid4().hex
    parts = [f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"{filename}\"\r\nContent-Type: image/png\r\n\r\n".encode(),
             data, f"\r\n--{boundary}--\r\n".encode()]
    request = urllib.request.Request((endpoint or COMFY) + "/upload/image", b"".join(parts), headers={
        "Content-Type": "multipart/form-data; boundary=" + boundary
    })
    with HTTP.open(request, timeout=20) as response:
        uploaded = json.load(response)
    if uploaded.get("name") != filename or uploaded.get("type") != "input" or uploaded.get("subfolder"):
        raise RuntimeError("ComfyUI не підтвердив збереження референсу.")
    return filename


def video_graph(prompt, seed, prefix, reference=None, *, weights=None, encoder_device=None):
    if encoder_device is None:
        from workstation_profile import encoder_device as automatic_device
        encoder_device = automatic_device() if weights is None else "default"
    weights = weights if weights is not None else ltx_files()
    if weights.keys() != LTX_MANIFEST["roles"].keys():
        raise RuntimeError("Файли LTX 2.5 ще не готові. Завершіть встановлення ваг.")
    # Official LTX 2.5 distilled, two-stage, with fixed dimensions and no prompt enhancer.
    graph = {
        "384": node("UNETLoader", unet_name=weights["transformer"], weight_dtype="default"),
        "385": node("VAELoader", vae_name=weights["video_vae"]),
        "386": node("VAELoader", vae_name=weights["audio_vae"]),
        "387": node("CLIPLoader", clip_name=weights["encoder"], type="ltxv", device=encoder_device),
        "364": node("CLIPTextEncode", clip=["387", 0], text=prompt),
        "373": node("CLIPTextEncode", clip=["387", 0], text="blur, watermark"),
        "365": node("LTXVConditioning", positive=["364", 0], negative=["373", 0], frame_rate=24.0),
        "388": node("LTXVDualCFGGuider", model=["384", 0], positive=["365", 0],
                    negative=["365", 1], video_cfg=1.0, audio_cfg=1.0),
        "356": node("EmptyLTXVLatentVideo", width=320, height=192, length=49, batch_size=1),
        "366": node("LTXVEmptyLatentAudio", audio_vae=["386", 0], frames_number=49, frame_rate=24, batch_size=1),
        "377": node("LTXVConcatAVLatent", video_latent=["356", 0], audio_latent=["366", 0]),
        "352": node("KSamplerSelect", sampler_name="euler_ancestral"),
        "339": node("RandomNoise", noise_seed=seed),
        "338": node("RandomNoise", noise_seed=42),
        "404": node("ManualSigmas", sigmas="1.0, 0.99375, 0.9875, 0.98125, 0.975, 0.909375, 0.725, 0.421875, 0.0"),
        "395": node("ManualSigmas", sigmas="0.85, 0.7250, 0.4219, 0.0"),
        "344": node("SamplerCustomAdvanced", noise=["339", 0], guider=["388", 0], sampler=["352", 0],
                    sigmas=["404", 0], latent_image=["377", 0]),
        "367": node("LTXVSeparateAVLatent", av_latent=["344", 0]),
        "371": node("LatentUpscaleModelLoader", model_name=weights["upscaler"]),
        "348": node("LTXVLatentUpsampler", samples=["367", 0], upscale_model=["371", 0], vae=["385", 0]),
        "340": node("LTXVConcatAVLatent", video_latent=["348", 0], audio_latent=["367", 1]),
        "368": node("SamplerCustomAdvanced", noise=["338", 0], guider=["388", 0], sampler=["352", 0],
                    sigmas=["395", 0], latent_image=["340", 0]),
        "369": node("LTXVSeparateAVLatent", av_latent=["368", 0]),
        "374": node("VAEDecodeTiled", samples=["369", 0], vae=["385", 0], tile_size=512, overlap=64,
                    temporal_size=64, temporal_overlap=16),
        "358": node("LTXVAudioVAEDecode", samples=["369", 1], audio_vae=["386", 0]),
        "370": node("CreateVideo", images=["374", 0], audio=["358", 0], fps=24.0),
        "75": node("SaveVideo", video=["370", 0], filename_prefix=prefix, format="mp4", codec="auto"),
    }
    if reference:
        graph.update({
            "501": node("LoadImage", image=reference),
            "502": node("LTXVPreprocess", image=["501", 0], img_compression=18),
            "503": node("LTXVImgToVideoInplace", vae=["385", 0], image=["502", 0], latent=["356", 0],
                        strength=0.7, bypass=False),
            "504": node("LTXVImgToVideoInplace", vae=["385", 0], image=["502", 0], latent=["348", 0],
                        strength=1.0, bypass=False),
        })
        graph["377"]["inputs"]["video_latent"] = ["503", 0]
        graph["340"]["inputs"]["video_latent"] = ["504", 0]
    return graph


def render(action, prompt, outdir, reference=None, *, video_preset="standard", reference_sha256=None):
    status = tools_status()
    is_image = action in ("image", "refine")
    if not status["image" if is_image else "video"]:
        if action == "video":
            raise RuntimeError("Для катсцени запустіть ComfyUI та завантажте п’ять файлів LTX 2.5 через ярлик на робочому столі.")
        raise RuntimeError("Запустіть ComfyUI та перевірте модель Stable Diffusion 1.5.")
    model_prompt = prompt
    if status["chat"] and re.search("[А-Яа-яІіЇїЄєҐґ]", prompt):
        model_prompt = llm(prompt, "Translate this visual description into English. Output only the translation.", 450)
    seed = secrets.randbits(48)
    source = "Stable Diffusion 1.5" if is_image else "LTX 2.5"
    prefix = "Studio/" + uuid.uuid4().hex
    if action == "refine" and not reference:
        raise ValueError("Спершу виберіть попередню версію із зображенням.")
    if is_image:
        uploaded = upload_reference(reference) if action == "refine" else None
        graph = image_graph(model_prompt, seed, prefix, uploaded)
    else:
        model_prompt = motion_prompt(model_prompt, video_preset, reference is not None)
        uploaded = upload_reference(reference, reference_sha256) if reference else None
        graph = video_graph(model_prompt, seed, prefix, uploaded)
    job = read_json(COMFY + "/prompt", {"prompt": graph})["prompt_id"]
    deadline = time.monotonic() + (240 if is_image else 3600)
    while time.monotonic() < deadline:
        entry = read_json(COMFY + "/history/" + job).get(job)
        if entry:
            break
        time.sleep(1)
    else:
        raise RuntimeError("Час очікування минув. Перевірте чергу ComfyUI.")
    if entry.get("status", {}).get("status_str") != "success":
        raise RuntimeError("ComfyUI повідомив про помилку генерації. Подробиці є в журналі ComfyUI.")
    output = entry["outputs"]["7" if is_image else "75"]
    ext = ".png" if is_image else ".mp4"
    file = next((f for items in output.values() if isinstance(items, list) for f in items
                 if isinstance(f, dict) and str(f.get("filename", "")).lower().endswith(ext)), None)
    if not file:
        raise RuntimeError("ComfyUI завершив генерацію без очікуваного файла.")
    query = urllib.parse.urlencode({k: file[k] for k in ("filename", "subfolder", "type") if k in file})
    name = "preview" + ext
    with HTTP.open(COMFY + "/view?" + query, timeout=120) as response, (outdir / name).open("wb") as stream:
        shutil.copyfileobj(response, stream)
    recipes = {"refine": "sd15-img2img-v1", "image": "sd15-txt2img-v1", "video": "ltx25-txt2video-v1"}
    recipe = "ltx25-img2video-v1" if action == "video" and reference else recipes[action]
    meta = dict(model=source, seed=seed, workflow=graph, prompt=model_prompt, recipe=recipe)
    if action == "video":
        meta["preset"] = video_preset
    return dict(kind="image" if is_image else "video", preview=name, url=name, reply=None, source=source, meta=meta)


def make_scene(outdir):
    blender = executable("Blender", "blender.exe")
    if not blender:
        raise RuntimeError("Не знайдено Blender у папці Студії.")
    script = PACKAGE.parent / "tools/bridge.py"
    run = subprocess.run([str(blender), "-b", "--factory-startup", "--python-exit-code", "4", "-P",
                          str(script), "--", str(outdir)], capture_output=True, timeout=180,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if run.returncode or not all((outdir / name).is_file() for name in ("Bridge.png", "Bridge.glb", "Bridge.blend")):
        raise RuntimeError("Blender не зміг створити сцену містка.")
    return dict(kind="scene", preview="Bridge.png", url="Bridge.blend", reply="Демонстраційна сцена містка готова до редагування у Blender.", source="Blender")


def make_game(outdir, configs=None):
    from effects import write_effects

    examples = Path(os.environ.get("STUDIO_EXAMPLES", PACKAGE.parent.parent))
    with tempfile.TemporaryDirectory(dir=outdir) as temp:
        folder = Path(temp)
        if not all((examples / name).is_file() for name in ("Bridge.glb", "Bridge.png")):
            make_scene(folder)
            examples = folder
        shutil.copyfile(examples / "Bridge.png", outdir / "Bridge.png")
        write_effects(folder / "effects.json", configs or [])
        with zipfile.ZipFile(outdir / "BridgeGame.zip", "w", zipfile.ZIP_DEFLATED) as game:
            game.write(examples / "Bridge.glb", "Bridge.glb")
            for name in ("project.godot", "World.tscn", "world.gd", "studio_fx.gd"):
                game.write(PACKAGE / "bridges/game" / name, name)
            game.write(folder / "effects.json", "effects.json")
    return dict(kind="game", preview="Bridge.png", url="BridgeGame.zip", source="Godot 4",
                reply="У Godot імпортуйте ZIP і натисніть F6 у сцені World або F5 для запуску. Стрілками проведіть героя через місток до золотого маячка. R починає гру знову.")


def launch_game(artifact, configs=None):
    from effects import write_effects
    from workstation_profile import game_args

    artifact = Path(artifact)
    if artifact.name != "BridgeGame.zip" or not artifact.is_file():
        raise ValueError("Не вдалося знайти збережену версію гри.")
    console = executable("Godot", "*_console.exe")
    if not console:
        raise RuntimeError("Встановіть Godot, щоб запустити гру.")
    engine = console.with_name(console.name.replace("_console.exe", ".exe"))
    if not engine.is_file():
        raise RuntimeError("Не знайдено графічну версію Godot.")

    # Each running copy gets a private writable directory for Godot's import cache.
    temp = tempfile.TemporaryDirectory(prefix="studio-game-", ignore_cleanup_errors=True)
    folder = Path(temp.name)
    try:
        # Save files contain the scene. Execute the trusted installed runtime,
        # including for older snapshots created before effects were added.
        with zipfile.ZipFile(artifact) as game:
            info = game.getinfo("Bridge.glb")
            if info.file_size > 64 * 1024 * 1024:
                raise ValueError("Файл гри перевищує підтримуваний розмір.")
            scene = game.read(info)
            if not scene.startswith(b"glTF\x02\x00\x00\x00"):
                raise ValueError("Гра містить пошкоджену 3D-сцену.")
            (folder / "Bridge.glb").write_bytes(scene)
        for name in ("project.godot", "World.tscn", "world.gd", "studio_fx.gd"):
            shutil.copyfile(PACKAGE / "bridges/game" / name, folder / name)
        write_effects(folder / "effects.json", configs or [])
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        imported = subprocess.run([str(console), "--headless", "--path", temp.name, "--import"],
                                  timeout=120, capture_output=True, creationflags=flags)
        if imported.returncode or not (folder / "Bridge.glb.import").is_file():
            raise RuntimeError("Godot не зміг імпортувати модель у гру.")
        process = subprocess.Popen([str(engine), "--path", temp.name, *game_args()], cwd=folder,
                                   creationflags=flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except BaseException:
        temp.cleanup()
        raise

    def cleanup_after_quit():
        try:
            process.wait()
        finally:
            temp.cleanup()
    Thread(target=cleanup_after_quit, daemon=True).start()
    return {"ok": True, "pid": process.pid}


def generate(action, prompt, outdir, reference=None, *, video_preset="standard", reference_sha256=None):
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    try:
        if action == "scene":
            return make_scene(outdir)
        if action == "game":
            return make_game(outdir)
        with GPU_LOCK:
            if action in ("image", "refine", "video"):
                return render(action, prompt, outdir, reference, video_preset=video_preset,
                              reference_sha256=reference_sha256)
            if action == "chat":
                answer = llm(prompt, "Ти творчий помічник зі створення анімації та ігор. Відповідай українською. Можеш обговорювати ідеї. Зовнішніх дій ти не виконуєш.", 700)
                return dict(kind="chat", preview=None, url=None, reply=answer, source="Qwen2.5 7B")
    except urllib.error.HTTPError as exc:
        raise RuntimeError("Локальний сервіс відхилив запит. Перевірте моделі й журнал сервісу.") from exc
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("Не вдалося завершити локальну дію. Перевірте, чи запущено відповідну програму.") from exc
    raise ValueError("Невідома дія.")

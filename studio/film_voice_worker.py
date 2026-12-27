"""Isolated local PCM generator. Only the parent process selects packages and paths."""
import ctypes
import json
from pathlib import Path, PurePosixPath
import stat
import sys
import wave
import zipfile


def unpack(wheels, root, *, espeak=False):
    """Unpack reviewed wheels into a fresh parent-owned directory. Never execute installers."""
    from shutil import copyfileobj

    for wheel in wheels:
        with zipfile.ZipFile(wheel) as archive:
            for entry in archive.infolist():
                relative = PurePosixPath(entry.filename)
                if (relative.is_absolute() or ".." in relative.parts or "\\" in entry.filename
                        or ":" in entry.filename or stat.S_ISLNK(entry.external_attr >> 16)):
                    raise ValueError("Unexpected archive path")
                if entry.is_dir():
                    continue
                if espeak and not (entry.filename == "espeakng_loader/espeak-ng.dll"
                                   or entry.filename.startswith("espeakng_loader/espeak-ng-data/")):
                    continue
                output = root.joinpath(*relative.parts)
                output.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(entry) as source, output.open("xb") as dest:
                    copyfileobj(source, dest, 512 * 1024)


def piper_lines(settings):
    from importlib import metadata

    if settings.get("wheels"):
        settings["phase"] = "unpack"
        library = Path(settings["scratch"])
        unpack(settings["wheels"], library)
    else:
        library = Path(settings["library"])
    settings["phase"] = "load"
    sys.path.insert(0, str(library))
    if metadata.version("piper-tts") != "1.8.0":
        raise ValueError("Piper runtime version differs from the reviewed package")
    from piper import PiperVoice, SynthesisConfig
    voice = PiperVoice.load(settings["model"], config_path=settings["config"], use_cuda=False)
    actor = settings.get("actor")
    speaker_id = voice.config.speaker_id_map[actor] if actor is not None else 0 if voice.config.num_speakers > 1 else None
    config = SynthesisConfig(speaker_id=speaker_id, length_scale=100 / settings["pace"], volume=.82)
    settings["phase"] = "synth"
    for index, line in enumerate(settings["lines"]):
        if line:
            with wave.open(str(Path(settings["directory"]) / f"line-{index}.wav"), "wb") as dest:
                voice.synthesize_wav(line, dest, syn_config=config)
    return {"sampleRate": voice.config.sample_rate, "engineVersion": "1.8.0", "speakerId": speaker_id}


def espeak_lines(settings):
    if "command" in settings:
        settings["phase"] = "synth"
        return system_lines(settings)
    base = Path(settings["scratch"])
    settings["phase"] = "unpack"
    unpack(settings["wheels"], base, espeak=True)
    loader = base / "espeakng_loader"
    settings["phase"] = "load"
    engine = ctypes.CDLL(str(loader / "espeak-ng.dll"))
    engine.espeak_Initialize.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_int)
    engine.espeak_Info.argtypes = (ctypes.POINTER(ctypes.c_char_p),)
    engine.espeak_Info.restype = ctypes.c_char_p
    engine.espeak_SetVoiceByName.argtypes = (ctypes.c_char_p,)
    engine.espeak_SetParameter.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_int)
    engine.espeak_Synth.argtypes = (ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint,
                                    ctypes.c_int, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p)
    callback_type = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_short), ctypes.c_int, ctypes.c_void_p)
    engine.espeak_SetSynthCallback.argtypes = (callback_type,)
    pcm = bytearray()

    @callback_type
    def receive(samples, count, events):
        if samples and count:
            pcm.extend(ctypes.string_at(samples, count * 2))
        return 0

    # AUDIO_OUTPUT_SYNCHRONOUS, espeakINITIALIZE_DONT_EXIT, UTF-8 text. SSML is off.
    rate = engine.espeak_Initialize(2, 0, str(loader).encode("utf-8"), 0x8000)
    if rate <= 0:
        raise ValueError("eSpeak could not initialize its packaged language data")
    try:
        engine.espeak_SetSynthCallback(receive)
        if engine.espeak_SetVoiceByName(settings["language"].encode("ascii")):
            raise ValueError("The requested eSpeak language is unavailable")
        engine.espeak_SetParameter(1, round(165 * settings["pace"] / 100), 0)
        settings["phase"] = "synth"
        for index, line in enumerate(settings["lines"]):
            if not line:
                continue
            text = line.encode("utf-8")
            pcm.clear()
            if engine.espeak_Synth(text, len(text) + 1, 0, 1, 0, 1, None, None) or engine.espeak_Synchronize() or not pcm:
                raise ValueError("eSpeak returned an empty voice cue")
            with wave.open(str(Path(settings["directory"]) / f"line-{index}.wav"), "wb") as dest:
                dest.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                dest.writeframes(pcm)
        return {"sampleRate": rate, "engineVersion": engine.espeak_Info(None).decode("ascii")}
    finally:
        engine.espeak_Terminate()


def system_lines(settings):
    import subprocess

    rate = None
    for index, line in enumerate(settings["lines"]):
        if not line:
            continue
        name = str(Path(settings["directory"]) / f"line-{index}.wav")
        subprocess.run([settings["command"], "-b", "1", "-v", settings["language"],
                        "-s", str(round(165 * settings["pace"] / 100)), "-w", name, "--stdin"],
                       input=line.encode("utf-8"), capture_output=True, check=True, timeout=60)
        with wave.open(name, "rb") as data:
            rate = data.getframerate()
    return {"sampleRate": rate, "engineVersion": "1.52 (host)"}


if __name__ == "__main__":
    payload = json.load(sys.stdin)
    try:
        result = espeak_lines(payload) if payload["engine"] == "espeak-ng" else piper_lines(payload)
    except Exception as exc:
        # A native error message may contain user dialogue or private paths. Return only structural diagnostics.
        print(json.dumps({"phase": payload.get("phase", "startup"), "type": type(exc).__name__,
                          "errno": getattr(exc, "winerror", None) or getattr(exc, "errno", None)}), file=sys.stderr)
        sys.exit(1)
    print(json.dumps(result))

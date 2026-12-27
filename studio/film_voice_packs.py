"""Select genuinely available local film voices and render cues without network access."""
from functools import lru_cache
from pathlib import Path
import errno
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import wave

from film_core import film_error
from film_languages import language as film_language
from film_voice_install import (ESPEAK, RUNTIME, VOICES, PIPER_REVIEW, complete, descriptor, destination,
                               install_pack, manifests, verified)

PIPER_VERSION = "1.8.0"
FALLBACKS = frozenset({"da", "ga", "hr", "lt", "lv", "mt", "sl"})
UK_MEDIUM = ("7920419ac5f6fd8b6450520f24b52ed5a319cb53dd018fbcd71c9e079cbac84f",
             "4e96e72917ca9b94edc77d6ccfee03a73f450ba2fc1ca93c2e562bc014e5aa55")
UK_SERHIY = ("48e992d9870b7413b90cebaff4c4aac552141ea703a13313d3a9285b60d5a77e",
             "aa1f836148a38ca48585d171706af74e019ac966e1f9230ef1add4f945209557")
UK_SPEAKERS = {"tetiana": "Тетяна", "lada": "Лада", "mykyta": "Микита", "serhiy": "Сергій"}


def legacy_piper():
    configured = os.environ.get("STUDIO_PIPER_DEPS")
    candidates = [Path(configured)] if configured else [
        Path("C:/AI-Studio/engines/piper-uk"),
    ]
    return next((p for p in candidates if (p / "python/piper").is_dir()), candidates[0])


def runtime():
    """Prefer the independently installable, exact package set. Support the established host runtime."""
    spec = descriptor(RUNTIME)
    packaged = destination(RUNTIME)
    if spec["compatible"] and complete(packaged, spec):
        return {"wheels": [str(packaged / f["name"]) for f in spec["files"]]}
    host = legacy_piper() / "python"
    if (host / f"piper_tts-{PIPER_VERSION}.dist-info/METADATA").is_file() and (host / "piper").is_dir():
        return {"library": str(host)}
    return None


def uk_model(actor):
    if actor == "serhiy":
        folder = Path(os.environ.get("STUDIO_PIPER_SERHIY") or "C:/AI-Studio/engines/piper-serhiy")
        return folder / "serhiy.onnx", UK_SERHIY
    return legacy_piper() / "models/uk_UA-ukrainian_tts-medium.onnx", UK_MEDIUM


@lru_cache(maxsize=4)
def system_espeak(executable, mtime):
    """Probe the exact 1.52 ABI on hosts with an externally managed installation."""
    try:
        args = {"capture_output": True, "timeout": 5, "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
        version = subprocess.run([executable, "--version"], **args).stdout.decode("utf-8", "replace")
        if not re.search(r"\b1\.52(?:\.0)?(?:\s|$)", version):
            return ()
        voices = subprocess.run([executable, "--voices"], **args).stdout.decode("utf-8", "replace")
        return tuple(row.split()[1] for row in voices.splitlines() if re.match(r"^\s*\d+\s+", row))
    except (OSError, subprocess.TimeoutExpired):
        return ()


def espeak_runtime(code):
    spec = descriptor(ESPEAK)
    folder = destination(ESPEAK)
    if spec["compatible"] and complete(folder, spec):
        return {"wheels": [str(folder / spec["files"][0]["name"])]}
    command = shutil.which("espeak-ng")
    if command and code in system_espeak(command, Path(command).stat().st_mtime_ns):
        return {"command": command}
    return None


def voice_options(code):
    """Return language-compatible choices, with the actual engine and install state for each."""
    lang = film_language(code)["id"]
    if lang in FALLBACKS:
        spec = descriptor(ESPEAK)
        return [{"id": f"{lang}-espeak", "name": f"eSpeak NG · {film_language(lang)['native']}",
                 "language": lang, "locale": film_language(lang)["bcp47"], "engine": "espeak-ng",
                 "quality": "formant", "installed": bool(espeak_runtime(lang)), "tool": ESPEAK,
                 "datasetLicense": spec["datasetLicense"], "notice": spec["notice"]}]
    available = bool(runtime())
    result = []
    if lang == "uk":
        for speaker, name in UK_SPEAKERS.items():
            model, hashes = uk_model(speaker)
            installed = available and verified(model, hashes[0]) and verified(model.with_suffix(".onnx.json"), hashes[1])
            result.append({"id": speaker, "name": name, "language": "uk", "locale": "uk-UA", "engine": "piper",
                           "quality": "high" if speaker == "serhiy" else "medium", "installed": installed,
                           "tool": "piper-serhiy" if speaker == "serhiy" else None, "requiresTool": RUNTIME,
                           "datasetLicense": "MIT" if speaker == "serhiy" else "CC0", "modelSha256": hashes[0],
                           "notice": ("https://huggingface.co/dmytro-m/uk_UA-serhiy-high/blob/894be295719d64119558770a69728665cd7fc093/NOTICE.md"
                                      if speaker == "serhiy" else PIPER_REVIEW)})
        return result
    for voice in VOICES.values():
        if voice["locale"].split("-")[0] != lang:
            continue
        tool = "film-voice-" + voice["id"]
        spec = descriptor(tool)
        installed = available and complete(destination(tool), spec)
        result.append({"id": voice["id"], "name": voice["display"], "language": lang, "locale": voice["locale"],
                       "engine": "piper", "quality": voice["quality"], "installed": installed, "tool": tool,
                       "requiresTool": RUNTIME, "datasetLicense": voice["datasetLicense"], "notice": spec["notice"],
                       "attribution": spec["attribution"], "modelSha256": voice["files"][0]["sha256"]})
    return result


def selected_voice(code, speaker="auto"):
    choices = voice_options(code)
    if speaker == "auto" and choices:
        return next((v for v in choices if v["installed"]), choices[0])
    for choice in choices:
        if speaker == choice["id"]:
            return choice
    raise film_error("Select a voice compatible with this film language.", "film_voice", 422)


def publish_cues(scratch, work, names):
    """Publish a complete set without replacing any concurrent take, including on exFAT."""
    created = []
    try:
        for name in names:
            src, out = scratch / name, work / name
            try:
                os.link(src, out)
                created.append((out, out.stat()))
            except OSError as exc:
                if exc.errno not in (errno.EPERM, errno.EACCES, errno.ENOTSUP, errno.ENOSYS, errno.EXDEV):
                    raise
                with out.open("xb") as file, src.open("rb") as original:
                    created.append((out, os.fstat(file.fileno())))
                    shutil.copyfileobj(original, file)
    except OSError:
        for out, stat in created:
            if out.exists() and os.path.samestat(out.stat(), stat):
                out.unlink()
        raise film_error("The film voice cue destination changed during rendering.", "film_voice", 409) from None


def render_lines(directory, lines, speaker, pace, language):
    """Render nonblank shot captions into line-N.wav; the stage runner owns shot timing and mix."""
    voice = selected_voice(language, speaker)
    if not voice["installed"]:
        raise film_error("Install the selected film voice and its local runtime before rendering.", "film_voice", 422)
    if type(pace) is not int or not 50 <= pace <= 200:
        raise film_error("Voice pace must be between 50 and 200 percent.", "film_voice", 422)
    if not isinstance(lines, (tuple, list)) or len(lines) > 1000 or any(
            not isinstance(line, str) or len(line) > 8000 for line in lines):
        raise film_error("Film dialogue exceeds the local voice input limits.", "film_voice", 422)
    clean = [unicodedata.normalize("NFC", " ".join(line.split())) for line in lines]
    if not any(clean):
        raise film_error("Add dialogue in a shot caption before synthesizing the voice.", "film_voice", 422)
    work = Path(directory).absolute()
    work.mkdir(parents=True, exist_ok=True)
    names = [f"line-{index}.wav" for index, entry in enumerate(clean) if entry]
    if any((work / name).exists() or (work / name).is_symlink() for name in names):
        raise film_error("The voice cue destination already contains a take.", "film_voice", 409)
    options = {"engine": voice["engine"], "pace": pace, "lines": clean, "language": voice["language"]}
    if voice["engine"] == "piper":
        options.update(runtime())
        if voice["language"] == "uk":
            model, _ = uk_model(voice["id"])
            options["actor"] = None if voice["id"] == "serhiy" else voice["id"]
        else:
            spec = VOICES[voice["id"]]
            model = destination(voice["tool"]) / spec["files"][0]["name"]
        options.update({"model": str(model), "config": str(model.with_suffix(".onnx.json"))})
    else:
        options.update(espeak_runtime(voice["language"]))
    # Wheel-internal paths can exceed Win32 MAX_PATH when unpacked below a scoped Film export.
    # The temporary files stay private on the host and only verified cues enter the project.
    with tempfile.TemporaryDirectory(prefix="sv-") as path:
        scratch = Path(path)
        options.update({"directory": path, "scratch": path})
        try:
            proc = subprocess.run([sys.executable, "-I", "-X", "utf8", str(Path(__file__).with_name("film_voice_worker.py"))],
                                  input=json.dumps(options).encode(), capture_output=True, cwd=scratch,
                                  timeout=min(3600, 120 + 30 * len(clean)), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if proc.returncode:
                try:
                    diagnostic = json.loads(proc.stderr.splitlines()[-1])
                except (IndexError, ValueError):
                    diagnostic = {}
                phase = diagnostic.get("phase")
                if phase not in ("unpack", "load", "synth", "startup"):
                    phase = "startup"
                kind = diagnostic.get("type")
                if not isinstance(kind, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,64}", kind):
                    kind = f"exit {proc.returncode}"
                errno = diagnostic.get("errno")
                code = f" {errno}" if type(errno) is int else ""
                raise film_error(f"Local {voice['engine']} failed during {phase} ({kind}{code}).", "film_voice", 422)
            result = json.loads(proc.stdout)
            rate = result["sampleRate"]
            if type(rate) is not int or not 8000 <= rate <= 96000:
                raise ValueError("invalid sample rate")
            for name in names:
                with wave.open(str(scratch / name), "rb") as wav:
                    if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getcomptype()) != (1, 2, rate, "NONE") or not wav.getnframes():
                        raise ValueError("invalid voice cue")
                    wav.setpos(wav.getnframes() - 1)
                    if len(wav.readframes(1)) != 2:
                        raise ValueError("incomplete voice cue")
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, wave.Error) as exc:
            raise film_error("The selected local voice could not synthesize the film dialogue.", "film_voice", 422) from exc
        publish_cues(scratch, work, names)
    return {**result, "engine": voice["engine"], "voice": voice["id"], "language": voice["language"],
            "locale": voice["locale"], "quality": voice["quality"], "modelSha256": voice.get("modelSha256"),
            "datasetLicense": voice["datasetLicense"], "notice": voice["notice"],
            "attribution": voice.get("attribution"), "fallback": voice["engine"] == "espeak-ng"}

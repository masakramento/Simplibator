"""Local, expressive multilingual speech with publisher-supplied Supertonic 3 voice styles."""
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_advisor_install import complete, manifest, multilingual_destination
from stage_onnx_runtime import find_cpu_runtime, speech_environment

TOOL = "supertonic-3"
LANGUAGES = ("ar", "bg", "cs", "da", "de", "el", "en", "es", "et", "fi", "fr", "hi", "hr", "hu",
             "id", "it", "ja", "ko", "lt", "lv", "nl", "pl", "pt", "ro", "ru", "sk", "sl", "sv",
             "tr", "uk", "vi")
SPEAKERS = tuple(f"{gender}{i}" for gender in ("F", "M") for i in range(1, 6))
EXPRESSIONS = ("natural", "laugh", "breath", "sigh")
RATE = 44100


def supported_languages():
    return LANGUAGES


def status():
    package = manifest(TOOL)
    files = complete(multilingual_destination(), package["files"])
    runtime = find_cpu_runtime((1, 20), "STUDIO_SUPERTONIC_RUNTIME")
    return {"engine": "Supertonic 3 ONNX CPU", "toolId": TOOL, "version": "3", "sampleRate": RATE,
            "installed": bool(files and runtime), "modelInstalled": files, "runtimeInstalled": runtime is not None,
            "languages": list(LANGUAGES), "speakers": list(SPEAKERS) if files and runtime else [],
            "expressions": list(EXPRESSIONS), "revision": package["revision"]}


def valid_settings(lines, speaker, pace, language, expression):
    if (language not in LANGUAGES or speaker not in SPEAKERS or expression not in EXPRESSIONS
            or type(pace) is not int or not 75 <= pace <= 130):
        raise ValueError("Choose a supported Supertonic language, preset, pace and expression.")
    if (not isinstance(lines, list) or not 1 <= len(lines) <= 144 or not any(s.strip() for s in lines if isinstance(s, str))
            or any(not isinstance(s, str) or len(s) > 420 or "\x00" in s for s in lines)):
        raise ValueError("Supply 1 to 144 short timed voice lines.")


def spoken_text(text, expression):
    # Captions remain unchanged. Only the publisher's three documented cue tags enter the speech frontend.
    text = re.sub(r"<[^<>\n]*>", lambda m: m[0] if m[0] in {"<laugh>", "<sigh>", "<breath>"} else " ", text).strip()
    if not re.search(r"[^\W_]", re.sub(r"<(?:laugh|sigh|breath)>", "", text), re.UNICODE):
        return ""
    return (f"<{expression}> " if expression != "natural" else "") + text


def load_inference(root, package):
    name = "runtime/supertonic_inference.py"
    expected = next(item for item in package["files"] if item["name"] == name)
    with (root / name).open("rb") as f:
        source = f.read(expected["bytes"] + 1)
    if len(source) != expected["bytes"] or hashlib.sha256(source).hexdigest() != expected["sha256"]:
        raise ValueError("The Supertonic inference helper failed its integrity check.")
    # Import the pinned source alone. Other files and cached Python bytecode alongside the weights
    # must never participate in resolving executable code.
    with tempfile.TemporaryDirectory(prefix="studio-supertonic-code-") as scratch:
        checked = Path(scratch) / "supertonic_inference.py"
        checked.write_bytes(source)
        spec = importlib.util.spec_from_file_location("studio_supertonic_inference", checked)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


def synthesize(directory, lines, speaker, pace, language, expression):
    valid_settings(lines, speaker, pace, language, expression)
    package, root = manifest(TOOL), multilingual_destination()
    library = find_cpu_runtime((1, 20), "STUDIO_SUPERTONIC_RUNTIME")
    if not library or not complete(root, package["files"]):
        raise ValueError("Install the reviewed Supertonic package and CPU runtime.")
    sys.path.insert(0, str(library))
    import numpy as np
    import onnxruntime as ort
    native = load_inference(root, package)

    onnx_dir = str(root / "onnx")
    options = ort.SessionOptions()
    options.intra_op_num_threads = min(4, os.cpu_count() or 1)
    options.inter_op_num_threads = 1
    sessions = native.load_onnx_all(onnx_dir, options, ["CPUExecutionProvider"])
    engine = native.TextToSpeech(native.load_cfgs(onnx_dir), native.load_text_processor(onnx_dir), *sessions)
    if engine.sample_rate != RATE:
        raise ValueError("The Supertonic model returned an unexpected output rate.")
    style = native.load_voice_style([str(root / "voice_styles" / f"{speaker}.json")])
    for i, text in enumerate(lines):
        if not text.strip():
            continue
        spoken = spoken_text(text, expression)
        if not spoken:
            raise ValueError("Add spoken text to this cue.")
        signature = json.dumps([package["revision"], spoken, language, speaker, pace], ensure_ascii=False).encode()
        np.random.seed(int.from_bytes(hashlib.sha256(signature).digest()[:4], "big"))
        waveforms, durations = engine(spoken, language, style, 8, speed=pace / 100.0)
        length = int(RATE * float(durations[0]))
        values = np.asarray(waveforms[0, :length], dtype=np.float32).reshape(-1)
        if (length != len(values) or not 0 < length <= RATE * 90 or not np.isfinite(values).all()
                or float(np.max(np.abs(values))) < .001):
            raise ValueError("Supertonic produced an empty, truncated or invalid voice cue.")
        with wave.open(str(directory / f"line-{i}.wav"), "wb") as output:
            output.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
            output.writeframes(np.rint(np.clip(values, -1, 1) * 32767).astype("<i2").tobytes())


def render_lines(directory, lines, speaker, pace, language, expression="natural"):
    valid_settings(lines, speaker, pace, language, expression)
    if not status()["installed"]:
        raise ValueError("Install Supertonic 3 through Templates before generating speech.")
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    message = json.dumps([lines, speaker, pace, language, expression], ensure_ascii=False).encode("utf-8")
    try:
        child = subprocess.run([sys.executable, "-I", "-X", "utf8", str(Path(__file__).resolve()), str(directory)],
                               env=speech_environment("STUDIO_SUPERTONIC_3", "STUDIO_SUPERTONIC_RUNTIME"),
                               cwd=directory, input=message, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=70+14*len(lines), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("The local Supertonic process failed to start or timed out.") from None
    if child.returncode:
        raise ValueError("Supertonic could not synthesize the dialogue. Check the voice, language and package.")
    bundle = manifest(TOOL)
    return {"engine": "Supertonic 3 ONNX CPU", "engineVersion": "3", "speaker": speaker, "language": language,
            "expression": expression, "pace": pace, "sampleRate": RATE, "modelRevision": bundle["revision"],
            "modelSha256": next(f["sha256"] for f in bundle["files"] if f["name"] == "onnx/vector_estimator.onnx")}


if __name__ == "__main__":
    synthesize(Path(sys.argv[1]), *json.loads(sys.stdin.buffer.read(384 * 1024)))

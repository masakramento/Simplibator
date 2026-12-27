"""Verified local HolosTTS INT8 with a separate CC0 speaker pack and Ukrainian frontend."""
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import platform
import sysconfig
import unicodedata
import wave
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_advisor_install import complete, holos_destination, manifest
from stage_onnx_runtime import find_cpu_runtime, speech_environment

TOOL = "holos-uk-int8"
SPEAKERS = ("female-mezzo-adult-bright", "male-baritone-mature-warm", "child-boy-mid-warm")
RATE = 24000
WORDS = re.compile("[А-ЩЬЮЯЄІЇҐа-щьюяєіїґ'’ʼ\u0301-]+")
VOWELS = "аеєиіїоуюяАЕЄИІЇОУЮЯ"
WHEELS = {"holos": "holos_tts_onnx-0.4-py3-none-any.whl",
          "stress": "ukrainian_word_stress-2.1.0-py3-none-any.whl",
          "trie": "marisa_trie-1.4.1-cp313-cp313-win_amd64.whl"}


def runtime_library():
    if (os.name != "nt" or sys.version_info[:2] != (3, 13) or struct.calcsize("P") != 8
            or platform.machine().lower() not in {"amd64", "x86_64"} or sysconfig.get_config_var("Py_GIL_DISABLED")):
        return None
    return find_cpu_runtime((1, 28), "STUDIO_HOLOS_RUNTIME")


def holos_status():
    package = manifest(TOOL)
    files = complete(holos_destination(), package["files"])
    runtime = runtime_library()
    return {"engine": "HolosTTS CPU INT8", "version": "0.4", "toolId": TOOL, "language": "uk-UA",
            "sampleRate": RATE, "modelInstalled": files, "runtimeInstalled": runtime is not None,
            "installed": bool(files and runtime), "speakers": list(SPEAKERS) if files and runtime else [],
            "revision": package["revision"]}


def dictionary_accent(match, dictionary):
    word = match.group()
    if "\u0301" in word or sum(c in VOWELS for c in word) < 2:
        return word
    entries = dictionary.get(word) or dictionary.get(word.lower()) or dictionary.get(word.title())
    if not entries or len(entries) != 1:
        return word
    # The lang-uk trie stores one-based character positions and optional tagged records.
    # Keep only unambiguous dictionary entries. A written acute always takes precedence.
    terms = {part.split(b"\xfe", 1)[0] for part in entries[0].split(b"\xff") if part}
    if len(terms) != 1:
        return word
    positions = next(iter(terms))
    if not positions or any(not 1 <= p <= len(word) or word[p-1] not in VOWELS for p in positions):
        return word
    for p in sorted(set(positions), reverse=True):
        word = word[:p] + "\u0301" + word[p:]
    return word


def frontend_parts(text, dictionary, ipa):
    phonetic = []
    # Keep normal phrasing and sentence punctuation. Bound long clauses by the model vocabulary limit.
    text = unicodedata.normalize("NFC", text).replace("ʼ", "'").replace("’", "'")
    for sentence in re.findall(r"[^.!?…]+[.!?…]*", text):
        stressed = WORDS.sub(lambda m: dictionary_accent(m, dictionary), sentence)
        phonemes = ipa(stressed.strip()).strip()
        if len(phonemes) <= 470:
            phonetic.append(phonemes)
            continue
        group, current = [], ""
        for word in stressed.split():
            next_group = [*group, word]
            sample = ipa(" ".join(next_group)).strip()
            if len(sample) <= 470:
                group, current = next_group, sample
                continue
            if not group:
                raise ValueError("A dialogue word exceeds the Holos phoneme limit.")
            phonetic.append(current)
            group, current = [word], ipa(word).strip()
            if len(current) > 470:
                raise ValueError("A dialogue word exceeds the Holos phoneme limit.")
        if current:
            phonetic.append(current)
    return [s for s in phonetic if s.strip()]


def expand_known_file(wheel, member, destination, limit):
    with zipfile.ZipFile(wheel) as archive:
        info = archive.getinfo(member)
        if info.is_dir() or not 0 < info.file_size <= limit:
            raise ValueError("The verified speech package contains an unexpected component.")
        with archive.open(info) as src, destination.open("xb") as dst:
            shutil.copyfileobj(src, dst, 1024 * 1024)


def synthesize_batch(directory, lines, speaker, pace):
    package = manifest(TOOL)
    root = holos_destination()
    if not complete(root, package["files"]):
        raise ValueError("Install the complete verified HolosTTS voice package before generating.")
    lib = runtime_library()
    if not lib:
        raise ValueError("Holos needs the installed Windows x64 Python 3.13 CPU ONNX Runtime (1.28+) and NumPy.")
    modules = root / "python"
    scratch = directory / "frontend"
    scratch.mkdir()
    trie_wheel = modules / WHEELS["trie"]
    with zipfile.ZipFile(trie_wheel) as z:
        extension = next(n for n in z.namelist() if re.fullmatch(r"marisa_trie\.[a-zA-Z0-9_-]+\.pyd", n))
    expand_known_file(trie_wheel, extension, scratch / extension, 8 * 1024**2)
    expand_known_file(modules / WHEELS["stress"], "ukrainian_word_stress/data/stress.trie", scratch / "stress.trie",
                      32 * 1024**2)
    sys.path[:0] = [str(scratch), str(modules), str(modules / WHEELS["holos"]), str(lib)]
    os.environ["HF_HUB_OFFLINE"] = "1"
    import marisa_trie
    import numpy as np
    import onnxruntime as ort
    from holos_onnx import HolosTTS
    from ipa_uk import ipa

    dictionary = marisa_trie.BytesTrie()
    dictionary.load(str(scratch / "stress.trie"))
    config = ort.SessionOptions()
    config.intra_op_num_threads = min(4, os.cpu_count() or 1)
    config.inter_op_num_threads = 1
    engine = HolosTTS(model=root / "model", streaming=False, providers=["CPUExecutionProvider"], session_options=config)
    if engine.sample_rate != RATE:
        raise ValueError("The model sample rate differs from the reviewed 24 kHz bundle.")
    names = json.loads((root / "names.json").read_text(encoding="utf-8"))["voices"]
    entry = next(record for record in names if record["id"] == speaker)
    candidates = (entry["id"], entry["name"], entry["legacy_id"])
    choice = next((name for name in candidates if name in engine.list_voices()), None)
    if choice is None:
        raise ValueError("The selected speaker is missing from the checked CC0 pack.")
    for index, text in enumerate(lines):
        if not text.strip():
            continue
        if not re.search("[а-яА-ЯіїєґІЇЄҐ]", text):
            raise ValueError("This Holos package expects Ukrainian dialogue.")
        sections = frontend_parts(text, dictionary, ipa)
        if not sections:
            raise ValueError("The Ukrainian frontend produced no phonemes for this caption.")
        with wave.open(str(directory / f"line-{index}.wav"), "wb") as output:
            output.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
            for i, part in enumerate(sections):
                values = np.asarray(engine.generate(part, voice=choice, speed=pace/100), dtype=np.float32).reshape(-1)
                if (not 0 < len(values) <= 60 * RATE or not np.isfinite(values).all()
                        or np.max(np.abs(values)) < .001):
                    raise ValueError("Holos produced an unusable voice cue.")
                if i:
                    output.writeframesraw(bytes((RATE//12) * 2))
                output.writeframesraw(np.rint(np.clip(values, -1, 1)*32767).astype("<i2").tobytes())


def render_lines(directory, lines, speaker, pace):
    if (speaker not in SPEAKERS or type(pace) is not int or not 75 <= pace <= 130
            or not isinstance(lines, list) or not 1 <= len(lines) <= 144
            or any(not isinstance(s, str) or len(s) > 280 or "\x00" in s for s in lines)):
        raise ValueError("Select a supported Holos speaker, pace and timed dialogue.")
    status = holos_status()
    if not status["installed"]:
        raise ValueError("Install the Holos CPU model and its local runtime before generating.")
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    # Dialogue is stdin data. No text enters the executable name, arguments or environment.
    try:
        child = subprocess.run([sys.executable, "-I", "-X", "utf8", str(Path(__file__).resolve()), str(directory)],
                               env=speech_environment("STUDIO_HOLOS_UK", "STUDIO_HOLOS_RUNTIME"),
                               cwd=directory, input=json.dumps([lines, speaker, pace], ensure_ascii=False).encode("utf-8"),
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90 + 12 * len(lines),
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("The local Holos process failed to start or timed out.") from None
    if child.returncode:
        raise ValueError("Holos failed. Check the verified CPU runtime, speaker and Ukrainian dialogue.")
    return {"engine": "HolosTTS ONNX CPU INT8", "engineVersion": "0.4", "speaker": speaker,
            "language": "uk-UA", "pace": pace, "sampleRate": RATE, "revision": status["revision"],
            "modelSha256": next(f["sha256"] for f in manifest(TOOL)["files"] if f["name"] == "model/encoder.onnx"),
            "voicePack": "Morkon/holos-voices-uk-cc0@0cb7c4ede75a251b2983d5848ed6b51f128c78a1"}


if __name__ == "__main__":
    synthesize_batch(Path(sys.argv[1]), *json.loads(sys.stdin.buffer.read(256 * 1024)))

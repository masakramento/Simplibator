"""Offline audio stems for the Director. The optional Piper runtime runs in a child process."""
from array import array
from functools import lru_cache
from importlib import metadata
from pathlib import Path
import hashlib
import json
import math
import os
import random
import re
import subprocess
import sys
import unicodedata
import wave


RATE = 24000
PIPER_VERSION = "1.8.0"
VOICES = {
    "uk_UA-ukrainian_tts-medium": (
        "7920419ac5f6fd8b6450520f24b52ed5a319cb53dd018fbcd71c9e079cbac84f",
        "4e96e72917ca9b94edc77d6ccfee03a73f450ba2fc1ca93c2e562bc014e5aa55",
    ),
    "serhiy": (
        "48e992d9870b7413b90cebaff4c4aac552141ea703a13313d3a9285b60d5a77e",
        "aa1f836148a38ca48585d171706af74e019ac966e1f9230ef1add4f945209557",
    ),
}
SPEAKERS = ("tetiana", "lada", "mykyta", "serhiy")
MOODS = ("upbeat", "gentle", "curious")
EFFECTS = {
    "splash": ("splash", "плюск", "хлюп"),
    "steps": ("footstep", "steps", "tiptoe", "march", "крок", "навшпинь", "марш"),
    "water": ("brook", "creek", "stream", "water", "струм", "вод"),
    "chime": ("chime", "ding", "bell", "дзвін", "дзвен"),
    "knock": ("knock", "tap ", "thump", "тук", "стук"),
    "wind": ("wind", "breeze", "gust", "вітер", "вітр"),
}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def piper_paths(speaker):
    studio = Path("C:/AI-Studio/engines")
    explicit = os.environ.get("STUDIO_PIPER_DEPS")
    candidates = [Path(explicit)] if explicit else [
        studio / "piper-uk",
    ]
    root = next((entry for entry in candidates if (entry / "python/piper").is_dir()), candidates[0])
    name = "serhiy" if speaker == "serhiy" else "uk_UA-ukrainian_tts-medium"
    directory = (Path(os.environ.get("STUDIO_PIPER_SERHIY", studio / "piper-serhiy"))
                 if speaker == "serhiy" else root / "models")
    return root / "python", directory / (name + ".onnx")


def piper_status():
    library, _ = piper_paths(SPEAKERS[0])
    ready = (library / f"piper_tts-{PIPER_VERSION}.dist-info/METADATA").is_file()
    available = []
    for speaker in SPEAKERS:
        _, model = piper_paths(speaker)
        if ready and model.is_file() and model.with_suffix(".onnx.json").is_file():
            available.append(speaker)
    return {"engine": "Piper", "version": PIPER_VERSION, "language": "uk-UA",
            "installed": ready, "speakers": available}


def holos_status():
    from stage_holos import holos_status as inventory
    return inventory()


def holos_render_lines(directory, lines, speaker, pace):
    from stage_holos import render_lines as render
    return render(directory, lines, speaker, pace)


def packed_voice(language, speaker):
    from film_voice_packs import selected_voice
    return selected_voice(language, speaker)


def supertonic_status():
    from stage_multilingual_voice import status
    return status()


def language_info(code):
    if code == "uk":
        return {"id":"uk", "bcp47":"uk-UA", "iso639_2":"ukr"}
    from film_languages import language
    return language(code)


def write_pcm(stream, pcm):
    if sys.byteorder == "big":
        pcm = pcm[:]
        pcm.byteswap()
    stream.writeframesraw(pcm.tobytes())


def wav(path, rate=RATE):
    stream = wave.open(str(path), "wb")
    stream.setparams((1, 2, rate, 0, "NONE", "not compressed"))
    return stream


@lru_cache(maxsize=128)
def note(tone, span, timbre):
    hz = 440 * 2 ** ((tone - 69) / 12)
    n = round(span * RATE)
    step = math.tau * hz / RATE
    return array("h", (round((math.sin(i * step) + .20 * math.sin(i * step * timbre) * math.exp(-i / (.13 * RATE)))
                             * math.exp(-4.2 * i / n) * min(1, i / 120, (n - i) / 400) * 10000)
                       for i in range(n)))


def play(bar, tone, at, span, level, timbre=2.01):
    sound = note(tone, span, timbre)
    for i, value in enumerate(sound[:max(0, len(bar) - at)]):
        bar[at + i] += round(value * level)


def score(path, seconds, tempo, mood):
    # Synthesize one original four-bar pattern a bar at a time. Working memory is
    # bounded for long films, and the last bar resolves rather than looping mid-note.
    roots, phrase, timbre = {
        "upbeat": ((60, 65, 57, 67), ((0, 4), (.75, 7), (1.5, 12), (2.5, 9), (3.25, 7)), 3.92),
        "gentle": ((62, 67, 59, 64), ((0, 3), (1.5, 7), (3, 10)), 2.00),
        "curious": ((57, 62, 60, 64), ((0, 3), (1.25, 7), (2, 10), (3.5, 7)), 2.98),
    }[mood]
    beat = 60 * RATE / tempo
    total, cursor, index = seconds * RATE, 0, 0
    with wav(path) as stream:
        while cursor < total:
            stop = min(total, round(4 * (index + 1) * beat))
            bar = array("i", [0]) * (stop - cursor)
            root = roots[index % 4] if stop < total else roots[0]
            play(bar, root - 12, 0, .53, .27)
            if len(bar) > 2 * beat:
                play(bar, root - 5, round(2 * beat), .34, .22)
            events = phrase if stop < total else ((0, 7), (1, 4 if mood == "upbeat" else 3), (2, 0))
            for at, tone in events:
                play(bar, root + tone, round(at * beat), .46 if mood != "gentle" else .65, .31, timbre)
            out = array("h", bar)
            if stop == total:
                fade = min(len(out), RATE // 12)
                for i in range(fade):
                    out[-1 - i] = round(out[-1 - i] * i / fade)
            write_pcm(stream, out)
            index, cursor = index + 1, stop
    return {"mood": mood, "tempo": tempo, "bars": index}


def effect_wave(kind, seed):
    rng = random.Random(seed)
    length = {"steps": .65, "wind": 1.35, "water": 1.20, "chime": .88, "knock": .33, "splash": .62}[kind]
    count = round(length * RATE)
    output, slow = array("h"), 0.
    for i in range(count):
        t = i / RATE
        noise = rng.uniform(-1, 1)
        slow += .09 * (noise - slow)
        if kind in ("steps", "knock"):
            offsets = (0, .25, .48) if kind == "steps" else (0, .14)
            value = sum(math.exp(-28 * (t - offset)) *
                        (.68 * math.sin(math.tau * (135 if kind == "steps" else 340) * (t - offset)) + .32 * noise)
                        for offset in offsets if 0 <= t - offset < .14)
        elif kind == "chime":
            value = (math.sin(t * math.tau * 990) + .35 * math.sin(t * math.tau * 1487)) * math.exp(-6 * t)
        elif kind == "wind":
            value = 3 * slow * math.sin(math.pi * t / length) ** 2
        elif kind == "water":
            value = slow * (1.6 + .7 * math.sin(t * math.tau * 6)) + .1 * math.sin(math.tau * (311 * t + 110 * t*t))
        else:
            value = (noise * .6 + slow * 1.4) * math.exp(-6 * t)
        edge = min(1, i / 160, (count - 1 - i) / 420)
        output.append(round(6600 * max(-1, min(1, value)) * edge))
    return output


def foley(path, shots, cue):
    events, cursor = [], 0
    with wav(path) as stream:
        for index, shot in enumerate(shots):
            prompt = " " + shot.prompt.casefold() + " "
            kind = next((key for key, words in EFFECTS.items() if any(token in prompt for token in words)), None)
            kind = kind if cue == "auto" else cue
            block = array("h", [0]) * (shot.seconds * RATE)
            if kind:
                at = RATE // 5
                seed = int.from_bytes(hashlib.sha256(f"{shot.id}:{kind}".encode()).digest()[:8], "big")
                wavelet = effect_wave(kind, seed)
                n = min(len(wavelet), len(block) - at)
                block[at:at + n] = wavelet[:n]
                events.append({"shot": index + 1, "seconds": cursor + at / RATE, "cue": kind})
            write_pcm(stream, block)
            cursor += shot.seconds
    return {"events": events}


def render_lines(directory, speaker, pace):
    # Child process. Library/model locations come from host configuration; only
    # the caption array crosses from the user's plan. Model files are data-only.
    library, model = piper_paths(speaker)
    config = model.with_suffix(".onnx.json")
    if (digest(model), digest(config)) != VOICES[model.stem]:
        raise ValueError("The Ukrainian Piper model failed its integrity check.")
    sys.path.insert(0, str(library))
    if metadata.version("piper-tts") != PIPER_VERSION:
        raise ValueError("The local Piper version does not match the approved runtime.")
    from piper import PiperVoice, SynthesisConfig
    voice = PiperVoice.load(model, config_path=config, use_cuda=False)
    options = SynthesisConfig(speaker_id=(voice.config.speaker_id_map[speaker] if speaker != "serhiy" else None),
                              length_scale=100 / pace, volume=.82)
    lines = json.loads((directory / "lines.json").read_text(encoding="utf-8"))
    for index, line in enumerate(lines):
        if line:
            line = unicodedata.normalize("NFC", " ".join(line.split()))
            with wave.open(str(directory / f"line-{index}.wav"), "wb") as stream:
                voice.synthesize_wav(line, stream, syn_config=options)


def fit_dialogue(path, shots, scratch, sample_rate, encoder, run):
    silence = bytes(2 * sample_rate)
    cues = []
    with wav(path, sample_rate) as stem:
        for index, shot in enumerate(shots):
            count = sample_rate * shot.seconds
            if not shot.caption:
                for _ in range(shot.seconds):
                    stem.writeframesraw(silence)
                continue
            cue = scratch / f"line-{index}.wav"
            with wave.open(str(cue), "rb") as stream:
                if (stream.getframerate(), stream.getnchannels(), stream.getsampwidth()) != (sample_rate, 1, 2):
                    raise ValueError("The voice engine returned an unexpected audio format.")
                duration = stream.getnframes() / sample_rate
            if duration <= 0:
                raise ValueError("The voice engine returned an empty dialogue cue.")
            # Allow a short breathing space at the edge. Flag dialogue that
            # cannot fit intelligibly, instead of silently cutting off words.
            slot = shot.seconds - .12
            tempo = max(1., duration / slot)
            if tempo > 1.65:
                raise ValueError(f"Shorten the caption in shot {index + 1} or extend that shot for natural speech.")
            pcm = run([encoder, "-v", "error", "-nostdin", "-protocol_whitelist", "file", "-f", "wav", "-i", cue,
                       "-map", "0:a:0", "-af", f"atempo={tempo:.8f},apad,atrim=end_sample={count}",
                       "-ac", "1", "-ar", str(sample_rate), "-f", "s16le", "-"], scratch, 20,
                      "Could not fit a voice cue to its assigned shot.")
            if len(pcm) != count * 2:
                raise ValueError("The fitted dialogue does not match its assigned shot.")
            stem.writeframesraw(pcm)
            cues.append({"shot": index + 1, "spokenSeconds": round(duration, 3), "fitTempo": round(tempo, 4)})
    return cues


def synthesize_dialogue(scratch, lines, speaker, pace, *, template, language, expression):
    if not any(lines):
        raise ValueError("Add dialogue in the shot captions before synthesizing voices.")
    if template == "holos" and language != "uk":
        raise ValueError("Holos supports Ukrainian dialogue.")
    if language == "uk" and template != "supertonic" and any(
            line and not re.search(r"[а-яА-ЯЇїІіЄєҐґ]", line) for line in lines):
        raise ValueError("The selected voice needs Ukrainian dialogue.")
    scratch.mkdir()
    if template == "supertonic":
        from stage_multilingual_voice import render_lines as synthesize
        details = synthesize(scratch, lines, speaker, pace, language, expression)
        rate = details["sampleRate"]
    elif template == "piper" and language != "uk":
        from film_voice_packs import render_lines as synthesize
        details = synthesize(scratch, lines, speaker, pace, language)
        rate = details["sampleRate"]
    elif template == "holos":
        status = holos_status()
        if not status["installed"] or speaker not in status["speakers"]:
            raise ValueError("Install the selected Holos voice through Templates first.")
        details = holos_render_lines(scratch, lines, speaker, pace)
        rate = 24000
    elif template == "piper":
        if speaker not in piper_status()["speakers"]:
            raise ValueError("The selected Ukrainian voice is unavailable. Install its model in Templates.")
        render_piper_batch(scratch, lines, speaker, pace)
        rate = 22050
        details = {"engineVersion": PIPER_VERSION, "modelSha256": VOICES[piper_paths(speaker)[1].stem][0]}
    else:
        raise ValueError("Choose a supported local speech engine.")
    return rate, details or {}


def voice_stem(path, shots, speaker, pace, encoder, run, *, template="piper", language="uk", expression="natural"):
    lines = [shot.caption for shot in shots]
    scratch = path.parent / template
    rate, details = synthesize_dialogue(scratch, lines, speaker, pace, template=template, language=language,
                                        expression=expression)
    cues = fit_dialogue(path, shots, scratch, rate, encoder, run)
    return {**(details or {}), "speaker": speaker, "pace": pace, "language": language_info(language)["bcp47"],
            "sampleRate": rate, "cues": cues}


def render_piper_batch(scratch, lines, speaker, pace):
    (scratch / "lines.json").write_text(json.dumps(lines, ensure_ascii=False), encoding="utf-8")
    try:
        result = subprocess.run([sys.executable, "-I", "-X", "utf8", str(Path(__file__).resolve()),
                                 str(scratch), speaker, str(pace)],
                                cwd=scratch, stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=60 + 12 * len(lines), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("The local Piper process could not finish the voice track.") from exc
    if result.returncode:
        raise ValueError("The local Piper process failed. Check the pinned model and runtime installation.")


if __name__ == "__main__":
    directory, speaker, pace = sys.argv[1:]
    render_lines(Path(directory), speaker, int(pace))

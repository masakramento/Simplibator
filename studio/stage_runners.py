"""Project-scoped audio, caption, QC and delivery adapters for the Film Director."""
from dataclasses import replace
from fractions import Fraction
import json
import math
import re
import shutil
import wave

from director_core import MediaRef
from film_core import film_error, integer
from film_ffmpeg import duration, run, sample, subtitles
from stage_runners_audio import (EFFECTS, MOODS, digest, foley, holos_status, language_info, packed_voice,
                                 piper_status, score, supertonic_status, voice_stem)


LOCAL = {
    "voice": ("piper", "holos", "supertonic", "import-voice"), "music": ("original-score", "ace-step", "import-music"),
    "effects": ("synth-foley", "import-effects"), "mix": ("source-audio", "mix-stems"),
    "captions": ("timed-srt", "embedded-srt"), "qc": ("ffprobe", "full-decode"),
    "export": ("mp4", "mp4-hq"),
}
OPTIONAL = {"voice", "music", "effects"}
IMPORTED = {"import-voice", "import-music", "import-effects"}
AUDIO_TYPES = ("audio/wav", "audio/mpeg")
GAIN = {"source": 100, "voice": 100, "music": 45, "effects": 65}
TIMESPAN = re.compile(r"^(\d{2}):([0-5]\d):([0-5]\d),(\d{3}) --> (\d{2}):([0-5]\d):([0-5]\d),(\d{3})$")


def choice(value, choices, label):
    if not isinstance(value, str) or value not in choices:
        raise film_error(f"Choose a supported {label}.", "stage_option")
    return value


def settings(selected):
    stages = {}
    for stage, templates in LOCAL.items():
        item = selected.get(stage)
        if isinstance(item, str):
            item = {"template": item}
        if item is None:
            item = {"template": templates[0], "enabled": stage not in OPTIONAL}
        if not isinstance(item, dict):
            raise film_error("Invalid stage selection.", "stage_option")
        template, enabled, options = item.get("template"), item.get("enabled", True), item.get("options", {})
        if (not isinstance(template, str) or (template not in templates and not template.endswith("-api"))
                or type(enabled) is not bool or not isinstance(options, dict)):
            raise film_error("Invalid stage template or options.", "stage_option")
        if stage in {"qc", "mix", "export"} and not enabled:
            raise film_error("Mix, verification and delivery are required to assemble a movie.", "stage_option")
        stages[stage] = (template, enabled, options)
    return stages


def pinned_audio(repo, options):
    ref = MediaRef.parse(options.get("asset"))
    if ref is None:
        raise film_error("Choose the WAV or MP3 revision in this Film project.", "stage_asset")
    frame, _ = repo.pin(ref, AUDIO_TYPES, 128 * 1024 * 1024, True)
    return frame, ref


def local_speaker(template, options):
    language = language_info(options.get("filmLanguage", "uk"))["id"]
    if template == "piper" and language != "uk":
        row = packed_voice(language, options.get("speaker", "auto"))
        if not row or not row.get("installed"):
            raise film_error("Install the selected voice for this film language in Templates first.", "stage_voice_missing", 409)
        return row["id"]
    if template == "supertonic":
        status = supertonic_status()
        if language not in status["languages"]:
            raise film_error("Choose a film language supported by Supertonic.", "stage_voice_text")
        choice(options.get("expression", "natural"), ("natural","laugh","breath","sigh"), "voice expression")
    else:
        if language != "uk":
            raise film_error("Holos supports Ukrainian dialogue.", "stage_voice_text")
        status = holos_status() if template == "holos" else piper_status()
    if not status["installed"] or not status["speakers"]:
        raise film_error("Install the selected voice engine from Templates first.", "stage_voice_missing", 409)
    speaker = options.get("speaker", "auto")
    if speaker == "auto":
        speaker = status["speakers"][0]
    if speaker not in status["speakers"]:
        raise film_error("Install the selected voice from Templates first.", "stage_voice_missing", 409)
    return speaker


def check_stage_inputs(plan, selected, repo=None):
    """Fail before generating shots for missing optional inputs and incompatible mixes."""
    stages = settings(selected)
    if any(stages[s][1] for s in OPTIONAL) and stages["mix"][0] == "source-audio":
        raise film_error("Choose stem mixing to include voice, music or effects.", "stage_mix")
    for stage in ("voice", "music", "effects", "mix"):
        template, enabled, options = stages[stage]
        if stage=="voice" and enabled and options.get("$cast",{}).get("enabled"):
            from film_cast_audio import preflight
            preflight(plan,template,options,repo)
            continue
        if not enabled or template.endswith("-api"):
            continue
        if template in IMPORTED:
            if repo is not None:
                pinned_audio(repo, options)
            elif MediaRef.parse(options.get("asset")) is None:
                raise film_error("Choose a project audio revision.", "stage_asset")
        elif template in {"piper", "holos", "supertonic"}:
            local_speaker(template, options)
            lower, upper = (80, 135) if template == "piper" else (75, 130)
            integer(options.get("pace", 100), lower, upper, f"Set speech pace from {lower} to {upper} percent.")
            if not any(shot.caption for shot in plan.shots):
                raise film_error("Add spoken dialogue to the shot captions before synthesizing voices.", "stage_voice_text")
            if template != "supertonic" and options.get("filmLanguage","uk") == "uk" and any(
                    shot.caption and not re.search(r"[а-яА-ЯЇїІіЄєҐґ]", shot.caption) for shot in plan.shots):
                raise film_error("Use Ukrainian dialogue with the selected local voice.", "stage_voice_text")
        elif template == "ace-step":
            from stage_music_ace import check_inputs
            check_inputs(options)
        elif template == "original-score":
            integer(options.get("tempo", 120), 80, 168, "Choose a score tempo from 80 to 168 BPM.")
            choice(options.get("mood", "upbeat"), MOODS, "score mood")
        elif template == "synth-foley":
            choice(options.get("cue", "auto"), ("auto", *EFFECTS), "sound effect")
    mix, _, options = stages["mix"]
    if "audioFormat" in options or mix != "source-audio":
        choice(options.get("audioFormat", "both"), ("mp3", "wav", "both"), "audio download format")
    if type(options.get("duckMusic", True)) is not bool:
        raise film_error("Choose whether to lower music during speech.", "stage_option")
    for role, default in GAIN.items():
        integer(options.get(role + "Gain", default), 0, 100, "Set stem volume from 0 to 100 percent.")


def api_result(callback, stage, data, files):
    if callback is None:
        raise film_error("Configure and approve the selected API before running this stage.", "stage_api", 409)
    result = callback(stage, {"data": data, "files": files})
    if not isinstance(result, dict) or not isinstance(result.get("files", {}), dict):
        raise film_error("The stage API returned an invalid result.", "stage_response", 422)
    return result


def response_file(result, kind, bound):
    value = result.get("files", {}).get(kind)
    if not isinstance(value, bytes) or len(value) > bound or (not value and kind != "captions"):
        raise film_error("The stage API returned missing or oversized media.", "stage_response", 422)
    return value


def story_data(plan, stage, options):
    shots = []
    for shot in plan.shots:
        row = {"seconds": shot.seconds}
        if stage in ("voice", "captions"):
            row["caption"] = shot.caption
        else:
            row["prompt"] = shot.prompt
        shots.append(row)
    data = {"seconds": sum(s.seconds for s in plan.shots), "fps": 24, "frames": plan.frames,
            "shots": shots, "options": {k:v for k,v in options.items() if k != "filmLanguage" and not k.startswith("$")}}
    if "filmLanguage" in options and stage in ("voice", "captions"):
        data["language"] = language_info(options["filmLanguage"])["id"]
    if stage in ("music", "effects") and plan.style:
        data["style"] = plan.style
    return data


def verify_wav(path, seconds):
    try:
        with wave.open(str(path), "rb") as stream:
            rate, channels, width, frames = (stream.getframerate(), stream.getnchannels(),
                                            stream.getsampwidth(), stream.getnframes())
            if (not 8000 <= rate <= 96000 or channels not in (1, 2) or width not in (1, 2, 3, 4)
                    or not frames or abs(frames - rate * seconds) > rate / 24):
                raise ValueError()
            stream.setpos(frames - 1)
            if len(stream.readframes(1)) != width * channels:
                raise ValueError()
    except (ValueError, EOFError, OSError, wave.Error) as exc:
        raise film_error("The returned audio must be a complete PCM WAV aligned to this timeline.",
                         "stage_audio_format", 422) from exc


def generate_stem(stage, template, options, output, film, plan):
    if stage == "voice":
        speaker = local_speaker(template, options)
        return voice_stem(output, plan.shots, speaker, options.get("pace", 100), film.encoder, run,
                          template=template, language=options.get("filmLanguage", "uk"),
                          expression=options.get("expression", "natural"))
    if template == "ace-step":
        from stage_music_ace import render_score
        return render_score(output, plan, options, film)
    if stage == "music":
        return score(output, sum(s.seconds for s in plan.shots), options.get("tempo", 120),
                     options.get("mood", "upbeat"))
    return foley(output, plan.shots, options.get("cue", "auto"))


def make_stems(film, repo, plan, stages, work, callback, receipts, stem_cache=None):
    stems = {}
    for stage in ("voice", "music", "effects"):
        template, enabled, options = stages[stage]
        if not enabled:
            continue
        output = work / (stage + ".wav")
        if stage=="voice" and options.get("$cast",{}).get("enabled"):
            from film_cast_audio import render as render_cast
            def generate_cast():
                return render_cast(output,film,repo,plan,template,options,callback)
            details=stem_cache(stage,template,options,output,generate_cast) if stem_cache else generate_cast()
            verify_wav(output,sum(shot.seconds for shot in plan.shots))
        elif template.endswith("-api"):
            data = story_data(plan, stage, options)
            result = api_result(callback, stage, data, {})
            output.write_bytes(response_file(result, "audio", 128 * 1024 * 1024))
            verify_wav(output, data["seconds"])
            details = {}
        elif template in IMPORTED:
            media, ref = pinned_audio(repo, options)
            film.source_info({stage: (media.path, "audio")}, work)
            output = media.path
            details = {"asset": ref.dto(), "sha256": media.sha256}
        else:
            def generate():
                return generate_stem(stage, template, options, output, film, plan)
            details = stem_cache(stage, template, options, output, generate) if stem_cache else generate()
            verify_wav(output, sum(shot.seconds for shot in plan.shots))
        stems[stage] = output
        receipts[stage].update(details, sha256=digest(output))
    return stems


def normalized_source(film, video, output, count, work, rate=48000):
    run([film.encoder, "-nostdin", "-v", "error", "-xerror", *film.input_options(video), "-i", video,
         "-map", "0:a:0", "-map_metadata", "-1", "-map_chapters", "-1",
         "-af", f"aresample={rate},apad,atrim=end_sample={count},asetpts=N/SR/TB",
         "-ac", "2", "-ar", str(rate), "-c:a", "pcm_s16le", output], work, 180,
        "Could not extract the source audio for this timeline.")


def mix_stems(film, files, options, output, count, work):
    args, filters, labels = [], [], []
    for index, (role, path) in enumerate(files.items()):
        gain = options.get(role + "Gain", GAIN[role]) / 100
        args += [*film.input_options(path), "-i", path]
        filters.append(f"[{index}:a:0]aresample=48000,aformat=channel_layouts=stereo,volume={gain:.2f},"
                       f"apad,atrim=end_sample={count},asetpts=N/SR/TB[{role}]")
        labels.append(f"[{role}]")
    if "voice" in files and "music" in files and options.get("duckMusic", True):
        filters.extend(["[voice]asplit=2[narration][key]", "[music][key]sidechaincompress="
                        "threshold=0.035:ratio=5:attack=12:release=240[ducked]"])
        labels = [{"[voice]":"[narration]", "[music]":"[ducked]"}.get(label, label) for label in labels]
    filters.append("".join(labels) + f"amix=inputs={len(labels)}:normalize=0:duration=first,"
                   f"alimiter=limit=0.95:level=0:latency=1,atrim=end_sample={count},asetpts=N/SR/TB[out]")
    run([film.encoder, "-nostdin", "-v", "error", "-xerror", *args, "-filter_complex", ";".join(filters),
         "-map", "[out]", "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", output], work, 240,
        "Could not combine the selected film stems.")


def normalized_api_mix(film, payload, path, count, work):
    raw = work / "api-mix.wav"
    raw.write_bytes(response_file(payload, "audio", 128 * 1024 * 1024))
    verify_wav(raw, count / 48000)
    normalized_source(film, raw, path, count, work)


def mix_audio(film, plan, stages, receipts, files, target, output, work, callback):
    template, _, options = stages["mix"]
    if template == "source-audio" and "audioFormat" not in options:
        return None, []
    count = sample(plan.frames, Fraction(24))
    source = work / "source.wav"
    normalized_source(film, target, source, count, work)
    stems = {"source": source, **files}
    audio = work / "mixed.wav"
    if template.endswith("-api"):
        # Send rendered program intervals only. Uploaded originals can contain
        # extra takes after the cut, private tags, MP3 metadata or a cover image.
        seconds = plan.frames // 24
        byte_limit = 256 * 1024 * 1024
        rate = next(hz for hz in (48000, 44100, 32000, 24000)
                    if len(stems) * (seconds * hz * 4 + 4096) <= byte_limit)
        transfer = {}
        for role, path in stems.items():
            if role == "source" and rate == 48000:
                transfer[role] = source
            else:
                packet = work / f"send-{role}.wav"
                normalized_source(film, path, packet, seconds * rate, work, rate)
                transfer[role] = packet
        data = {"frames": plan.frames, "seconds": seconds, "fps": 24,
                "options": {k:v for k,v in options.items() if k != "filmLanguage"}}
        if "filmLanguage" in options:
            data["language"] = language_info(options["filmLanguage"])["id"]
        result = api_result(callback, "mix", data, transfer)
        receipts["mix"].update(transferSampleRate=rate,
                               inputs={role: {"sha256": digest(p), "bytes": p.stat().st_size}
                                       for role, p in transfer.items()})
        normalized_api_mix(film, result, audio, count, work)
    elif template == "mix-stems":
        mix_stems(film, stems, options, audio, count, work)
    else:
        audio = source
    verify_wav(audio, plan.frames // 24)
    receipts["mix"].update(sources=list(stems), samples=count, sampleRate=48000,
                           duckMusic=(template == "mix-stems" and "voice" in stems and "music" in stems
                                      and options.get("duckMusic", True)),
                           sha256=digest(audio), gains={role: options.get(role + "Gain", GAIN[role])
                                                       for role in stems} if template == "mix-stems" else {})
    fmt = options.get("audioFormat", "both")
    extras = []
    if fmt in ("wav", "both"):
        from shutil import copyfile
        wav = output / "soundtrack.wav"
        copyfile(audio, wav)
        extras.append({"file": wav.name, "mime": "audio/wav", "sha256": digest(wav), "bytes": wav.stat().st_size})
    if fmt in ("mp3", "both"):
        mp3 = output / "soundtrack.mp3"
        run([film.encoder, "-v", "error", "-nostdin", *film.input_options(audio), "-i", audio, "-map", "0:a:0",
             "-map_metadata", "-1", "-c:a", "libmp3lame", "-q:a", "2", mp3], work, 120,
            "The local MP3 encoder could not create the soundtrack file.")
        extras.append({"file": mp3.name, "mime": "audio/mpeg", "sha256": digest(mp3), "bytes": mp3.stat().st_size})
    return (audio if template != "source-audio" else None), extras


def parse_srt(raw, seconds):
    try:
        value = raw.decode("utf-8-sig", errors="strict").replace("\r\n", "\n").strip()
        if not value:
            return ""
        if any(ord(c) < 32 and c not in "\n\t" for c in value):
            raise ValueError()
        blocks, last = [], -1
        for index, entry in enumerate(re.split(r"\n[ \t]*\n", value), 1):
            lines = entry.splitlines()
            if (index > 1500 or len(lines) < 3 or not re.fullmatch(r"\d{1,5}", lines[0])
                    or not (match := TIMESPAN.fullmatch(lines[1]))):
                raise ValueError()
            parts = [int(item) for item in match.groups()]
            times = [((h*60+m)*60+s)*1000+ms for h, m, s, ms in (parts[:4], parts[4:])]
            if not last <= times[0] < times[1] <= seconds * 1000:
                raise ValueError()
            last = times[0]
            blocks.append("\n".join([str(index), *lines[1:]]))
        return "\n\n".join(blocks) + "\n"
    except (ValueError, UnicodeError) as exc:
        raise film_error("The caption API returned invalid SubRip text or timecodes outside the film.",
                         "stage_caption_format", 422) from exc


def remux(film, video, replacement_audio, captions, target, seconds, work, caption_language=None):
    args = [*film.input_options(video), "-i", video]
    maps = ["-map", "0:v:0"]
    if replacement_audio:
        args.extend([*film.input_options(replacement_audio), "-i", replacement_audio])
        maps.extend(["-map", "1:a:0", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"])
    else:
        maps.extend(["-map", "0:a:0", "-c:a", "copy"])
    if captions:
        args.extend(["-protocol_whitelist", "file", "-f", "srt", "-i", captions])
        maps.extend(["-map", f"{2 if replacement_audio else 1}:s:0", "-c:s", "mov_text",
                     "-metadata:s:s:0", "title=Studio captions", "-disposition:s:0", "0"])
        if caption_language:
            maps.extend(["-metadata:s:s:0","language=" + caption_language])
    run([film.encoder, "-nostdin", "-v", "error", "-xerror", *args, *maps, "-map_chapters", "-1",
         "-map_metadata", "-1", "-c:v", "copy", "-video_track_timescale", "24", "-t", str(seconds),
         "-movflags", "+faststart", target], work, 180, "Could not mux the selected film tracks.")


def validate_delivery(film, target, cut, work, soft_captions=False):
    encoded = run([film.probe, "-v", "error", *film.input_options(target), "-show_entries",
                   "stream=codec_type,codec_name,width,height,avg_frame_rate,nb_frames,duration,duration_ts,"
                   "time_base,start_time,channels,sample_rate:format=duration", "-of", "json", target],
                  work, 15, "Could not inspect the delivered movie.")
    info = json.loads(encoded)
    streams = info.get("streams", [])
    videos = [s for s in streams if s.get("codec_type") == "video"]
    sounds = [s for s in streams if s.get("codec_type") == "audio"]
    subs = [s for s in streams if s.get("codec_type") == "subtitle"]
    fmt = info.get("format", {})
    expected, tolerance = Fraction(cut.frames, cut.rate), Fraction(1, 2 * cut.rate)
    caption_count_ok = len(subs) <= 1 if soft_captions is None else len(subs) == int(soft_captions)
    if (len(videos) != 1 or len(sounds) != 1 or not caption_count_ok
            or len(streams) != len(videos) + len(sounds) + len(subs)):
        raise film_error("The delivered film has unexpected streams.", "stage_output_format", 422)
    video, audio = videos[0], sounds[0]
    audio_duration = duration(audio, fmt)
    if (video.get("codec_name") != "h264" or audio.get("codec_name") != "aac"
            or audio.get("sample_rate") != "48000" or audio.get("channels") != 2
            or video.get("start_time") != "0.000000" or audio.get("start_time") != "0.000000"
            or video.get("nb_frames") != str(cut.frames) or video.get("avg_frame_rate") != f"{cut.rate}/1"
            or (video.get("width"), video.get("height")) != cut.dimensions
            or duration(video, fmt) != expected or not audio_duration or abs(audio_duration - expected) > tolerance
            or abs(Fraction(fmt.get("duration", "0")) - expected) > tolerance
            or (subs and subs[0].get("codec_name") != "mov_text")):
        raise film_error("The delivered film does not match the approved timeline, resolution or codecs.",
                         "stage_output_format", 422)


def full_decode(film, target, frames, work):
    stats = run([film.encoder, "-v", "error", "-nostdin", "-xerror", "-threads", "2", *film.input_options(target),
                 "-i", target, "-map", "0:v:0", "-map", "0:a:0", "-fps_mode", "passthrough",
                 "-progress", "pipe:1", "-nostats", "-f", "null", "-"], work, 420,
                "The final film contains a frame or audio packet that could not be decoded.")
    result = dict(line.split("=", 1) for line in stats.decode("ascii", errors="replace").splitlines() if "=" in line)
    if result.get("progress") != "end" or result.get("frame", "").strip() != str(frames):
        raise film_error("The decoded frame count disagrees with the timeline.", "stage_output_frames", 422)


def contact_sheet(film, target, frames, work, output, *, portrait=False):
    picks = min(12, frames)
    selected = [round(i * (frames - 1) / max(1, picks - 1)) for i in range(picks)]
    expression = "+".join(f"eq(n\\,{n})" for n in selected)
    columns = min(4, picks)
    rows = (picks + columns - 1) // columns
    cell = "144:256" if portrait else "256:144"
    vf = (f"select={expression},scale={cell}:force_original_aspect_ratio=decrease,"
          f"pad={cell}:(ow-iw)/2:(oh-ih)/2:color=black,tile={columns}x{rows}:padding=2:margin=2")
    jpg = output / "frames.jpg"
    run([film.encoder, "-v", "error", "-nostdin", "-xerror", "-threads", "2",
         *film.input_options(target), "-i", target, "-map", "0:v:0", "-an", "-vf", vf,
         "-frames:v", "1", "-q:v", "3", "-threads", "1", jpg], work, 360,
        "Could not render the frame-review contact sheet.")
    if not jpg.is_file() or jpg.stat().st_size < 32:
        raise film_error("The contact sheet is empty.", "stage_qc", 422)
    return {"file": jpg.name, "mime": "image/jpeg", "sha256": digest(jpg),
            "bytes": jpg.stat().st_size, "frameIndexes": selected, "fps": 24}


def render_stages(media, repo, plan, cut, paths, work, output, selected, stage_callback=None, stem_cache=None):
    """Render one frozen stage configuration in the Director's unpublished staging directory."""
    if not selected:
        return media.render(cut, paths, work, output)
    check_stage_inputs(plan, selected, repo)
    stages = settings(selected)
    receipts = {stage: {"template": name, "state": "ran" if enabled else "skipped"}
                for stage, (name, enabled, _) in stages.items()}
    export_template, _, export_options = stages["export"]
    resolution = ("1080p" if export_template == "mp4-hq" else cut.resolution)
    if export_template.endswith("-api"):
        resolution = choice(export_options.get("resolution", cut.resolution), ("720p", "1080p"), "export resolution")
    cut = replace(cut, resolution=resolution)
    name, captions_enabled, caption_options = stages["captions"]
    burn = captions_enabled and name == "timed-srt"
    base_cut = cut if burn else replace(cut, scenes=tuple(replace(scene, subtitle="") for scene in cut.scenes))
    film = media.film
    seconds = int(cut.frames / cut.rate)
    stems = make_stems(film, repo, plan, stages, work, stage_callback, receipts, stem_cache)
    text = ""
    if captions_enabled:
        if name.endswith("-api"):
            result = api_result(stage_callback, "captions", story_data(plan, "captions", caption_options), {})
            text = parse_srt(response_file(result, "captions", 512 * 1024), seconds)
        else:
            text = subtitles(cut)
    receipt = media.render(base_cut, paths, work, output)
    target = output / "film.mp4"
    caption_file = None
    if text:
        caption_file = output / "subtitles.srt"
        caption_file.write_text(text, encoding="utf-8")
    receipts["captions"].update(cues=len(text.rstrip().split("\n\n")) if text else 0,
                                 mode="burned" if text and burn else "selectable" if text else "none")
    audio, extras = mix_audio(film, plan, stages, receipts, stems, target, output, work, stage_callback)
    soft = caption_file if not burn else None
    code = caption_options.get("filmLanguage") or export_options.get("filmLanguage")
    caption_language = language_info(code) if code else {}
    if stages["music"][:2] == ("ace-step", True):
        music = output/"music.wav"
        shutil.copyfile(stems["music"], music)
        extras.append({"file": music.name, "mime": "audio/wav", "sha256": receipts["music"]["sha256"],
                       "bytes": music.stat().st_size})
    if audio or (soft and not export_template.endswith("-api")):
        # For an external finisher, apply selectable captions once on its return.
        muxed = work / "local-mix.mp4"
        remux(film, target, audio, None if export_template.endswith("-api") else soft, muxed, seconds, work,
              caption_language.get("iso639_2"))
        muxed.replace(target)
    geometry = {"seconds": seconds, "frames": cut.frames, "fps": 24,
                "width": cut.dimensions[0], "height": cut.dimensions[1]}
    if export_template.endswith("-api"):
        sources = {"video": target}
        if caption_file:
            sources["captions"] = caption_file
        data = dict(geometry, options={k:v for k,v in export_options.items() if k != "filmLanguage"})
        if caption_language:
            data["language"] = caption_language["id"]
        response = api_result(stage_callback, "export", data, sources)
        remote = work / "returned.mp4"
        remote.write_bytes(response_file(response, "video", 256 * 1024 * 1024))
        # Validate the actual returned cut before muxing so truncation cannot
        # hide a changed duration, extra frames or an invalid time origin.
        validate_delivery(film, remote, cut, work, soft_captions=None)
        prepared = work / "delivery.mp4"
        remux(film, remote, None, soft, prepared, seconds, work, caption_language.get("iso639_2"))
        prepared.replace(target)
    validate_delivery(film, target, cut, work, bool(soft))
    receipts["export"].update(geometry)
    artifacts = []
    qc, _, qc_options = stages["qc"]
    if qc.endswith("-api"):
        data = dict(geometry, options={k:v for k,v in qc_options.items() if k != "filmLanguage"})
        if caption_language:
            data["language"] = caption_language["id"]
        answer = api_result(stage_callback, "qc", data, {"video": target}).get("data", {})
        if (not isinstance(answer, dict) or answer.get("passed") is not True
                or type(answer.get("frames")) is not int or answer["frames"] != cut.frames
                or ("seconds" in answer and (type(answer["seconds"]) not in (int, float)
                                             or not math.isfinite(answer["seconds"])
                                             or abs(answer["seconds"] - seconds) > 1 / 48))):
            raise film_error("The review API rejected this film or reported the wrong frame count.", "stage_qc", 422)
    elif qc == "full-decode":
        full_decode(film, target, cut.frames, work)
        artifacts.append(contact_sheet(film, target, cut.frames, work, output, portrait=cut.ratio == "9:16"))
    receipts["qc"].update(checkedFrames=cut.frames, decodedAll=qc == "full-decode")
    return {**receipt, **geometry, "fps": str(cut.fps), "audioExports": extras,
            "stageReceipts": receipts, "stageArtifacts": artifacts}

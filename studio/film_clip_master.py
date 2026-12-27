"""Music video assembly uses the frozen master as its only soundtrack."""
from film_clip_audio import timeline


def timestamp(ms):
    seconds, millis = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def assemble(director, plan, cut, paths, work, output, include_captions):
    source = timeline(director.repo, plan.audio_revision)
    result = director.media.render(cut, paths, work, output, master_audio=True)
    cues = source["segments"] if include_captions else []
    if cues:
        srt = "\n\n".join(f"{n}\n{timestamp(cue['startMs'])} --> {timestamp(cue['endMs'])}\n{cue['text']}"
                          for n, cue in enumerate(cues, 1))
        (output / "subtitles.srt").write_text(srt + "\n", encoding="utf-8")
    master = {"template": "recording-master", "state": "used", "source": source["asset"],
              "sourceSha256": source["sha256"], "revision": source["revision"], "startMs": source["startMs"],
              "endMs": source["endMs"], "samples48k": source["durationMs"] * 48,
              "videoTailPaddingSamples": cut.frames * 2000 - source["durationMs"] * 48}
    result["stageReceipts"] = {
        "mix": master,
        "voice": {"template": "recording-master", "state": "skipped"},
        "music": {"template": "recording-master", "state": "used"},
        "effects": {"template": "recording-master", "state": "skipped"},
        "captions": {"template": "timed-lyrics", "state": "used" if cues else "skipped", "segments": len(cues)},
        "export": {"template": "ffmpeg-master", "state": "used"},
        "qc": {"template": "ffprobe-master", "state": "used", "frames": cut.frames}}
    return result

"""Local FFmpeg adapter. Paths, filters and command structure are Studio-owned."""

from fractions import Fraction
from pathlib import Path
import json
import os
import shutil
import subprocess
import textwrap

from film_core import film_error


SAMPLE_RATE = 48000
ENCODE_TIMEOUT_SECONDS = {"720p": 240, "1080p": 600}
DEMUXER = {
    ".png": "png_pipe", ".jpg": "jpeg_pipe", ".jpeg": "jpeg_pipe", ".webp": "webp_pipe",
    ".mp4": "mov", ".webm": "matroska", ".wav": "wav", ".mp3": "mp3",
}


def run(command, cwd, seconds, message):
    try:
        result = subprocess.run(
            [str(part) for part in command], cwd=cwd, stdin=subprocess.DEVNULL,
            capture_output=True, timeout=seconds,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise film_error("The local encoder timed out. Use a shorter cut or smaller sources.",
                         "film_timeout", 422) from exc
    except OSError as exc:
        raise film_error("FFmpeg and FFprobe are required for film export.", "film_encoder_missing", 503) from exc
    if result.returncode:
        raise film_error(message, "film_decode_failed", 422)
    return result.stdout


def duration(stream, container):
    try:
        if "duration_ts" in stream and stream.get("time_base") not in {None, "0/0"}:
            length = stream["duration_ts"] * Fraction(stream["time_base"])
        else:
            length = Fraction(stream.get("duration") or container.get("duration") or "0")
    except (ValueError, ZeroDivisionError, TypeError):
        length = Fraction(0)
    return length if length > 0 else None


def sample(frame, rate):
    return round(Fraction(frame * SAMPLE_RATE, 1) / rate)


def timecode(frame, rate):
    total_ms = round(Fraction(frame * 1000, 1) / rate)
    total_seconds, ms = divmod(total_ms, 1000)
    minutes, s = divmod(total_seconds, 60)
    h, m = divmod(minutes, 60)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def subtitles(cut):
    blocks, cursor = [], 0
    for scene in cut.scenes:
        end = cursor + scene.frames
        caption = "\n".join(line for line in scene.subtitle.splitlines() if line.strip())
        if caption:
            blocks.append(f"{len(blocks) + 1}\n{timecode(cursor, cut.rate)} --> {timecode(end, cut.rate)}\n{caption}")
        cursor = end
    return "\n\n".join(blocks) + "\n" if blocks else ""


def overlay(work, filename, content, width, scale, size, baseline, bottom=False):
    size = round(size * scale)
    inset = round(baseline * scale)
    y = f"h-th-{inset}" if bottom else str(inset)
    columns = max(12, int((width - round(100 * scale)) / (size * .8)))
    wrapped = "\n".join(textwrap.fill(line, width=columns) for line in content.splitlines())
    (work / filename).write_text(wrapped, encoding="utf-8")
    return (
        f",drawtext=fontfile=caption.ttf:textfile={filename}:expansion=none:fontsize={size}"
        f":fontcolor=white:box=1:boxcolor=black@0.68:boxborderw={round(9 * scale)}"
        f":line_spacing={round(4 * scale)}:x=(w-tw)/2:y={y}"
    )


class FFmpegFilm:
    def __init__(self, encoder):
        self.encoder = Path(encoder) if encoder else None
        self.probe = self.encoder.with_name("ffprobe" + self.encoder.suffix) if self.encoder else None

    @staticmethod
    def input_options(path):
        demuxer = DEMUXER[path.suffix.lower()]
        options = ["-protocol_whitelist", "file", "-max_streams", "24", "-f", demuxer]
        if demuxer == "mov":
            options.extend(["-enable_drefs", "0"])
        return options

    def inspect(self, path, work):
        body = run(
            [self.probe, "-v", "error", *self.input_options(path),
             "-show_entries",
             "stream=index,codec_type,codec_name,width,height,avg_frame_rate,nb_frames,duration,duration_ts,time_base,"
             "start_time,sample_rate,channels,channel_layout"
             ":stream_disposition=attached_pic:stream_side_data=rotation:format=duration",
             "-of", "json", path],
            work, 15, "A media source could not be opened by FFprobe.",
        )
        try:
            return json.loads(body)
        except (ValueError, RecursionError) as exc:
            raise film_error("FFprobe returned an invalid media description.", "film_decode_failed", 422) from exc

    def source_info(self, sources, work):
        info = {}
        for path, kind in sources.values():
            if path in info:
                continue
            data = self.inspect(path, work)
            streams = data.get("streams", [])
            video = next((stream for stream in streams if stream.get("codec_type") == "video"
                          and not stream.get("disposition", {}).get("attached_pic")), None)
            audio = next((stream for stream in streams if stream.get("codec_type") == "audio"), None)
            if kind in {"image", "video"} and (
                not video or not 1 <= video.get("width", 0) <= 8192 or not 1 <= video.get("height", 0) <= 8192
                or video["width"] * video["height"] > 16777216
            ):
                raise film_error("Choose a decodable still or video up to 16 megapixels.",
                                 "film_decode_failed", 422)
            if kind == "audio" and not audio:
                raise film_error("The soundtrack does not contain a decodable audio stream.",
                                 "film_decode_failed", 422)
            info[path] = (video, audio, data.get("format", {}))
        return info

    @staticmethod
    def audio_filter(label, start, count, suffix):
        return (
            f"{label}aresample={SAMPLE_RATE}:async=1:first_pts=0,"
            f"aformat=sample_fmts=fltp:sample_rates={SAMPLE_RATE}:channel_layouts=stereo,"
            f"atrim=start_sample={start}:end_sample={start + count},asetpts=N/SR/TB{suffix}"
        )

    def filters(self, cut, paths, info, work):
        width, height = cut.dimensions
        text_scale = Fraction(min(width, height), 720)
        filters = []
        cursor = 0
        for i, scene in enumerate(cut.scenes):
            path, kind = paths[scene.asset_id]
            video, audio, container = info[path]
            available = duration(video, container)
            if kind == "video" and available is not None:
                # The fps filter rounds the source EOF to the nearest output frame.
                available_frames = (available * cut.rate + Fraction(1, 2)) // 1
                if scene.end > available_frames:
                    raise film_error(f"Scene {i + 1} extends beyond its clip. Shorten its end frame.",
                                     "film_clip_range", 422)
            still = "tpad=stop_mode=clone:stop=-1," if kind == "image" else ""
            vf = (
                f"[{i}:{video['index']}]{still}fps=fps={cut.fps}:start_time=0,"
                f"trim=start_frame={scene.start}:end_frame={scene.end},setpts=PTS-STARTPTS,"
                f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2:reset_sar=1,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,format=yuv420p"
            )
            if scene.title:
                vf += overlay(work, f"title-{i}.txt", scene.title, width, text_scale, 34, 32)
            if scene.subtitle:
                vf += overlay(work, f"subtitle-{i}.txt", scene.subtitle, width, text_scale, 30, cut.caption_bottom, bottom=True)
            filters.append(f"{vf}[v{i}]")

            end = cursor + scene.frames
            count = sample(end, cut.rate) - sample(cursor, cut.rate)
            if kind == "video" and audio:
                padded = f",apad=whole_len={count},atrim=end_sample={count}[a{i}]"
                filters.append(self.audio_filter(f"[{i}:{audio['index']}]", sample(scene.start, cut.rate),
                                                 count, padded))
            else:
                filters.append(f"anullsrc=r={SAMPLE_RATE}:cl=stereo,atrim=end_sample={count}[a{i}]")
            cursor = end

        n = len(cut.scenes)
        video_inputs = "".join(f"[v{i}]" for i in range(n))
        audio_inputs = "".join(f"[a{i}]" for i in range(n))
        filters.append(
            f"{video_inputs}concat=n={n}:v=1:a=0,settb=expr={cut.rate.denominator}/{cut.rate.numerator},setpts=N[video]"
        )
        audio_label = "base" if cut.audio else "audio"
        filters.append(f"{audio_inputs}concat=n={n}:v=0:a=1,asetpts=N/SR/TB[{audio_label}]")
        if cut.audio:
            path, _ = paths[cut.audio.asset_id]
            _, audio, container = info[path]
            available = duration(audio, container)
            if available is not None and Fraction(cut.audio.start, 1) / cut.rate >= available:
                raise film_error("The soundtrack trim starts after the source ends.", "film_audio_range", 422)
            offset = sample(cut.audio.offset, cut.rate)
            total = sample(cut.frames, cut.rate)
            mix = f",volume={cut.audio.gain / 100:.2f},adelay={offset}S:all=1,apad=whole_len={total}[music]"
            filters.append(self.audio_filter(f"[{n}:{audio['index']}]", sample(cut.audio.start, cut.rate),
                                             total - offset, mix))
            filters.append(
                f"[base][music]amix=inputs=2:duration=first:normalize=0,"
                f"alimiter=limit=0.95:level=0:latency=1,atrim=end_sample={total}[audio]"
            )
        return ";".join(filters)

    def render(self, cut, paths, work, output):
        if not self.encoder or not self.encoder.is_file() or not self.probe.is_file():
            raise film_error("FFmpeg and FFprobe are required for film export.", "film_encoder_missing", 503)
        info = self.source_info(paths, work)
        if any(scene.title or scene.subtitle for scene in cut.scenes):
            fonts = Path(os.environ.get("SystemRoot", "C:/Windows")) / "Fonts"
            font = next((path for path in (fonts / "segoeui.ttf", fonts / "arial.ttf",
                                         Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")) if path.is_file()), None)
            if not font:
                raise film_error("Install a system font to render film titles and captions.", "film_font_missing", 503)
            shutil.copyfile(font, work / "caption.ttf")
        graph = self.filters(cut, paths, info, work)
        args = [self.encoder, "-hide_banner", "-loglevel", "error", "-nostdin", "-filter_complex_threads", "2"]
        for asset_id in [scene.asset_id for scene in cut.scenes] + ([cut.audio.asset_id] if cut.audio else []):
            path, _ = paths[asset_id]
            args.extend(["-threads", "2", *self.input_options(path), "-i", path])
        target = output / "film.mp4"
        run([*args, "-filter_complex", graph, "-map", "[video]", "-map", "[audio]",
             "-map_metadata", "-1", "-map_chapters", "-1",
             "-c:v", "libx264", "-threads", "3", "-preset", "veryfast", "-crf", "20",
             "-pix_fmt", "yuv420p", "-r", cut.fps, "-fps_mode", "cfr", "-video_track_timescale", cut.rate.numerator,
             "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", target],
            work, ENCODE_TIMEOUT_SECONDS[cut.resolution],
            "FFmpeg could not render the cut. Check the source files and encoding support.")

        data = self.inspect(target, work)
        video = next((stream for stream in data["streams"] if stream["codec_type"] == "video"), {})
        width, height = cut.dimensions
        if (video.get("codec_name") != "h264" or video.get("nb_frames") != str(cut.frames)
                or video.get("avg_frame_rate") != str(cut.rate.numerator) + "/" + str(cut.rate.denominator)
                or (video.get("width"), video.get("height")) != (width, height)
                or not any(stream.get("codec_name") == "aac" for stream in data["streams"])):
            raise film_error("The rendered file did not match the saved frame count or format.",
                             "film_output_mismatch", 422)
        caption = subtitles(cut)
        if caption:
            (output / "subtitles.srt").write_text(caption, encoding="utf-8")
        return {"frames": cut.frames, "fps": cut.fps, "width": width, "height": height}

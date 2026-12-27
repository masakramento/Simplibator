"""FFmpeg frame receipts and bounded, chapter-based director export."""
from contextlib import nullcontext
from fractions import Fraction
import shutil

from director_core import FPS
from film_core import Cut, film_error
from film_direction_values import LANDSCAPE_TAKE_SIZE
from film_ffmpeg import duration, run, sample, subtitles


class DirectorMedia:
    def __init__(self, film_renderer):
        self.film = film_renderer

    def inspect_take(self, path, expected, work, *, first_index=1, visible_frames=None, expected_size=LANDSCAPE_TAKE_SIZE):
        video, audio, data = self.film.source_info({"clip": (path, "video")}, work)[path]
        if (video.get("codec_name") != "h264" or video.get("nb_frames") != str(expected + 1)
                or video.get("avg_frame_rate") != f"{FPS}/1"
                or (video.get("width"), video.get("height")) != expected_size
                or audio is None or audio.get("codec_name") != "aac"):
            raise film_error("LTX did not produce the expected timed video and audio.", "director_media", 422)
        count = expected if visible_frames is None else visible_frames
        self.frame(path, first_index, work / "first.png")
        self.frame(path, first_index + count - 1, work / "last.png")
        return {"sourceFrames": expected + 1, "frames": count, "fps": FPS,
                "width": video["width"], "height": video["height"], "audio": True}

    def frame(self, path, index, image):
        # Frame indexes passed here are checked against the take receipt. Decode
        # through the selected frame rather than seeking into an approximate keyframe.
        run([self.film.encoder, "-v", "error", "-nostdin", "-xerror", "-threads", "2",
             *self.film.input_options(path), "-i", path, "-map", "0:v:0",
             "-vf", f"select=eq(n\\,{index})", "-frames:v", "1", "-threads", "1", image],
            image.parent, 30, "Could not decode the selected video frame.")
        if not image.is_file():
            raise film_error("The selected video frame is missing.", "director_media", 422)

    def difference(self, a, b, work, *, portrait=False):
        sample_size = "18:32" if portrait else "32:18"
        def pixels(path):
            return run([self.film.encoder, "-v", "error", "-nostdin", "-xerror",
                        *self.film.input_options(path), "-i", path,
                        "-vf", f"scale={sample_size}:force_original_aspect_ratio=increase,crop={sample_size},format=rgb24",
                        "-frames:v", "1", "-threads", "1", "-f", "rawvideo", "-"],
                       work, 15, "Could not compare the two guide frames.")
        x, y = pixels(a), pixels(b)
        if len(x) != 32 * 18 * 3 or len(y) != len(x):
            raise film_error("Could not compare the guide frames.", "director_media", 422)
        return round(sum(abs(v - w) for v, w in zip(x, y)) / (len(x) * 255), 5)

    def render(self, cut, paths, work, output, *, master_audio=False):
        # FFmpeg runs on at most eight source clips at once (file handles, decoder
        # buffers and Windows process arguments stay bounded for a long film).
        manifest = ["ffconcat version 1.0"]
        audio_path = work / "audio.pcm"
        with (nullcontext(None) if master_audio else audio_path.open("xb")) as track:
            for i in range(0, len(cut.scenes), 8):
                part = Cut(cut.fps, cut.ratio, cut.scenes[i:i + 8], resolution=cut.resolution, caption_bottom=cut.caption_bottom)
                part_dir = work / f"part-{i // 8:03d}"
                part_dir.mkdir()
                ids = {scene.asset_id for scene in part.scenes}
                self.film.render(part, {key: paths[key] for key in ids}, part_dir, part_dir)
                # MP4 audio priming can shift the video in the concat demuxer.
                # Concatenate video-only parts and exactly trimmed PCM separately.
                src = part_dir / "film.mp4"
                pcm, pic = part_dir / "part.pcm", part_dir / "video.mp4"
                count = sample(part.frames, cut.rate)
                chapter = [self.film.encoder, "-v", "error", "-nostdin", *self.film.input_options(src), "-i", src,
                           "-map", "0:v", "-c:v", "copy", "-video_track_timescale", str(FPS), pic]
                if track:
                    chapter += ["-map", "0:a", "-af", f"apad=whole_len={count},atrim=end_sample={count},asetpts=N/SR/TB",
                                "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", "-f", "s16le", pcm]
                run(chapter, work, 45, "Could not synchronize the chapter's audio and video.")
                if track:
                    if pcm.stat().st_size != count * 4:
                        raise film_error("Chapter audio does not match the saved frame count.", "director_media", 422)
                    with pcm.open("rb") as stream:
                        shutil.copyfileobj(stream, track)
                manifest.extend([f"file {part_dir.name}/video.mp4", f"duration {part.frames / FPS:.9f}"])
        listing = work / "movie.ffconcat"
        listing.write_text("\n".join(manifest) + "\n", encoding="ascii")
        target = output / "film.mp4"
        total = sample(cut.frames, cut.rate)
        command = [self.film.encoder, "-hide_banner", "-loglevel", "error", "-nostdin",
                   "-protocol_whitelist", "file", "-f", "concat", "-safe", "1", "-i", listing]
        if not master_audio:
            command += ["-protocol_whitelist", "file", "-f", "s16le", "-ar", "48000", "-ac", "2", "-i", audio_path]
        base = "[1:a]asetpts=N/SR/TB"
        if master_audio:
            sound, _ = paths[cut.audio.asset_id]
            command += [*self.film.input_options(sound), "-i", sound]
            graph = (f"[1:a]aresample=48000,aformat=channel_layouts=stereo,apad=whole_len={total},"
                     f"atrim=end_sample={total},asetpts=N/SR/TB[audio]")
        elif cut.audio:
            sound, _ = paths[cut.audio.asset_id]
            command += [*self.film.input_options(sound), "-i", sound]
            graph = (f"{base}[base];[2:a]aresample=48000:async=1:first_pts=0,"
                     f"aformat=channel_layouts=stereo,volume={cut.audio.gain / 100:.2f},"
                     f"apad=whole_len={total},atrim=end_sample={total}[track];"
                     "[base][track]amix=inputs=2:duration=first:normalize=0,"
                     f"alimiter=limit=0.95:level=0:latency=1,atrim=end_sample={total},asetpts=N/SR/TB[audio]")
        else:
            graph = base + "[audio]"
        run([*command, "-filter_complex", graph, "-map", "0:v:0", "-map", "[audio]",
             "-map_metadata", "-1", "-map_chapters", "-1", "-c:v", "copy", "-video_track_timescale", str(FPS),
             "-c:a", "aac", "-b:a", "192k", "-t", f"{cut.frames / FPS:.6f}", "-movflags", "+faststart", target],
            work, 300, "Could not join the generated film chapters.")
        video, audio, fmt = self.film.source_info({"film": (target, "video")}, work)[target]
        length = duration(video, fmt)
        expected = Fraction(cut.frames, FPS)
        audio_length = duration(audio, fmt) if audio else None
        container = Fraction(fmt.get("duration") or "0")
        # A muxed AAC track may round its tail by a small number of samples.
        # Check the video exactly and allow a sub-half-frame audio/end tolerance.
        tolerance = Fraction(1, FPS * 2)
        if (video.get("nb_frames") != str(cut.frames) or video.get("avg_frame_rate") != f"{FPS}/1"
                or (video.get("width"), video.get("height")) != cut.dimensions
                or length != expected or abs(container - expected) > tolerance
                or not audio or audio.get("codec_name") != "aac" or not audio_length
                or abs(audio_length - expected) > tolerance):
            raise film_error("The assembled film does not match the saved timeline. "
                             f"Expected {cut.frames} frames; video {length}s, audio {audio_length}s.",
                             "director_media", 422)
        captions = subtitles(cut)
        if captions:
            (output / "subtitles.srt").write_text(captions, encoding="utf-8")
        return {"frames": cut.frames, "fps": str(FPS), "seconds": float(length),
                "width": video["width"], "height": video["height"]}

"""Adapter from the current project's frozen versions to local FFmpeg jobs."""
import hashlib
import json
import os
from fractions import Fraction
from pathlib import Path
import re
import shutil
import stat
import tempfile
from threading import Lock

from film_ffmpeg import duration, run
from project_core import MEDIA, WorkspaceError
from project_storage import ProjectMedia
from social_sources import SocialVideos
from store import now
from workflow_core import run as run_workflow

LOCK = Lock()
URL = re.compile(r"/media/([a-f0-9]{32})/([\w.-]+\.[a-zA-Z0-9]+)\Z")
LIMIT = 512 * 1024**2


def fail():
    raise WorkspaceError("Use intact local media with the required tracks and duration.", "workflow_media", 422)


def checked_file(path):
    for folder in (path.parent.parent, path.parent):
        state = folder.lstat()
        if not stat.S_ISDIR(state.st_mode) or getattr(state, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            fail()
    state = path.lstat()
    if (not stat.S_ISREG(state.st_mode) or state.st_nlink != 1
            or getattr(state, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not 1 <= state.st_size <= 4 * LIMIT or path.resolve(strict=True) != path.absolute()):
        fail()
    return state


def checked_read(path, expected, target=None):
    before = checked_file(path)
    digest = hashlib.sha256()
    with path.open("rb") as source:
        opened = os.fstat(source.fileno())
        if not os.path.samestat(before, opened) or opened.st_nlink != 1:
            fail()
        remaining = before.st_size
        while remaining:
            block = source.read(min(remaining, 1024**2))
            if not block:
                fail()
            remaining -= len(block)
            digest.update(block)
            if target:
                target.write(block)
        if source.read(1) or digest.hexdigest() != expected:
            fail()
        after = checked_file(path)
        if (not os.path.samestat(before, after) or before.st_size != after.st_size
                or before.st_mtime_ns != after.st_mtime_ns):
            fail()


def frozen_inputs(root, rows, work):
    """Keep FFmpeg off mutable source paths. Repeated inputs share one checked copy."""
    originals, copies, paths = {}, {}, []
    for row in rows:
        url, digest = row.get("url"), row.get("sha256")
        match = URL.fullmatch(url) if isinstance(url, str) else None
        if not match or not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
            fail()
        path = root.joinpath(*match.groups())
        suffix = path.suffix.lower()
        if suffix not in MEDIA or MEDIA[suffix][0] != row["type"] or originals.get(path, digest) != digest:
            fail()
        if path not in originals:
            originals[path] = digest
            copies[path] = work / f"source-{len(copies)}{suffix}"
        paths.append(copies[path])
    required = sum(checked_file(path).st_size for path in originals)
    if shutil.disk_usage(work).free < required + 128 * 1024**2:
        raise WorkspaceError("Insufficient temporary disk space.", "workflow_space", 409)
    for path, digest in originals.items():
        with copies[path].open("xb") as target:
            checked_read(path, digest, target)
    return paths, originals


def last_frame(ff, path, work):
    # Decoded frame count works for VFR and containers without a reliable frame total.
    raw = run([ff.probe, "-v", "error", *ff.input_options(path), "-threads", 2,
               "-select_streams", "V:0", "-count_frames", "-show_entries", "stream=nb_read_frames",
               "-of", "json", path], work, 600, "Could not count decoded video frames.")
    try:
        count = int(json.loads(raw)["streams"][0]["nb_read_frames"])
    except (ValueError, KeyError, TypeError, IndexError):
        fail()
    if count < 1:
        fail()
    return count - 1


def packets(ff, path, work, video):
    """Bound the probe to ten minutes of 24 fps video or Studio AAC plus one excess packet."""
    limit = 14400 if video else 30000
    raw = run([ff.probe, "-v", "error", *ff.input_options(path), "-select_streams", "V:0" if video else "a:0",
               "-read_intervals", f"%+#{limit + 1}", "-show_packets", "-show_streams", "-show_data_hash", "sha256",
               "-show_entries", "stream=codec_name,time_base,nb_frames,duration_ts,start_pts,extradata_hash,"
               "width,height,avg_frame_rate,sample_aspect_ratio,pix_fmt,color_range,color_space,color_transfer,"
               "color_primaries:stream_disposition=:stream_tags=:packet=pts,dts,duration,data_hash,flags"
               ":packet_side_data=side_data_type,skip_samples,discard_padding", "-of", "json", path],
              work, 120, "Could not read the selected MP4 packet timing.")
    try:
        data = json.loads(raw)
        stream, = data["streams"]
        rows = data["packets"]
        if (not 0 < len(rows) <= limit or int(stream["nb_frames"]) != len(rows)
                or not stream["extradata_hash"] or any(not p["data_hash"] for p in rows)):
            fail()
        if not video:
            return stream, rows
        # Compare timelines in frame units even when the MP4 track timescales differ.
        clock = stream.pop("time_base").split("/")
        step, remainder = divmod(int(clock[1]), 24)
        if (clock[0] != "1" or step < 1 or remainder or stream["start_pts"] != 0
                or stream.pop("duration_ts") != len(rows) * step or stream["avg_frame_rate"] != "24/1"
                or "K" not in rows[0]["flags"] or rows[0]["pts"] != 0):
            fail()
        del stream["nb_frames"]
        if (sorted(p["pts"] for p in rows) != list(range(0, len(rows) * step, step))
                or any(p["duration"] != step or p["dts"] % step or "D" in p["flags"]
                       or p["dts"] != rows[0]["dts"] + i * step for i, p in enumerate(rows))):
            fail()
        return stream, [(p["pts"] // step, p["dts"] // step, p["data_hash"]) for p in rows]
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        fail()


def ending_inputs(ff, paths, info, work, cut):
    """Build two private, video-only segments. No source path enters the concat list."""
    master, ending = paths
    audio = info[0][1]
    if (any(path.suffix != ".mp4" for path in paths)
            or any(v.get("codec_name") != "h264" or v.get("avg_frame_rate") != "24/1"
                   or any(s.get("rotation") for s in v.get("side_data_list", [])) for v, _, _ in info)
            or not audio or audio.get("codec_name") != "aac" or audio.get("time_base") != "1/48000"
            or sum(s.get("codec_type") == "audio" for s in ff.inspect(master, work)["streams"]) != 1):
        raise WorkspaceError("Choose 24 fps H.264 MP4 files and one 48 kHz AAC master track.", "workflow_format", 422)
    header, first = packets(ff, master, work, True)
    other, last = packets(ff, ending, work, True)
    if header != other:
        raise WorkspaceError("Match the master dimensions and H.264 configuration.", "workflow_format", 422)
    if cut + len(last) != len(first):
        raise WorkspaceError("The new ending must exactly fill the remaining frames.", "workflow_length", 422)
    # B-frames may use a future reference. Keep a complete display prefix in decode order.
    if first[0][1] != last[0][1] or any(pts >= cut for pts, _, _ in first[:cut]):
        raise WorkspaceError("Choose a cut that does not split reordered frames.", "workflow_boundary", 422)
    expected = first[:cut] + [(pts + cut, dts + cut, sha) for pts, dts, sha in last]
    if shutil.disk_usage(work).free < sum(path.stat().st_size for path in paths) + LIMIT:
        raise WorkspaceError("Insufficient temporary disk space.", "workflow_space", 409)
    for path, frames, name in ((master, cut, "opening.mp4"), (ending, len(last), "ending.mp4")):
        run([ff.encoder, "-nostdin", "-v", "error", "-xerror", *ff.input_options(path), "-i", path,
             "-map", "0:V:0", "-map_metadata", -1, "-map_chapters", -1, "-frames:v", frames, "-c", "copy",
             "-video_track_timescale", 24, "-fs", LIMIT + 1, work / name], work, 180,
            "Could not copy the selected frames.")
    index = work / "edit.txt"
    index.write_text(f"ffconcat version 1.0\nfile opening.mp4\nduration {cut/24:.9f}\nfile ending.mp4\n",
                     encoding="ascii")
    return index, (header, expected)


def preview_seconds(count):
    return [8] + [6] * (count - 1)


def gameplay_lengths(info):
    """Keep the original timeline. Allow one frame of encoder padding at the end."""
    lengths = []
    for video, sound, _ in info:
        length = duration(video, {})
        audio_length = duration(sound or {}, {})
        try:
            offset = abs(Fraction(video["start_time"]) - Fraction((sound or {})["start_time"]))
        except (ValueError, KeyError, TypeError, ZeroDivisionError):
            offset = 1
        if (not length or length * 30 < 1 or not audio_length or offset > Fraction(1, 1000)
                or abs(audio_length - length) > Fraction(1, 30)):
            raise WorkspaceError("Choose MP4 clips with matching video and sound.", "workflow_preview_audio", 422)
        lengths.append(length)
    if sum(lengths) > 600:
        raise WorkspaceError("Use up to ten minutes of gameplay.", "workflow_preview_total", 422)
    return lengths


def operation(job, kinds, info):
    """Build only fixed output options and filters. No input text is interpolated."""
    recipe = job.recipe
    video, audio, container = info[0]
    seconds = float(duration(video or audio or {}, container) or 0)
    if any(v and (v["width"] > 4096 or v["height"] > 4096) for v, _, _ in info):
        fail()
    if recipe == "verify":
        return None, ["-map", "0:V?", "-map", "0:a?", "-f", "null", "-"]
    if seconds <= 0 or seconds > 3600:
        fail()
    if recipe == "frame":
        return ".png", ["-map", "0:V:0", "-an", "-fps_mode", "passthrough", "-frames:v", 1, "-update", "1"]
    if recipe == "sheet":
        return ".png", ["-map", "0:V:0", "-an", "-vf",
                        f"fps=16/{seconds:.6f}:start_time=0,scale=320:180:force_original_aspect_ratio=decrease,"
                        "pad=320:180:(ow-iw)/2:(oh-ih)/2,tile=4x4", "-frames:v", "1"]
    prefix = []
    if recipe == "excerpt":
        if job.length_ms + job.start_ms > seconds * 1000 + 1:
            fail()
        prefix = ["-ss", job.start_ms / 1000, "-t", job.length_ms / 1000]
    elif seconds > 600 and recipe != "publisher-preview":
        fail()
    if recipe == "replace-ending":
        return ".mp4", ["-map", "0:V:0", "-map", "1:a:0", "-c", "copy", "-video_track_timescale", 24,
                        "-movie_timescale", 48000, "-movflags", "+faststart"]
    if recipe in ("extract", "track") or kinds[0] == "audio":
        if not audio:
            fail()
        if recipe == "track":
            return ".mp3", ["-map", "0:a:0", "-vn", "-c:a", "libmp3lame", "-b:a", "320k"]
        return ".wav", [*prefix, "-map", "0:a:0", "-vn", "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le"]
    sound_options = ["-an"] if recipe == "publisher-preview" else ["-c:a", "aac", "-b:a", "192k"]
    out = ["-c:v", "libx264", "-threads", "4", "-crf", "18", "-pix_fmt", "yuv420p",
           *sound_options, "-movflags", "+faststart"]
    if recipe == "publisher-preview-audio":
        lengths = gameplay_lengths(info)
        parts = []
        for i, length in enumerate(lengths):
            parts.append(f"[{i}:V:0]setpts=PTS-STARTPTS,scale=1280:720:force_original_aspect_ratio=decrease,"
                         f"pad=1280:720:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p[v{i}]")
            parts.append(f"[{i}:a:0]aresample=48000,aformat=channel_layouts=stereo,"
                         f"atrim=end_sample={round(length * 48000)},asetpts=PTS-STARTPTS[a{i}]")
        # Convert cadence once after the join so fractional frame boundaries do not accumulate.
        parts.append("".join(f"[v{i}][a{i}]" for i in range(len(info))) +
                     f"concat=n={len(info)}:v=1:a=1[joined][a]")
        parts.append("[joined]fps=30[v]")
        return ".mp4", ["-filter_complex", ";".join(parts), "-map", "[v]", "-map", "[a]",
                        "-ar", 48000, "-ac", 2, "-movie_timescale", 48000, *out]
    if recipe in ("assemble", "publisher-preview"):
        preview = recipe == "publisher-preview"
        cuts = preview_seconds(len(info)) if preview else []
        lengths = [float(duration(v, fmt) or 0) for v, _, fmt in info]
        if preview and any(not cut <= length <= 600 for cut, length in zip(cuts, lengths)):
            raise WorkspaceError("Choose clips long enough for the preview.", "workflow_preview_length", 422)
        if not preview and (min(lengths) <= 0 or sum(lengths) > 600):
            fail()
        width, height = (720, 1280) if not preview and video["height"] > video["width"] else (1280, 720)
        parts = []
        for i, (_, sound, _) in enumerate(info):
            cadence = f"fps=30,trim=end_frame={30 * cuts[i]}" if preview else "fps=24"
            parts.append(f"[{i}:V:0]setpts=PTS-STARTPTS,{cadence},scale={width}:{height}:"
                         f"force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
                         f"setsar=1,format=yuv420p[v{i}]")
            if preview:
                continue
            track = f"[{i}:a:0]aresample=48000,apad" if sound else "anullsrc=r=48000:cl=stereo"
            parts.append(f"{track},aformat=channel_layouts=stereo,atrim=duration={lengths[i]:.6f},"
                         f"asetpts=PTS-STARTPTS[a{i}]")
        if preview:
            parts.append("".join(f"[v{i}]" for i in range(len(info))) +
                         f"concat=n={len(info)}:v=1:a=0[v]")
            return ".mp4", ["-filter_complex", ";".join(parts), "-map", "[v]", "-r", 30, *out]
        parts.append("".join(f"[v{i}][a{i}]" for i in range(len(info))) +
                     f"concat=n={len(info)}:v=1:a=1[v][a]")
        return ".mp4", ["-filter_complex", ";".join(parts), "-map", "[v]", "-map", "[a]", *out]
    if recipe == "soundtrack":
        return ".mp4", ["-map", "0:V:0", "-map", "1:a:0", "-af", "apad", "-t", seconds,
                        "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", *out]
    filters = "pad=ceil(iw/2)*2:ceil(ih/2)*2"
    if recipe == "phone":
        filters = ("scale=w='min(iw,1280)':h='min(ih,1280)':force_original_aspect_ratio=decrease:"
                   "force_divisible_by=2,setsar=1")
    if recipe == "conform":
        filters += ",fps=24"
    return ".mp4", [*prefix, "-map", "0:V:0", "-map", "0:a:0?", "-vf", filters, *out]


class LocalLibrary:
    def __init__(self, project, store, renderer):
        self.project, self.store, self.renderer = project, store, renderer

    def sources(self):
        rows = {}
        for row in SocialVideos(self.project, self.store, None).catalog(ready_only=True):
            if row["kind"] != "import" and row.get("sha256"):
                rows[row["key"]] = {**row, "type": "video"}
        for row in ProjectMedia(self.store).list():
            key = "import:" + row["revision"]
            rows[key] = {**row, "key": key, "type": row["mediaType"], "kind": "import"}
        with self.store.connection() as db:
            results = db.execute("""SELECT v.id, v.data FROM versions v JOIN assets a ON v.asset=a.id
                                    WHERE a.category='workflowResult' ORDER BY v.rowid DESC""")
            for revision, data in results:
                key = "result:" + revision
                rows[key] = {**json.loads(data)["workflowResult"], "kind": "result", "key": key}
        return rows

    def catalog(self):
        return {"sources": [{k: row[k] for k in ("key", "name", "type", "kind", "url", "sha256")}
                            for row in self.sources().values()]}

    def handle(self, payload):
        if not LOCK.acquire(blocking=False):
            raise WorkspaceError("A local workflow is running.", "workflow_busy", 409)
        try:
            return run_workflow(self.project.id, payload, self)
        except OSError as exc:
            raise WorkspaceError("Check local storage and the selected files.", "workflow_media", 422) from exc
        finally:
            LOCK.release()

    def execute(self, job, rows):
        ff = self.renderer
        if not ff.encoder or not ff.probe or not ff.probe.is_file():
            raise WorkspaceError("Install FFmpeg and FFprobe.", "film_encoder_missing", 503)
        kinds = [row["type"] for row in rows]
        if job.recipe == "publisher-preview-audio" and any(
                not str(row.get("url")).lower().endswith(".mp4") for row in rows):
            raise WorkspaceError("Choose MP4 clips with sound.", "workflow_preview_audio", 422)
        with tempfile.TemporaryDirectory(prefix="studio-workflow-") as directory:
            work = Path(directory)
            paths, originals = frozen_inputs(self.store.media, rows, work)
            streams = ff.source_info(dict(enumerate(zip(paths, kinds))), work)
            info = [streams[path] for path in paths]
            suffix, args = operation(job, kinds, info)
            cmd = [ff.encoder, "-nostdin", "-v", "error", "-xerror", "-filter_complex_threads", 2]
            if job.recipe == "replace-ending":
                index, expected = ending_inputs(ff, paths, info, work, job.cut_frame)
                # Disable Annex B conversion to keep each H.264 packet byte-identical.
                cmd.extend(["-protocol_whitelist", "file", "-f", "concat", "-safe", 1, "-auto_convert", 0,
                            "-i", index, *ff.input_options(paths[0]), "-i", paths[0]])
            else:
                for path in paths:
                    cmd.extend([*ff.input_options(path), "-threads", 2, "-i", path])
            cmd.extend(["-map_metadata", -1, "-map_chapters", -1, *args])
            if job.recipe == "frame":
                index = last_frame(ff, paths[0], work)
                cmd.extend(["-vf", f"trim=start_frame={index},setpts=PTS-STARTPTS"])
            if suffix:
                output = work / ("result" + suffix)
                cmd.extend(["-fs", LIMIT + 1, output])
            run(cmd, work, 600, "The selected media could not be processed.")
            for path, digest in originals.items():
                checked_read(path, digest)
            if not suffix:
                video, sound, fmt = info[0]
                return {"verified": True, "sha256": rows[0]["sha256"], "bytes": paths[0].stat().st_size,
                        "seconds": round(float(duration(video or sound or {}, fmt) or 0), 3),
                        "width": (video or {}).get("width"), "height": (video or {}).get("height"),
                        "audio": (sound or {}).get("codec_name")}
            if not output.is_file() or not 12 <= output.stat().st_size <= LIMIT:
                fail()
            kind = MEDIA[suffix][0]
            rendered = ff.source_info({0: (output, kind)}, work)
            if job.recipe == "publisher-preview-audio":
                lengths = gameplay_lengths(info)
                total = sum(lengths)
                frames = int(total * 30 + Fraction(1, 2))
                video, sound, _ = rendered[output]
                if (not sound or sound.get("codec_name") != "aac" or sound.get("sample_rate") != "48000"
                        or sound.get("channels") != 2 or sound.get("channel_layout") != "stereo"
                        or abs((duration(sound, {}) or 0) - total) > Fraction(1, 30)
                        or video.get("codec_name") != "h264" or video.get("avg_frame_rate") != "30/1"
                        or video.get("nb_frames") != str(frames) or duration(video, {}) != Fraction(frames, 30)
                        or (video["width"], video["height"]) != (1280, 720)):
                    fail()
            if job.recipe == "publisher-preview":
                cuts = preview_seconds(len(rows))
                video, sound, fmt = rendered[output]
                if (sound is not None or video.get("codec_name") != "h264" or video.get("avg_frame_rate") != "30/1"
                        or video.get("nb_frames") != str(30 * sum(cuts)) or duration(video, fmt) != sum(cuts)
                        or (video["width"], video["height"]) != (1280, 720)):
                    fail()
            if job.recipe == "replace-ending":
                if (packets(ff, output, work, True) != expected
                        or packets(ff, output, work, False) != packets(ff, paths[0], work, False)):
                    raise WorkspaceError("The splice changed packet data or timing.", "workflow_boundary", 422)
            run([ff.encoder, "-v", "error", "-xerror", *ff.input_options(output), "-i", output,
                 "-map", "0:V?", "-map", "0:a?", "-f", "null", "-"], work, 600,
                "The output did not pass the decode check.")
            media = ProjectMedia(self.store)
            with output.open("rb") as stream:
                blob = media.put(stream, output.stat().st_size, suffix)
            try:
                # Private outputs have their own category, separate from mobile grants and publication.
                result = {"name": job.recipe + "-" + blob.id[:8] + suffix, "url": blob.url, "type": kind,
                          "sha256": blob.sha256, "size": blob.size, "created": now(), "schema": 1,
                          "recipe": job.recipe, "inputs": list(job.inputs), "startMs": job.start_ms,
                          "lengthMs": job.length_ms, "sources": [row["sha256"] for row in rows]}
                if job.recipe == "replace-ending":
                    result.update(cutFrame=job.cut_frame, fps=24, frames=len(expected[1]), streamCopy=True)
                if job.recipe == "publisher-preview":
                    result.update(clipSeconds=cuts, fps=30, frames=30 * sum(cuts), lengthMs=1000 * sum(cuts), silent=True)
                if job.recipe == "publisher-preview-audio":
                    result.update(clipSeconds=[float(s) for s in lengths], fps=30, frames=frames,
                                  lengthMs=round(total * 1000), silent=False, audio="aac", sampleRate=48000, channels=2)
                _, revision = self.store.create_resource("workflowResult", 1, result["name"], result)
                return {"result": {**result, "key": "result:" + revision}}
            except Exception:
                media.remove_unregistered(blob)
                raise

"""Select immutable local videos or a saved edit awaiting its next export."""

from fractions import Fraction
import json
import math
import re
import time
from uuid import uuid4

from film_ffmpeg import duration, run
from film_storage import FilmFiles, content_hash
from project_core import WorkspaceError
from social_queue import export_source, stage_binding, table

VIDEO_URL = re.compile(r"/media/([a-f0-9]{32})/([\w.-]+\.(?:mp4|webm))\Z", re.I)


def source_file(store, url):
    m = VIDEO_URL.fullmatch(url) if isinstance(url, str) else None
    if m:
        path = store.media.joinpath(*m.groups())
        if path.resolve() == path.absolute() and path.is_file():
            return path
    raise WorkspaceError("The video is missing or outside this project.", "social_source", 404)


class SocialVideos:
    def __init__(self, project, store, director_factory):
        self.project, self.store, self.director_factory = project, store, director_factory

    def catalog(self, *, ready_only=False):
        ready, next_exports = {}, []
        saved = None

        def add(value):
            if VIDEO_URL.fullmatch(value.get("url") or ""):
                ready.setdefault(value["key"], value)

        with self.store.connection() as con:
            con.execute("BEGIN")
            if table(con, "director_state"):
                row = con.execute("SELECT body FROM director_state WHERE singleton=1").fetchone()
                saved = json.loads(row[0]) if row else None
            if saved and saved.get("export"):
                receipt = saved["export"]
                plan = con.execute("SELECT body FROM director_plans WHERE id=?", (receipt["revision"],)).fetchone()
                title = (json.loads(plan[0]).get("title") if plan else None) or self.project.name
                add(export_source("director", receipt, title))
            if table(con, "social_director_exports"):
                for row in con.execute("SELECT source FROM social_director_exports ORDER BY rowid DESC"):
                    add(json.loads(row[0]))
            rows = con.execute("""SELECT a.id,a.name,a.category,v.id AS ver,v.data
                FROM versions v JOIN assets a ON a.id=v.asset WHERE
                    a.category='filmExport' OR (a.category='projectMedia' AND a.current=v.id
                    AND json_extract(v.data,'$.projectMedia.mediaType')='video') OR
                    (a.category='asset' AND json_extract(v.data,'$.kind')='video')
                ORDER BY v.rowid DESC""")
            for row in rows:
                body = json.loads(row["data"])
                if row["category"] == "filmExport":
                    add(export_source("edit", body["export"], self.project.name))
                else:
                    item = body.get("projectMedia", body)
                    kind = "import" if row["category"] == "projectMedia" else "video"
                    add({"key": kind + ":" + row["ver"], "kind": kind, "name": row["name"],
                         "url": item.get("url") or item.get("preview"), "sha256": item.get("sha256"),
                         "revision": row["ver"], "bytes": item.get("size"), "future": False})
            if table(con, "director_takes"):
                shot_names = {s["id"]: (s.get("name") or str(i)) for i,s in
                              enumerate((saved or {}).get("plan", {}).get("shots", []) if (saved or {}).get("plan") else [], 1)}
                for row in con.execute("SELECT body FROM director_takes ORDER BY rowid DESC"):
                    take = json.loads(row[0])
                    add({"key": "take:" + take["id"], "kind": "take",
                         "name": shot_names.get(take["shotId"], take["shotId"][:8]) + " · " + take["id"][:8],
                         "url": take["url"], "revision": take["id"], "sha256": take["sha256"], "future": False})
            if ready_only:
                return list(ready.values())
            if self.project.kind == "film":
                cut = FilmFiles.current_cut(con)
                if cut and json.loads(cut["data"])["cut"].get("scenes"):
                    exp = FilmFiles.current_export(con)
                    next_exports.append(self.future("edit", self.project.name, cut["current"], "", exp))
        if self.project.kind == "film" and saved and saved.get("plan"):
            director = self.director_factory()
            sig = stage_binding({"stageSignature": director.export_signature()}, director.stages.revision)
            next_exports.insert(0, self.future("director", saved["plan"]["title"], saved["revision"], sig, saved.get("export")))
        return [*ready.values(), *next_exports]

    @staticmethod
    def future(kind, name, revision, signature, exp):
        return {"key": f"next:{kind}:{revision}", "kind": kind, "name": name, "revision": revision,
                "signature": signature, "seenExport": (exp or {}).get("id"), "future": True}

    def choose(self, value, *, ready_only=False):
        if not isinstance(value, dict):
            raise WorkspaceError("Choose a video or a saved cut.", "social_source")
        item = next((r for r in self.catalog(ready_only=ready_only) if r["key"] == value.get("key")), None)
        if not item or item.get("signature") != value.get("signature"):
            raise WorkspaceError("The selected video or production settings changed. Reload publishing.", "social_stale", 409)
        if item["future"]:
            if value.get("seenExport") != item["seenExport"]:
                raise WorkspaceError("The latest export changed. Reload publishing and choose the cut again.", "social_stale", 409)
            return item
        path = source_file(self.store, item["url"])
        digest = content_hash(path)
        if item.get("sha256") and item["sha256"] != digest:
            raise WorkspaceError("This video has changed on disk.", "social_digest", 409)
        return item | {"sha256": digest, "bytes": path.stat().st_size}

    @staticmethod
    def latest(con, kind):
        if kind == "edit":
            return FilmFiles.current_export(con), None
        if table(con, "social_director_exports"):
            row = con.execute("SELECT source FROM social_director_exports ORDER BY rowid DESC LIMIT 1").fetchone()
            if row:
                src = json.loads(row[0])
                sig, _, stage = src["signature"].partition("/")
                receipt = {"id": src["key"].split(":")[1], "stageSignature": sig, **src}
                return receipt, stage
        return None


def video_info(renderer, path):
    data = renderer.inspect(path, path.parent)
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video" and
                  not s.get("disposition", {}).get("attached_pic")), None)
    if video is None:
        raise WorkspaceError("The file has no video track.", "social_video")
    width, height = video["width"], video["height"]
    if any(abs(round(s.get("rotation", 0))) % 180 == 90 for s in video.get("side_data_list", [])):
        width, height = height, width
    if min(width, height) < 1 or width * height > 16_777_216:
        raise WorkspaceError("The video dimensions exceed the local decoder limit.", "social_video")
    container = data.get("format") or {}
    seconds = max(filter(None, (duration(video, container), duration({}, container))), default=None)
    try:
        fps = float(Fraction(video["avg_frame_rate"]))
    except (ValueError, ZeroDivisionError, KeyError):
        fps = 0
    if not seconds or fps <= 0:
        raise WorkspaceError("The video duration or frame rate could not be read.", "social_video")
    audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
    compatible = path.suffix.lower() == ".mp4" and video["codec_name"] == "h264" and audio.get("codec_name") in (None, "aac")
    return {"durationSeconds": float(seconds), "width": width, "height": height, "fps": fps}, compatible


def encoding(info, provider, compatible, size):
    width, height, fps = info["width"], info["height"], info["fps"]
    scale = 1.0
    if provider == "tiktok":
        scale = min(max(1.0, 360 / min(width,height)), 4096 / max(width,height))
    elif provider == "instagram":
        scale = min(1.0, 1920 / width)
    sw, sh = max(2, round(width*scale/2)*2), max(2, round(height*scale/2)*2)
    tw, th = (max(360,sw),max(360,sh)) if provider=="tiktok" else (sw,sh)
    filters = []
    if (sw, sh) != (width, height):
        filters.append(f"scale={sw}:{sh}")
    if (sw, sh) != (tw, th):
        filters.append(f"pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2")
    if provider in ("instagram","tiktok") and not 23 <= fps <= 60:
        filters.append("fps=24" if fps<23 else "fps=60")
    if compatible and not filters and provider != "instagram":
        return None
    if compatible and not filters and provider == "instagram" and size < 290_000_000:
        return ["-c:v","copy","-c:a","aac","-ac","2","-ar","48000","-b:a","128k"]
    options = ["-vf", ",".join(filters or ["null"]), "-c:v","libx264","-pix_fmt","yuv420p","-preset","veryfast"]
    if provider == "instagram":
        budget = min(18000, math.floor(285_000_000*8/1000/info["durationSeconds"]) - 160)
        if budget < 100:
            raise WorkspaceError("The video exceeds the Instagram Reel file budget.", "social_video")
        options.extend(["-b:v",f"{budget}k","-maxrate",f"{budget}k","-bufsize",f"{budget*2}k"])
    else:
        options.extend(["-crf","18"])
    return options + ["-c:a","aac","-ac","2","-ar","48000","-b:a","128k"]


class UploadMedia:
    """Pin the exact H.264 file before the provider receives the first byte."""
    def __init__(self, renderer):
        self.renderer = renderer
        self.hashes = {}

    def digest(self, path):
        st = path.stat()
        stamp = (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
        hit = self.hashes.get(path)
        if not hit or hit[0] != stamp or time.time_ns() - st.st_mtime_ns < 2_000_000_000:
            if len(self.hashes) >= 256:
                self.hashes.clear()
            self.hashes[path] = (stamp, content_hash(path))
        return self.hashes[path][1]

    def prepare(self, store, source, folder, existing=None, *, provider):
        original = source_file(store, source["url"])
        if self.digest(original) != source["sha256"]:
            raise WorkspaceError("The approved video changed on disk.", "social_digest", 409)
        local = folder / "upload.mp4"
        if existing:
            path = local if existing["converted"] else original
            if path.resolve() != path.absolute() or not path.is_file() or self.digest(path) != existing["sha256"]:
                raise WorkspaceError("The approved upload file changed on disk.", "social_digest", 409)
            return path, existing
        info, compatible = video_info(self.renderer, original)
        options = encoding(info, provider, compatible, original.stat().st_size)
        if options:
            tmp = folder / (uuid4().hex + ".mp4")
            try:
                run([self.renderer.encoder, "-nostdin", "-loglevel", "error", *self.renderer.input_options(original),
                     "-i", original, "-map", "0:V:0", "-map", "0:a:0?", "-sn", "-dn", "-map_metadata", "-1",
                     *options, "-movflags", "+faststart", "-use_editlist","0",
                     tmp], folder, max(300, min(14400, int(info["durationSeconds"] * 6))), "Could not prepare the upload MP4.")
                tmp.replace(local)
            finally:
                tmp.unlink(missing_ok=True)
            info, _ = video_info(self.renderer, local)
        path = local if options else original
        return path, {**info, "converted": bool(options), "sha256": self.digest(path)}

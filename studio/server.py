"""Local HTTP entry point for the Studio workbench."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import traceback

# The portable Python bundled with ComfyUI uses an isolated search path.
sys.path.insert(0,str(Path(__file__).resolve().parent))
import bridges
import effects
from animation_glb import parse_glb, split_animation
from animation_library import AnimationLibrary, normalize_rig
from unreal_game import export_game
from animation_sources import MAX_UPLOAD, parse_upload
from director import Director, DirectorLane
from director_engine import LtxDirector, OllamaStoryPlanner
from director_media import DirectorMedia
from director_storage import DirectorFiles
from stage_pipeline import StagePipeline
from stage_routes import get_stage, post_stage
from engine_catalog import collect_engines
from film_core import FilmService, film_error, identifier
from film_ffmpeg import FFmpegFilm
from film_storage import FilmFiles
from hub_sdk import HubSDK
from hub_videos import HubVideos
from mesh_input import fit_options, receive_glb
from motion import generate_motion
from phone_routes import PhoneDownloads
from telegram_setup import TelegramSetup
from sequence_store import SequenceStore
from sequence_generation import SequenceGeneration
from workflow_media import LocalLibrary
from workflow_setup import StudioSetup
from project_core import MediaService, ProjectService, WorkspaceError
from project_storage import LocalWorkspaces, ProjectMedia
from social_accounts import SocialAccounts
from social_accounts_routes import get_accounts, post_accounts
from social_accounts_vault import protect_bytes, unprotect_bytes
from social_dispatch import Dispatch
from social_providers import account_policy, step as publish_step, ProviderError
from social_publishing import Publishing
from social_reviews import Reviews
from social_sources import SocialVideos, source_file, video_info
from rigs import export_rig, validate_rig
from store import Conflict, Store, new_id
from video_requests import MAX_FIRST_FRAME_BYTES, VideoOptions

WEB = Path(__file__).with_name("web").resolve()
PORT = int(os.environ.get("STUDIO_PORT", "8190"))
APP = "local-creative-studio"
MEDIA = re.compile(r"/media/([a-f0-9]{32})/([\w.-]+)")
PROJECT_PATH = re.compile(r"/p/([a-f0-9]{32})(/.*)")
MEDIA_METADATA = re.compile(r"/api/project-assets/([a-f0-9]{32})/metadata")
MEDIA_LINK_KEYS = {"preview", "url", "modelUrl", "model", "blend", "path", "subtitleUrl", "receiptUrl"}
FILE_TYPES = {".png",".jpg",".jpeg",".webp",".mp4",".webm",".blend",".glb",".zip",".json",".mp3",".wav",".srt",".safetensors"}
STAGE_ACTIONS = {1:{"image","refine"}, 2:{"image","refine"}, 3:{"image","refine"},
                 4:{"effect"}, 5:{"animation"}, 6:{"image","refine","scene"},
                 7:set(), 8:{"game"}, 9:{"video"}}
WORK = Lock()
CONTENT_POLICY = ("default-src 'self'; style-src 'self' 'unsafe-inline'; "
                  "script-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
                  "worker-src 'self' blob:; connect-src 'self' blob:; frame-ancestors 'self'; "
                  "object-src 'none'; base-uri 'none'; form-action 'self'")


def string(payload, key, max_length=100, required=True):
    value = payload.get(key)
    if type(value) is not str or len(value) > max_length or (required and not value.strip()):
        raise ValueError("Перевірте назву або опис.")
    return value.strip()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def start_response(self, status, content_type, length, cache="no-store"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", CONTENT_POLICY)
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")

    def output(self, payload, status=200):
        prefix = getattr(self, "scope_prefix", "")
        if prefix:
            payload = self.scope_media(payload, prefix)
        body = json.dumps(payload, ensure_ascii=False).encode("utf8")
        self.start_response(status, "application/json; charset=utf-8", len(body))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    @classmethod
    def scope_media(cls, value, prefix):
        if isinstance(value, dict):
            return {key: prefix + item if key in MEDIA_LINK_KEYS and isinstance(item, str) and MEDIA.fullmatch(item)
                    else cls.scope_media(item, prefix) for key, item in value.items()}
        if isinstance(value, list):
            return [cls.scope_media(item, prefix) for item in value]
        return value

    def file(self, path, cache):
        size = path.stat().st_size
        first, last = 0, size-1
        request_range = self.headers_received.get("Range")
        if request_range:
            match = re.fullmatch(r"bytes=(\d+)-(\d*)", request_range)
            if match:
                first = int(match[1])
                last = min(last,int(match[2])) if match[2] else last
            if first > last:
                return self.output({"error":"Некоректний діапазон."}, 416)
        suffix = path.suffix
        kind = {".mjs":"text/javascript", ".js":"text/javascript", ".srt":"text/plain", ".wav":"audio/wav",
                ".mp3":"audio/mpeg", ".glb":"model/gltf-binary"}.get(suffix, mimetypes.guess_type(path)[0] or "application/octet-stream")
        if kind.startswith("text/"):
            kind += "; charset=utf-8"
        partial = (first,last) != (0,size-1)
        self.start_response(206 if partial else 200, kind, last-first+1, cache)
        self.send_header("Accept-Ranges", "bytes")
        if partial:
            self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with path.open("rb") as stream:
            stream.seek(first)
            remaining = last-first+1
            while remaining:
                data = stream.read(min(remaining, 1<<20))
                if not data:
                    break
                self.wfile.write(data)
                remaining -= len(data)

    def safe(self):
        hosts = {f"localhost:{PORT}", f"127.0.0.1:{PORT}"}
        host = self.headers_received.get_all("Host", [])
        if len(host) != 1 or host[0] not in hosts:
            raise PermissionError("Студія доступна лише на цьому комп’ютері.")
        origin = self.headers_received.get_all("Origin", [])
        if origin and origin != [f"http://{host[0]}"]:
            raise PermissionError("Запит з іншої сторінки відхилено.")

    def body_length(self):
        lengths = self.headers_received.get_all("Content-Length", [])
        if (len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,12}", lengths[0]) or
                self.headers_received.get("Transfer-Encoding") is not None):
            raise WorkspaceError("The request body length is invalid.", "invalid_length")
        return int(lengths[0])

    def media_file(self, path):
        match = MEDIA.fullmatch(path or "")
        if not match or Path(match[2]).suffix.lower() not in FILE_TYPES:
            return None
        file = self.store.media.joinpath(*match.groups())
        if file.resolve().is_relative_to(self.store.media.resolve()) and file.is_file():
            return file
        return None

    def film(self):
        if self.project.kind != "film":
            raise film_error("Open a Film project to use the editor.", "film_project_required", 404)
        return FilmService(FilmFiles(self.store, self.media_file, self.server.film_renderer))

    def director(self):
        if self.project.kind != "film":
            raise film_error("Open a Film project to use the Director.", "film_project_required", 404)
        repo = DirectorFiles(self.store)
        pipeline = StagePipeline(self.project.id, repo)
        from film_profiles import bind_engine
        from film_planner_models import project_planner
        return Director(self.project.id, repo, bind_engine(self.server.director_engine, repo, pipeline),
                        self.server.director_media, project_planner(self.server.director_planner, pipeline),
                        self.server.director_lane, pipeline)

    def sequence_permission(self):
        if (self.command != "POST" or self.headers_received.get_all("Origin", []) !=
                ["http://" + self.headers_received["Host"]] or getattr(self.server, "recovery", False)):
            raise PermissionError("Open Studio on this computer.")

    def read(self, path, query):
        if path.startswith("/api/sequence/audio/"):
            source = SequenceStore(self.project.id, self.store.root)
            return self.file(source.audio_path(path.removeprefix("/api/sequence/audio/")), "private,no-store")
        store = self.store
        if path == "/api/workflows":
            return self.output(LocalLibrary(self.project, store, self.server.film_renderer).catalog())
        if path == "/api/h3":
            from h3_routes import handle
            return self.output(handle(self))
        if path == "/api/health":
            return self.output({"app":APP})
        if path == "/api/state":
            return self.output({"stages":store.state(), "tools":bridges.tools_status()})
        if path == "/api/engines":
            return self.output(collect_engines())
        if path == "/api/projects":
            return self.output({"schema": 1, "projects": self.server.projects.list()})
        if path == "/api/project":
            return self.output({"project": self.project.dto(), "unrealGameExport": self.project.kind == "game"})
        if path == "/api/social/accounts" or path.startswith("/api/social/accounts/"):
            return self.output(get_accounts(SimpleNamespace(scope=self.project.id), path.removeprefix("/api/social/accounts")))
        if path == "/api/publishing":
            return self.output(self.publishing().read() | {"reviews": self.server.reviews.history(self.project.id)})
        if path == "/api/publishing/jobs":
            return self.output({"jobs": self.publishing().queue.history(),
                                "reviews": self.server.reviews.history(self.project.id)})
        if path == "/api/project-assets":
            return self.output({"assets": self.imported_media.list()})
        if path == "/api/film":
            return self.output(self.film().read())
        if path == "/api/film/sources":
            return self.output({"sources": self.film().sources()})
        if path == "/api/director":
            return self.output(self.director().read())
        if path == "/api/stages" or path.startswith("/api/stages/"):
            return self.output(get_stage(self.director(), path.removeprefix("/api/stages")))
        if path == "/api/director/take":
            uid = identifier(parse_qs(query).get("take", [""])[0], "Invalid take or shot ID.")
            return self.output({"take": self.director().repo.take(uid)})
        if path == "/api/director/takes":
            args = parse_qs(query, keep_blank_values=True)
            if len(args.get("shot", [])) != 1 or len(args.get("before", [])) > 1:
                raise film_error("Expected one shot ID and at most one cursor.")
            uid = identifier(args["shot"][0], "Invalid shot ID.")
            before = identifier(args["before"][0], "Invalid take cursor.") if "before" in args else None
            takes, next_before = self.director().repo.take_page(uid, before)
            page = {"takes": takes}
            if next_before:
                page["nextBefore"] = next_before
            return self.output(page)
        if path == "/api/director/reviews":
            uid = identifier(parse_qs(query).get("take", [""])[0], "Invalid take ID.")
            return self.output({"reviews": self.director().repo.review_history(uid)})
        if path == "/api/hub":
            return self.output(self.server.hub.status())
        if path == "/api/animations":
            return self.output(self.animations.list())
        if path == "/api/animation":
            args = parse_qs(query)
            return self.output(self.animations.read(args.get("asset",[""])[0],
                                                   args.get("version",[None])[0]))
        if path in {"/api/rigs","/api/effects"}:
            return self.output({"assets":store.list_resources(path.rsplit("/",1)[1][:-1])})
        if path in {"/api/rig","/api/effect"}:
            category = path.rsplit("/",1)[1]
            args = parse_qs(query)
            asset = args.get("asset",[""])[0]
            version = args.get("version",[None])[0]
            v = store.read_version(asset, version)
            if v["kind"] != category:
                raise ValueError("Версія має інший тип ресурсу.")
            result = {category:v[category], "version":v["id"]}
            if category == "rig":
                result.update(binding=v.get("binding"), hasMesh=bool(v.get("meshSource")))
            return self.output(result)
        if path.startswith("/media/"):
            file = self.media_file(path)
            if file:
                return self.file(file, "private,max-age=86400")
        elif not path.startswith("/api/"):
            file = WEB / ("index.html" if path == "/" else path.lstrip("/"))
            if file.resolve().is_relative_to(WEB) and file.is_file():
                return self.file(file, "no-cache")
        return self.output({"error":"Файл не знайдено."}, 404)

    def make_version(self, p):
        store = self.store
        action = string(p,"action")
        aid = string(p,"asset")
        expected = p.get("expected")
        prompt = string(p,"prompt",8000,action not in {"effect","animation","scene","game"})
        with store.connection() as con:
            asset = store.checked(con, aid, expected)
        if asset["category"] != "asset" or action not in STAGE_ACTIONS[asset["stage"]] | {"chat","note"}:
            raise ValueError("Ця дія не доступна для вибраного об’єкта.")
        source = reference = None
        if action == "video":
            video = VideoOptions.parse(p.get("video", {}))
            if video.first_frame:
                source = self.imported_media.require_png(video.first_frame.asset, video.first_frame.revision,
                                                          MAX_FIRST_FRAME_BYTES)
                reference = self.media_file(source["url"])
                if reference is None:
                    raise WorkspaceError("First frame file not found.", "video_first_frame", 404)
        elif "video" in p:
            raise WorkspaceError("Video settings require the video action.", "video_options")
        vid = new_id()
        folder = store.media / vid
        if action == "note":
            store.save(aid, expected, vid, prompt, {"kind":"note","source":"Нотатка"})
            return vid
        if not WORK.acquire(blocking=False):
            raise Conflict("Студія вже виконує задачу. Спробуйте після її завершення.")
        try:
            folder.mkdir()
            if action in {"animation","effect"}:
                data = generate_motion(action, prompt, folder)
            elif action == "refine":
                previous = store.read_version(aid, expected)
                reference = self.media_file(previous.get("preview"))
                if previous["kind"] != "image" or not reference:
                    raise ValueError("Для редагування потрібно вибрати зображення.")
                data = bridges.generate(action, prompt, folder, reference=reference)
            elif action == "video":
                data = bridges.generate(action, prompt, folder, reference=reference, video_preset=video.preset,
                                        reference_sha256=source["sha256"] if source else None)
                if source:
                    data["meta"]["firstFrame"] = {key: source[key] for key in ("id", "revision", "sha256")}
            elif action == "game":
                data = bridges.make_game(folder, store.current_effects())
            else:
                data = bridges.generate(action, prompt, folder)
            if action == "scene" and (folder / "Bridge.glb").is_file():
                data["modelUrl"] = "Bridge.glb"
            for key in ("preview","url","modelUrl"):
                name = data.get(key)
                if name:
                    if Path(name).name != name or not (folder / name).is_file():
                        raise RuntimeError("Результат роботи не знайдено.")
                    data[key] = f"/media/{vid}/{name}"
            store.save(aid, expected, vid, prompt, data)
            return vid
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        finally:
            WORK.release()

    def publishing(self):
        return Publishing(self.project, self.store, SocialVideos(self.project, self.store, self.director),
                          SocialAccounts(self.project.id), self.server.publishing_worker, account_policy,
                          lambda src: video_info(self.server.film_renderer, source_file(self.store, src["url"]))[0])

    def write(self, path, p):
        if path == "/api/sequence":
            self.sequence_permission()
            if p.get("projectId") != self.project.id:
                raise WorkspaceError("Open the correct project.", "invalid_scope", 404)
            sequence = SequenceStore(self.project.id, self.store.root)
            if p.get("action") in ("capabilities", "generate"):
                return self.output(self.server.sequence_generation.handle(p, self.project.id, sequence.assets))
            return self.output(sequence.handle(p))
        store = self.store
        if path in {"/api/studio-setup", "/api/telegram-setup", "/api/workflows", "/api/studio-news"}:
            if (self.command != "POST" or self.headers_received.get_all("Origin", []) !=
                    ["http://" + self.headers_received["Host"]] or getattr(self.server, "recovery", False)):
                raise PermissionError("Open Studio on this computer.")
            if path == "/api/workflows":
                return self.output(LocalLibrary(self.project, store, self.server.film_renderer).handle(p))
            if self.scope_prefix or self.path != path:
                raise WorkspaceError("Open Studio home.", "invalid_scope", 404)
            if path == "/api/telegram-setup":
                return self.output(self.server.telegram_setup.handle(self, p))
            if path == "/api/studio-news":
                from studio_news import handle
                return self.output(handle(self.server.workspaces.root, p))
            return self.output(self.server.studio_setup.handle(p))
        if path == "/api/h3":
            from h3_routes import handle
            return self.output(handle(self, p))
        if path.startswith("/api/hub-videos/"):
            return self.output(self.server.hub_videos.handle(self, path.removeprefix("/api/hub-videos/"), p))
        if path.startswith("/api/phone/"):
            return self.output(self.server.phone.handle(self, path.removeprefix("/api/phone/"), p))
        if path == "/api/social/accounts" or path.startswith("/api/social/accounts/"):
            return self.output(post_accounts(SimpleNamespace(scope=self.project.id), path.removeprefix("/api/social/accounts"), p))
        if path.startswith("/api/publishing/"):
            action = path.removeprefix("/api/publishing")
            if action in ("/review", "/review-cancel"):
                if getattr(self.server, "recovery", False) or p.get("projectId") != self.project.id:
                    raise WorkspaceError("Open the selected project in Studio.", "review_scope", 409)
                if action == "/review":
                    self.server.reviews.request(self.publishing(), p)
                else:
                    self.server.reviews.cancel(self.project.id, p.get("id"))
                return self.output({"reviews": self.server.reviews.history(self.project.id)})
            return self.output(self.publishing().write(action, p), 202 if action == "/submit" else 200)
        if path.startswith("/api/stages/"):
            tail = path.removeprefix("/api/stages")
            if tail in {"/save", "/language", "/apply-translation", "/graph/save", "/graph/select",
                        "/music-graph/save", "/music-graph/select"}:
                with self.server.director_lane.lock:
                    return self.output(post_stage(self.director(), tail, p))
            return self.output(post_stage(self.director(), tail, p))
        if path == "/api/projects":
            return self.output({"project": self.server.projects.create(p)}, 201)
        if path == "/api/film":
            return self.output(self.film().save(p))
        if path == "/api/film/export":
            return self.output({"export": self.film().export(p)})
        if path == "/api/director" or path.startswith("/api/director/"):
            director = self.director()
            rest = path.removeprefix("/api/director")
            if rest == "/generate-take":
                if "takeWorkflow" not in p:
                    raise film_error("Choose a workflow for this take.", "action_missing", 422)
                rest = "/generate"
            if rest == "":
                return self.output(director.save(p))
            if rest == "/script":
                return self.output(director.stages.parse(director, p))
            if rest in {"/generate", "/export", "/retry-rejected"}:
                with self.server.director_lane.lock:
                    director = self.director()
                    mode = {"/generate": "render", "/export": "export", "/retry-rejected": "retry-rejected"}[rest]
                    if "takeWorkflow" in p:
                        from film_action_engine import select_engine
                        select_engine(director, p, mode)
                    return self.output(director.start(p, mode), 202)
            if rest == "/review-mode":
                return self.output(director.review_mode(p))
            if rest == "/review":
                return self.output(director.review_take(p))
            if rest == "/pause":
                return self.output(director.pause(p))
            if rest == "/select":
                return self.output(director.select(p))
            if rest == "/accept":
                return self.output(director.accept(p))
            if rest == "/frame":
                return self.output(director.capture(p), 201)
            return self.output({"error":"Director action not found."}, 404)
        metadata = MEDIA_METADATA.fullmatch(path)
        if metadata:
            return self.output({"asset":self.imported_media.edit(metadata[1], p)})
        if path == "/api/animations":
            return self.output(self.animations.save(p.get("clip")))
        if path == "/api/animation":
            return self.output(self.animations.save(p.get("clip"),string(p,"asset"),p.get("expected")))
        if path == "/api/animation-export":
            return self.output(self.animations.export(string(p,"asset"),string(p,"version"),string(p,"format")))
        if path == "/api/unreal-game":
            if self.project.kind != "game":
                raise WorkspaceError("unreal_game_required", "wrong_project", 400)
            if not WORK.acquire(blocking=False):
                raise Conflict("unreal_busy")
            try:
                result = export_game(self.project.id, self.animations, p)
            finally:
                WORK.release()
            return self.output(result)
        if path == "/api/animation-rig":
            version = store.read_version(string(p,"asset"),p.get("version"))
            if version["kind"]!="rig":
                raise ValueError("Виберіть скелет Студії.")
            if not WORK.acquire(blocking=False):
                raise Conflict("Студія вже виконує задачу.")
            try:
                model = self.media_file((version.get("binding") or {}).get("model"))
                if not model:
                    directory = store.media / version["id"]
                    export_rig(version["rig"],directory)
                    model = directory/"rig.glb"
                doc,binary = parse_glb(model.read_bytes())
                name = version["rig"]["name"]
                rig,clips,rest,warnings = split_animation(doc,binary,name)
                if not version.get("binding"):
                    warnings.append("Скелет додано з кольоровим каркасом. Для деформації власного персонажа спершу прив’яжіть сітку.")
                result = self.animations.register(normalize_rig(rig,name),clips,rest,
                                                         "Скелет Студії",warnings=warnings)
            finally:
                WORK.release()
            return self.output(result)
        if path == "/api/assets":
            return self.output({"ok":True,"asset":store.create(p.get("stage"),string(p,"name"))})
        if path == "/api/versions":
            return self.output({"ok":True,"version":self.make_version(p)})
        if path in {"/api/approve","/api/restore"}:
            v = store.history_action(path.rsplit("/",1)[1],string(p,"asset"),p.get("expected"),string(p,"version"))
            return self.output({"ok":True,"version":v})
        if path == "/api/play":
            v = store.read_version(string(p,"asset"),string(p,"version"))
            project = self.media_file(v.get("url"))
            if v["kind"] != "game" or not project or project.name != "BridgeGame.zip":
                raise ValueError("Проєкт гри не знайдено.")
            bridges.launch_game(project, store.current_effects())
            return self.output({"ok":True})
        if path in {"/api/rigs","/api/rig","/api/effects","/api/effect"}:
            plural = path.endswith("s")
            category = path.rsplit("/",1)[1].removesuffix("s")
            data = p.get(category)
            if category == "rig":
                validate_rig(data)
            else:
                data = effects.validate_effect(data)
            if plural:
                aid,version = store.create_resource(category,2 if category == "rig" else 4,string(p,"name"),data)
            else:
                aid = string(p,"asset")
                expected = p.get("expected")
                artifact = None
                if category == "rig" and expected:
                    base = store.read_version(aid,expected)
                    if base.get("meshSource"):
                        artifact = {"meshSource":base["meshSource"]}
                        if base.get("binding") and base["rig"] == data:
                            artifact["binding"] = base["binding"]
                version = store.save_resource(category,aid,expected,data,artifact=artifact)
            result = {"ok":True,"asset":aid,"version":version}
            if category == "rig":
                saved = store.read_version(aid,version)
                result.update(binding=saved.get("binding"), hasMesh=bool(saved.get("meshSource")))
            return self.output(result)
        if path == "/api/effect-export":
            v = store.read_version(string(p,"asset"),string(p,"version"))
            if v["kind"] != "effect":
                raise ValueError("Виберіть версію ефекту.")
            if not WORK.acquire(blocking=False):
                raise Conflict("Студія вже виконує задачу.")
            try:
                directory = store.media / v["id"]
                result = effects.export_effect(v["effect"],directory)
            finally:
                WORK.release()
            return self.output({"ok":True, "url":f"/media/{v['id']}/{result['url']}"})
        if path == "/api/rig-export":
            aid, ver = string(p,"asset"), string(p,"version")
            v = store.read_version(aid,ver)
            if v["kind"] != "rig":
                raise ValueError("Виберіть версію скелета для експорту.")
            if v.get("binding"):
                binding = v["binding"]
                return self.output({"ok":True,"url":binding["model"],"blend":binding["blend"]})
            if not WORK.acquire(blocking=False):
                raise Conflict("Студія вже виконує задачу. Спробуйте після її завершення.")
            try:
                directory = store.media / v["id"]
                export_rig(v["rig"], directory)
            finally:
                WORK.release()
            return self.output({"ok":True,"url":f"/media/{v['id']}/rig.glb",
                                "blend":f"/media/{v['id']}/rig.blend"})
        return self.output({"error":"Дію не знайдено."}, 404)

    def bind_mesh(self, query):
        store = self.store
        args = parse_qs(query)
        aid = args.get("asset",[""])[0]
        expected = args.get("version",[""])[0]
        source = args.get("source",["upload"])[0]
        if source not in {"demo","upload","previous"}:
            raise ValueError("Виберіть джерело сітки.")
        with store.connection() as con:
            store.checked(con, aid, expected)
        v = store.read_version(aid,expected)
        if v["kind"] != "rig":
            raise ValueError("Виберіть скелет.")
        if not WORK.acquire(blocking=False):
            raise Conflict("Студія вже виконує задачу.")
        vid = new_id()
        folder = store.media / vid
        try:
            folder.mkdir()
            options = fit_options(args)
            options["source"] = "demo" if source == "demo" else "input.glb"
            mesh = None
            if source == "upload":
                if self.headers_received.get_content_type() != "model/gltf-binary":
                    raise ValueError("Додайте файл .glb.")
                mesh = folder / "original.glb"
                size = int(self.headers_received.get("Content-Length","0"))
                receive_glb(self.rfile,size,mesh)
                mesh_source = {"type":"upload","path":f"/media/{vid}/original.glb"}
            elif source == "previous":
                mesh_source = v.get("meshSource")
                if not mesh_source:
                    raise ValueError("Для цієї версії ще немає сітки.")
                if mesh_source["type"] == "demo":
                    options["source"] = "demo"
                else:
                    mesh = self.media_file(mesh_source["path"])
                    if not mesh:
                        raise ValueError("Файл вихідної сітки не знайдено.")
            else:
                mesh_source = {"type":"demo"}
            report = export_rig(v["rig"],folder,skin=options,mesh=mesh)
            binding = {"model":f"/media/{vid}/rig.glb","blend":f"/media/{vid}/rig.blend",
                       "report":report,"fit":options}
            store.save_resource("rig",aid,expected,v["rig"],vid=vid,
                                artifact={"binding":binding,"meshSource":mesh_source})
        except Exception:
            shutil.rmtree(folder,ignore_errors=True)
            raise
        finally:
            WORK.release()
        return self.output({"ok":True,"asset":aid,"version":vid,"binding":binding})

    def handle_request(self):
        try:
            self.safe()
            target = urlsplit(self.path)
            if target.scheme or target.netloc or not target.path.startswith("/"):
                raise WorkspaceError("The request path is invalid.", "invalid_path")
            route = target.path
            project_id = None
            if route.startswith("/p/"):
                scope = PROJECT_PATH.fullmatch(route)
                if not scope:
                    raise WorkspaceError("Project not found.", "project_not_found", 404)
                project_id, route = scope.groups()
            self.project, self.store = self.server.workspaces.open(project_id)
            if project_id and route in {"/api/projects", "/projects.html"}:
                raise WorkspaceError("Open the project list from Studio home.", "invalid_scope", 404)
            self.scope_prefix = self.project.prefix
            self.animations = AnimationLibrary(self.store)
            self.imported_media = MediaService(ProjectMedia(self.store))
            if self.command == "POST":
                size = self.body_length()
                if route == "/api/sequence/import":
                    self.sequence_permission()
                    if (self.headers_received.get_all("X-Project-Id", []) != [self.project.id] or
                            self.headers_received.get_content_type() != "audio/wav" or
                            not 1 <= size <= 128 * 1024 * 1024):
                        raise WorkspaceError("Choose PCM WAV audio up to 128 MiB.", "invalid_audio")
                    data = self.rfile.read(size)
                    if len(data) != size:
                        raise WorkspaceError("Incomplete audio file.", "incomplete_audio")
                    source = SequenceStore(self.project.id, self.store.root)
                    return self.output(source.import_audio(data), 201)
                if route == "/api/phone/files":
                    return self.output(self.server.phone.files(self, size))
                if route == "/api/project-assets":
                    if self.headers_received.get_content_type() != "application/octet-stream":
                        raise WorkspaceError("Send the selected media as application/octet-stream.", "upload_type")
                    name = parse_qs(target.query).get("name", [""])[0]
                    asset = self.imported_media.import_file(self.rfile, size, name)
                    return self.output({"asset": asset}, 201)
                if route == "/api/rig-mesh":
                    return self.bind_mesh(target.query)
                if route == "/api/animation-import":
                    if not 1 <= size <= MAX_UPLOAD:
                        raise ValueError("Імпорт підтримує до 128 МБ разом із супутніми файлами.")
                    if not WORK.acquire(blocking=False):
                        raise Conflict("Студія вже виконує задачу.")
                    try:
                        content = self.rfile.read(size)
                        if len(content)!=size:
                            raise ValueError("Передачу файлів перервано.")
                        primary,files,options = parse_upload(self.headers_received.get("Content-Type",""),content)
                        result = self.animations.import_files(primary,files,options)
                    finally:
                        WORK.release()
                    return self.output(result)
                if self.headers_received.get_content_type() != "application/json":
                    raise ValueError("Запит має бути в JSON.")
                maximum = 24_000_000 if route in {"/api/animation","/api/animations"} else 4_000_000
                if route in {"/api/telegram-setup", "/api/studio-setup", "/api/workflows", "/api/studio-news"}:
                    maximum = 2048
                if route == "/api/h3":
                    maximum = 8192
                if not 1 <= size <= maximum:
                    raise ValueError("Некоректний розмір запиту.")
                payload = json.loads(self.rfile.read(size))
                if not isinstance(payload,dict):
                    raise ValueError("Некоректний запит.")
                self.write(route,payload)
            else:
                self.read(route,target.query)
        except WorkspaceError as exc:
            self.output({"error":str(exc), "code":exc.code}, exc.status)
        except PermissionError as exc:
            self.output({"error":str(exc)},403)
        except Conflict as exc:
            self.output({"error":str(exc), "code":"revision_conflict"},409)
        except (ValueError, RuntimeError) as exc:
            self.output({"error":str(exc)},400)
        except TimeoutError:
            self.output({"error":"The local request timed out.", "code":"request_timeout"},408)
        except (ConnectionError, BrokenPipeError):
            pass
        except subprocess.SubprocessError:
            traceback.print_exc()
            self.output({"error":"Локальна програма не завершила роботу. Перевірте її журнал."},500)
        except Exception:
            traceback.print_exc()
            self.output({"error":"Не вдалося виконати дію. Перевірте журнал Студії."},500)

    def do_GET(self):
        self.headers_received = self.headers
        self.handle_request()

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        self.do_GET()


if __name__ == "__main__":
    os.environ.setdefault("STUDIO_EXAMPLES", str(Path(__file__).resolve().parents[2]))
    server = ThreadingHTTPServer(("127.0.0.1",PORT), Handler)
    legacy = Path(os.environ.get("STUDIO_DATA","C:/AI-Studio/Projects/Friends"))
    examples = os.environ["STUDIO_EXAMPLES"]
    root = os.environ.get("STUDIO_WORKSPACES", str(legacy / "workspaces"))
    server.workspaces = LocalWorkspaces(Store(legacy, examples), root, examples)
    server.projects = ProjectService(server.workspaces)
    server.phone = PhoneDownloads()
    server.sequence_generation = SequenceGeneration()
    server.telegram_setup = TelegramSetup()
    server.studio_setup = StudioSetup(server.workspaces.root)
    server.hub_videos = HubVideos()
    server.hub = HubSDK(os.environ.get("STUDIO_HUB_DEV_URL"))
    server.film_renderer = FFmpegFilm(bridges.executable("FFmpeg", "ffmpeg.exe") or shutil.which("ffmpeg"))
    server.director_engine = LtxDirector()
    server.director_media = DirectorMedia(server.film_renderer)
    server.director_planner = OllamaStoryPlanner()
    server.director_lane = DirectorLane()
    server.publishing_worker = Dispatch(server.workspaces, server.film_renderer, SocialAccounts,
                                        publish_step, ProviderError, protect_bytes, unprotect_bytes)
    server.publishing_worker.start()
    server.reviews = Reviews(server.workspaces, server.film_renderer, server.publishing_worker)
    if not getattr(server, "recovery", False):
        server.reviews.start()
        from news_schedule import start_daily
        start_daily(server.workspaces.root)
    print(f"Studio http://127.0.0.1:{PORT}",flush=True)
    server.serve_forever()

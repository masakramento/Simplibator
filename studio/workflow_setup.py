"""Local workspace onboarding and one-shot, user-reviewed PC recommendations."""
import json
from pathlib import Path
import secrets
import subprocess
import tempfile
import threading
import time

from project_core import WorkspaceError
import stage_advisor
import workstation_profile

# Public identifiers used for recommendations. Model output never supplies an action or URL.
OPTIONS = {
    "timeline": (), "music-video": (), "director-cut": ("ffmpeg",), "characters": (),
    "ltx-take": ("comfyui", "ltx25"), "h3-take": ("comfyui", "h3"),
    "training": ("ltx25",), "game": ("godot",), "effects": (), "animation": (),
    "assemble": ("ffmpeg",), "conform": ("ffmpeg",), "phone": ("ffmpeg",),
    "frame": ("ffmpeg",), "verify": ("ffmpeg",), "extract": ("ffmpeg",),
    "track": ("ffmpeg",), "excerpt": ("ffmpeg",), "sheet": ("ffmpeg",), "soundtrack": ("ffmpeg",),
    "voices": (), "music": (), "mix": ("ffmpeg",), "rig": (),
}
TOOLS = {"comfyui", "ffmpeg", "godot", "blender", "ollama", "unreal",
         "sd15", "ltx25", "h3", "qwen25", "ace-step-15-turbo"}


def proposal(snapshot, locale):
    hardware = snapshot["hardware"]

    def quantity(key, unit=1):
        value = hardware.get(key)
        return round(value / unit, 1) if type(value) is int and 0 <= value < 2**60 else None

    installed = sorted({item["id"] for item in snapshot["tools"] + snapshot["models"]
                        if item["id"] in TOOLS and item["present"] is True})
    options = [name for name, requirements in OPTIONS.items() if set(requirements) <= set(installed)]
    summary = {"CPU threads": quantity("cpuThreads"), "RAM GiB": quantity("ramBytes", 2**30),
               "VRAM GiB": quantity("vramBytes", 2**30), "free GiB": quantity("freeDiskBytes", 2**30),
               "GPU": hardware.get("gpu") if hardware.get("gpu") in ("NVIDIA", "Intel", "AMD") else None,
               "detected": installed, "workflows": options}
    message = ("Choose three useful starting workflows from this list for this PC. Provide one brief practical "
               "recommendation about game creation and local or hybrid video. File presence cannot guarantee "
               "performance. Avoid purchases, links, installation or shell instructions. No tools, browsing or "
               "file access. Answer in " + ("Ukrainian" if locale == "uk" else "English") + ".\n"
               + json.dumps(summary, separators=(",", ":")))
    from assistant_policy import guided
    return guided(message), options


def recommend(message, options):
    binary = stage_advisor.codex_cli()
    if not binary:
        raise WorkspaceError("Sign in to Codex with ChatGPT first.", "advice_unavailable", 503)
    schema = {"type": "object", "additionalProperties": False, "required": ["choices", "note"],
              "properties": {"choices": {"type": "array", "items": {"type": "string", "enum": options},
                                         "minItems": 3, "maxItems": 3}, "note": {"type": "string"}}}
    try:
        with tempfile.TemporaryDirectory(prefix="studio-pc-") as directory:
            work = Path(directory)
            spec, out = work / "schema.json", work / "answer.json"
            spec.write_text(json.dumps(schema), encoding="utf-8")
            cmd = stage_advisor.codex_command(binary, spec, out, work)
            result = subprocess.run(cmd, input=message.encode(), env=stage_advisor.cli_env(), cwd=work,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=100,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode or not out.is_file() or out.stat().st_size > 8192:
                raise ValueError()
            value = json.loads(out.read_text(encoding="utf-8-sig"))
            choices, note = value["choices"], value["note"]
            if (not isinstance(choices, list) or len(choices) != 3 or len(set(choices)) != 3
                    or any(key not in options for key in choices) or not isinstance(note, str)
                    or not 1 <= len(note.strip()) <= 1200):
                raise ValueError()
            return {"choices": choices, "note": note.strip()}
    except (OSError, ValueError, KeyError, TypeError, RecursionError, subprocess.SubprocessError):
        raise WorkspaceError("ChatGPT was unavailable. The local recommendations are still available.",
                             "advice_unavailable", 503) from None


def chatgpt_status(sign_in=False):
    binary = stage_advisor.codex_cli()
    if not binary:
        return {"available": False, "signedIn": False}
    try:
        with tempfile.TemporaryDirectory(prefix="studio-login-") as work:
            args = dict(cwd=work, env=stage_advisor.cli_env(), stdin=subprocess.DEVNULL,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if sign_in:
                subprocess.run([binary, "login"], **args, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=180, check=True)
            result = subprocess.run([binary, "login", "status"], **args, capture_output=True, timeout=8)
            return {"available": True, "signedIn": result.returncode == 0 and
                    b"chatgpt" in (result.stdout + result.stderr).lower()}
    except (OSError, subprocess.SubprocessError):
        return {"available": True, "signedIn": False}


class StudioSetup:
    def __init__(self, workspace):
        self.marker = Path(workspace) / ".studio-welcome-v1"
        self.pending = {}
        self.lock = threading.Lock()

    def handle(self, payload):
        action = payload.get("action")
        if payload.get("projectId") != "legacy":
            raise WorkspaceError("Open Studio home.", "invalid_scope")
        if action == "state":
            return {"complete": self.marker.is_file()}
        if action == "complete":
            try:
                self.marker.touch(exist_ok=False)
            except FileExistsError:
                pass
            return {"complete": True}
        if action == "configure":
            return workstation_profile.configure(payload.get("mode"))
        if action in ("profile", "refresh"):
            root = Path(__file__).parent
            return {**workstation_profile.profile(refresh=action == "refresh"), "extras": {
                "night": (root / "director_night_dispatch.py").is_file(),
                "delivery": (root / "film_owner_delivery.py").is_file()}}
        if action == "account":
            return chatgpt_status()
        if action == "login" and payload.get("approved") is True:
            if not stage_advisor.ADVISOR_LOCK.acquire(blocking=False):
                raise WorkspaceError("Sign-in is in progress.", "advice_busy", 409)
            try:
                status = chatgpt_status()
                return status if status["signedIn"] else chatgpt_status(True)
            finally:
                stage_advisor.ADVISOR_LOCK.release()
        if action == "preview":
            if not stage_advisor.codex_cli():
                return {"available": False}
            message, options = proposal(workstation_profile.profile(), payload.get("locale"))
            token = secrets.token_urlsafe(24)
            with self.lock:
                if len(self.pending) >= 16:
                    self.pending.pop(next(iter(self.pending)))
                self.pending[token] = time.monotonic() + 300, message, options
            return {"available": True, "message": message, "ticket": token}
        if action == "recommend" and payload.get("approved") is True and isinstance(payload.get("ticket"), str):
            with self.lock:
                pending = self.pending.pop(payload["ticket"], None)
            if not pending or pending[0] < time.monotonic():
                raise WorkspaceError("Review this PC summary again.", "advice_expired", 409)
            if not stage_advisor.ADVISOR_LOCK.acquire(blocking=False):
                raise WorkspaceError("An advisor is already working.", "advice_busy", 409)
            try:
                return recommend(*pending[1:])
            finally:
                stage_advisor.ADVISOR_LOCK.release()
        raise WorkspaceError("Unknown setup step.", "invalid_input")

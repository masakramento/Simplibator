"""On-demand inventory for the local Studio tool adapters.

The catalog checks known local services, files and native version commands.
It does not load models, queue jobs, accept install paths or look up new tools.
"""
import hashlib
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import stat
import subprocess

import bridges


# Placeholders replace only run-specific inputs in the existing recipe builders.
WORKFLOW_INPUTS = ("<prompt>", 0, "<output>")
WORKFLOW_FORMAT = "sha256:canonical-comfy-json-v1"
IMAGE_PROOF = {
    "workflowSha256": "d9759aa3052911e919c1c0c10cc9a674eee33c329a222fb3cdc82f967bba8883",
    "artifactSha256": "70d5c814c0bd31b742af00218b8212dca8eb1860b53ba3353c0f4213b11b9654",
    "seed": 194283132108510,
}
LTX_LOADERS = {
    "transformer": ("UNETLoader", "unet_name"),
    "encoder": ("CLIPLoader", "clip_name"),
    "video_vae": ("VAELoader", "vae_name"),
    "audio_vae": ("VAELoader", "vae_name"),
    "upscaler": ("LatentUpscaleModelLoader", "model_name"),
}


def canonical_digest(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _local_json(port, path, limit=512 * 1024):
    """Fixed IPv4 loopback, bounded response, no proxies or redirect handling."""
    connection = HTTPConnection("127.0.0.1", port, timeout=1.5)
    try:
        connection.request("GET", path, headers={"Accept": "application/json"})
        response = connection.getresponse()
        if response.status != 200 or response.headers.get_content_type() != "application/json":
            return None
        body = response.read(limit + 1)
        if len(body) > limit:
            return None
        data = json.loads(body)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, HTTPException, RecursionError):
        return None
    finally:
        connection.close()


def _label(value, limit=100):
    if isinstance(value, str) and 0 < len(value) <= limit and value.isprintable():
        return value
    return None


def _positive_int(value):
    return value if type(value) is int and value > 0 else None


def _lookup(data, *path):
    for key in path:
        data = data.get(key) if isinstance(data, dict) else None
    return data


def _file_bytes(path):
    try:
        info = path.stat()
        return info.st_size if stat.S_ISREG(info.st_mode) else None
    except OSError:
        return None


def _runtime(id, name, mode, found, version, **details):
    status = "responding" if version else "installed" if found else "not-detected"
    return {"id": id, "name": name, "mode": mode, "status": status, "version": version, **details}


def _version_banner(path, args):
    try:
        result = subprocess.run(
            [str(path), *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=2, encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return result.stdout if result.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _native(id, label, directory, executable, args, pattern):
    path = bridges.executable(directory, executable)
    if path:
        try:
            path = path.resolve(strict=True)
            install_dir = (bridges.ROOT / directory).resolve()
            if not path.is_relative_to(install_dir) or not path.is_file():
                path = None
        except (OSError, RuntimeError):
            path = None
    banner = _version_banner(path, args) if path else ""
    match = re.match(pattern, banner)
    version = _label(match[1]) if match else None
    details = {"x264Build": "--enable-libx264" in banner} if id == "ffmpeg" else {}
    return _runtime(id, label, "local-process", bool(path), version, **details)


def _comfy_runtime(stats):
    system = _lookup(stats, "system")
    devices = _lookup(stats, "devices")
    device = devices[0] if isinstance(devices, list) and devices else None
    installation = bridges.MODEL_DIR.parent / "main.py"
    return _runtime(
        "comfyui", "ComfyUI", "loopback", installation.is_file(),
        _label(_lookup(system, "comfyui_version")),
        torchVersion=_label(_lookup(system, "pytorch_version")),
        ramBytes=_positive_int(_lookup(system, "ram_total")),
        device=_label(_lookup(device, "name")),
        vramBytes=_positive_int(_lookup(device, "vram_total")),
    )


def _ollama_model(tags):
    models = _lookup(tags, "models")
    entries = models if isinstance(models, list) else []
    model = next((entry for entry in entries if _lookup(entry, "name") == bridges.LLM), None)
    digest = _label(_lookup(model, "digest"))
    return {
        "id": "qwen25", "name": bridges.LLM,
        "state": "listed" if model else "not-listed" if isinstance(models, list) else "unchecked",
        "digest": digest if digest and re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", digest) else None,
        "bytes": _positive_int(_lookup(model, "size")),
        "quantization": _label(_lookup(model, "details", "quantization_level")),
    }


def _sd_model():
    size = _file_bytes(bridges.MODEL_DIR / "checkpoints" / bridges.CHECKPOINT)
    return {
        "id": "sd15", "name": "Stable Diffusion 1.5", "file": bridges.CHECKPOINT,
        "state": "present" if size else "not-detected", "bytes": size,
        "integrity": "unchecked",
    }


def _ltx_model():
    manifest = bridges.LTX_MANIFEST
    staging = bridges.MODEL_DIR.parent / ".studio-ltx25-download"
    roles = []
    for role, files in manifest["roles"].items():
        candidates = []
        for relative in files:
            name = Path(relative).name
            expected, digest = manifest["files"][relative]
            size = _file_bytes(bridges.MODEL_DIR / relative)
            cache = staging / ".cache" / "huggingface" / "download" / relative
            staged = max(
                _file_bytes(staging / relative) or 0,
                _file_bytes(cache.with_name(f"{name}.{digest}.incomplete")) or 0,
            )
            state = "byte-count-matched" if size == expected else "unexpected-size" if size is not None else "missing"
            candidates.append({
                "file": name, "state": state, "bytes": size, "stagedBytes": staged,
                "expectedBytes": expected, "expectedSha256": digest,
            })
        selected = next((item["file"] for item in candidates if item["state"] == "byte-count-matched"), None)
        roles.append({"id": role, "selectedFile": selected, "candidates": candidates})
    return {
        "id": "ltx25", "name": "LTX 2.5", "repository": manifest["repo"],
        "revision": manifest["revision"], "manifestSha256": canonical_digest(manifest),
        "roles": roles, "integrity": "byte-count-only",
    }


def _workflow(id, graph):
    return {
        "id": id, "hashFormat": WORKFLOW_FORMAT, "sha256": canonical_digest(graph) if graph else None,
        "nodes": sorted({node["class_type"] for node in graph.values()}) if graph else [],
    }


def _advertised(catalog, loader, field, filename):
    spec = _lookup(catalog, loader, "input", "required", field)
    if not isinstance(spec, list) or not spec:
        return False
    if spec[0] == "COMBO" and len(spec) > 1:
        choices = _lookup(spec[1], "options")
    else:
        choices = spec[0]
    return isinstance(choices, list) and filename in choices


def _issue(code, items=()):
    return {"code": code, "items": list(items)}


def _comfy_issues(runtime, catalog, workflow, models):
    if runtime["status"] != "responding":
        return [_issue("runtime-unavailable", ("ComfyUI",))]
    if catalog is None:
        return [_issue("node-catalog-unavailable")]
    issues = []
    missing = [node for node in workflow["nodes"] if node not in catalog]
    if missing:
        issues.append(_issue("nodes-missing", missing))
    hidden = [filename for loader, field, filename in models if not _advertised(catalog, loader, field, filename)]
    if hidden:
        issues.append(_issue("models-not-listed", hidden))
    return issues


def _action(id, tool_ids, issues, *, workflow=None, input_kind=None, verification=None):
    unavailable_catalogs = {"node-catalog-unavailable", "model-list-unavailable"}
    if any(issue["code"] not in unavailable_catalogs for issue in issues):
        state = "blocked"
    else:
        state = "unchecked" if issues else "available"
    return {
        "id": id, "engines": tool_ids, "state": state, "issues": issues, "workflow": workflow,
        "input": input_kind, "verification": verification or {"status": "not-run"},
    }


def _image_action(id, runtime, catalog, model):
    edit = id == "refine"
    graph = bridges.image_graph(*WORKFLOW_INPUTS, reference="<reference>" if edit else None)
    workflow = _workflow("sd15-img2img-v1" if edit else "sd15-txt2img-v1", graph)
    issues = []
    if model["state"] != "present":
        issues.append(_issue("model-file-missing", (model["file"],)))
    loaders = [("CheckpointLoaderSimple", "ckpt_name", model["file"])] if not issues else []
    issues.extend(_comfy_issues(runtime, catalog, workflow, loaders))
    proof = None
    if not edit and workflow["sha256"] == IMAGE_PROOF["workflowSha256"]:
        proof = {"status": "verified-recipe", **IMAGE_PROOF}
    return _action(id, ["comfyui"], issues, workflow=workflow, input_kind="reference-png" if edit else None,
                   verification=proof)


def _video_action(runtime, catalog, model):
    missing_roles = [role["id"] for role in model["roles"] if not role["selectedFile"]]
    issues = [_issue("ltx-roles-missing", missing_roles)] if missing_roles else []
    graph = None
    if not missing_roles:
        try:
            graph = bridges.video_graph(*WORKFLOW_INPUTS)
        except RuntimeError:
            issues.append(_issue("workflow-unavailable"))
    workflow = _workflow("ltx25-txt2video-v1", graph)
    loaders = [(*LTX_LOADERS[role["id"]], role["selectedFile"])
               for role in model["roles"] if role["selectedFile"]]
    issues.extend(_comfy_issues(runtime, catalog, workflow, loaders))
    return _action("video", ["comfyui"], issues, workflow=workflow)


def _native_issues(*runtimes):
    missing = [runtime["name"] for runtime in runtimes if runtime["status"] != "responding"]
    return [_issue("runtime-unavailable", missing)] if missing else []


def collect_engines():
    """Return read-only local catalog DTO v1. Availability means prerequisites detected."""
    comfy = _comfy_runtime(_local_json(8188, "/system_stats"))
    nodes = _local_json(8188, "/object_info", limit=4 * 1024 * 1024) if comfy["version"] else None
    ollama_path = bridges.ROOT / "Ollama" / "ollama.exe"
    ollama = _runtime("ollama", "Ollama", "loopback", ollama_path.is_file(),
                      _label(_lookup(_local_json(11434, "/api/version"), "version")))
    chat_model = _ollama_model(_local_json(11434, "/api/tags") if ollama["version"] else None)
    blender = _native("blender", "Blender", "Blender", "blender.exe", ["--version"], r"Blender ([^\r\n]+)")
    ffmpeg = _native("ffmpeg", "FFmpeg", "FFmpeg", "ffmpeg.exe", ["-version"], r"ffmpeg version (\S+)")
    sd, ltx = _sd_model(), _ltx_model()

    chat_issues = _native_issues(ollama)
    if chat_model["state"] != "listed" and ollama["version"]:
        code = "model-list-unavailable" if chat_model["state"] == "unchecked" else "models-not-listed"
        chat_issues.append(_issue(code, (chat_model["name"],)))
    motion_issues = _native_issues(blender, ffmpeg)
    if ffmpeg["version"] and not ffmpeg["x264Build"]:
        motion_issues.append(_issue("codec-unavailable", ("libx264",)))
    examples = os.environ.get("STUDIO_EXAMPLES")
    if not examples or not (Path(examples) / "Bridge.blend").is_file():
        motion_issues.append(_issue("scene-fixture-missing"))

    return {
        "schema": 1,
        "engines": [comfy, ollama, blender, ffmpeg],
        "models": [sd, chat_model, ltx],
        "actions": [
            _image_action("image", comfy, nodes, sd),
            _image_action("refine", comfy, nodes, sd),
            _video_action(comfy, nodes, ltx),
            _action("chat", ["ollama"], chat_issues),
            _action("scene", ["blender"], _native_issues(blender)),
            _action("motion", ["blender", "ffmpeg"], motion_issues),
        ],
    }

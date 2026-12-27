"""Versioned, offline UE project export. No editor launch or incoming commands."""
import hashlib
import json
import math
from pathlib import Path
import re
import struct
import zipfile

from animation_glb import export_animation, parse_glb, split_animation
from animation_library import FILE, remap_clip
from animation_sources import safe_document
from project_core import WorkspaceError
from store import new_id

TEMPLATE = Path(__file__).with_name("bridges") / "unreal"
ID = re.compile("[0-9a-f]{32}")
PROFILES = ("desktop", "mobile")
PLAYER = {"walk_speed": (100, 800, 450), "sprint_speed": (100, 1600, 720),
          "jump_speed": (100, 1200, 545), "camera_distance": (100, 1000, 355),
          "mesh_yaw": (-180, 180, -90), "mesh_scale": (0.01, 100, 1)}
RUNTIME_SOURCE = ("StudioGame.Target.cs", "StudioGameEditor.Target.cs",
                  "StudioGame/StudioGame.Build.cs", "StudioGame/StudioGame.cpp",
                  "StudioGame/StudioRunner.cpp", "StudioGame/StudioRunner.h",
                  "StudioGame/StudioRunnerInput.h")


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _json(data):
    return json.dumps(data, sort_keys=True, indent=2, allow_nan=False).encode()


def _attribute(doc, binary, index, width, formats, count):
    """Read interleaved or packed glTF attributes without allocating per-mesh arrays."""
    if type(index) is not int or index < 0:
        raise ValueError("unreal_invalid_skin")
    spec = doc["accessors"][index]
    component = spec["componentType"]
    if (component not in formats or spec["type"] != f"VEC{width}" or "sparse" in spec
            or spec["count"] != count or type(spec["bufferView"]) is not int or spec["bufferView"] < 0):
        raise ValueError("unreal_invalid_skin")
    view = doc["bufferViews"][spec["bufferView"]]
    codec = struct.Struct("<" + str(width) + {5121:"B", 5123:"H", 5126:"f"}[component])
    start, offset = view.get("byteOffset", 0), spec.get("byteOffset", 0)
    step = view.get("byteStride", codec.size)
    if (view["buffer"] != 0 or min(start, offset) < 0 or step < codec.size
            or start + view["byteLength"] > len(binary)
            or offset + (count - 1) * step + codec.size > view["byteLength"]):
        raise ValueError("unreal_invalid_skin")
    return (codec.unpack_from(binary, start + offset + i * step) for i in range(count))


def _check_vertices(doc, binary, attrs, count, joint_count):
    positions = _attribute(doc, binary, attrs["POSITION"], 3, (5126,), count)
    sets = []
    for suffix in ("0", "1"):
        j, w = "JOINTS_" + suffix, "WEIGHTS_" + suffix
        if j not in attrs and w not in attrs:
            continue
        indices = _attribute(doc, binary, attrs[j], 4, (5121, 5123), count)
        weights = _attribute(doc, binary, attrs[w], 4, (5121, 5123, 5126), count)
        spec = doc["accessors"][attrs[w]]
        divisor = {5121:255, 5123:65535, 5126:1}[spec["componentType"]]
        if (divisor > 1) != spec.get("normalized", False) or doc["accessors"][attrs[j]].get("normalized"):
            raise ValueError("unreal_invalid_skin")
        sets.append((indices, weights, divisor))
    for position in positions:
        if not all(map(math.isfinite, position)):
            raise ValueError("unreal_invalid_skin")
        total = 0
        for indices, weights, divisor in sets:
            values = next(weights)
            if max(next(indices)) >= joint_count or min(values) < 0:
                raise ValueError("unreal_invalid_skin")
            total += sum(values) / divisor
        if not math.isclose(total, 1, abs_tol=.005):
            raise ValueError("unreal_invalid_skin")


def inspect_character(data):
    """Only take a single bound mesh hierarchy with real joint tracks to the editor."""
    doc, binary = parse_glb(data)
    safe_document(doc)
    _, clips, _, _ = split_animation(doc, binary, "Character")
    if len(clips) != 1 or len(doc.get("skins", [])) != 1:
        raise ValueError("unreal_single_skin")
    skin = doc["skins"][0]
    nodes = doc["nodes"]
    joints = set(skin["joints"])
    if (not joints or len(joints) != len(skin["joints"]) or
            any(type(n) is not int or not 0 <= n < len(nodes) for n in joints)):
        raise ValueError("unreal_invalid_skin")
    parts = [n for n in nodes if "mesh" in n]
    if not parts or any(n.get("skin") != 0 for n in parts):
        raise ValueError("unreal_single_skin")
    vertices = 0
    for part in parts:
        primitives = doc["meshes"][part["mesh"]]["primitives"]
        for primitive in primitives:
            attrs = primitive["attributes"]
            if primitive.get("mode", 4) != 4 or not {"POSITION", "JOINTS_0", "WEIGHTS_0"} <= attrs.keys():
                raise ValueError("unreal_invalid_skin")
            count = doc["accessors"][attrs["POSITION"]]["count"]
            if type(count) is not int or count < 3 or vertices + count > 3_000_000 or "JOINTS_2" in attrs:
                raise ValueError("unreal_invalid_skin")
            _check_vertices(doc, binary, attrs, count, len(joints))
            vertices += count
    tracks = clips[0]["tracks"]
    if not vertices or not any(int(t["bone"]) in joints and len(t["times"]) > 1 for t in tracks):
        raise ValueError("unreal_no_joint_motion")
    return dict(joints=len(joints), vertices=vertices, tracks=len(tracks), seconds=clips[0]["duration"])


def project_files(manifest, glb):
    """Fixed names and trusted templates only. Never interpolate user strings into code."""
    desktop = manifest["profile"] == "desktop"
    config = ("[/Script/EngineSettings.GameMapsSettings]\n"
              "GameDefaultMap=/Engine/Maps/Entry\nEditorStartupMap=/Engine/Maps/Entry\n\n"
              "[/Script/HardwareTargeting.HardwareTargetingSettings]\n"
              f"TargetedHardware={'Desktop' if desktop else 'Mobile'}\n"
              f"DefaultGraphicsPerformance={'Maximum' if desktop else 'Scalable'}\n")
    if not desktop:
        config += ("\n[/Script/Engine.RendererSettings]\nr.MobileHDR=False\n"
                   "r.DynamicGlobalIlluminationMethod=0\nr.ReflectionMethod=0\nr.Shadow.Virtual.Enable=0\n")
    yield "Config/DefaultEngine.ini", config.encode()
    yield "Studio/Character.glb", glb
    yield "Studio/manifest.json", _json(manifest)
    project = {
        "FileVersion": 3, "EngineAssociation": "5.9", "Category": "Games",
        "Plugins": [{"Name": n, "Enabled": True, "TargetAllowList": ["Editor"]}
                    for n in ("PythonScriptPlugin", "EditorScriptingUtilities", "SimplibatorMotion")]}
    if manifest["playable"]:
        project["Modules"] = [{"Name": "StudioGame", "Type": "Runtime", "LoadingPhase": "Default"}]
        yield "Config/DefaultInput.ini", (b"[/Script/Engine.InputSettings]\nDefaultTouchInterface=None\n"
                                          b"bUseMouseForTouch=False\nbEnableMouseSmoothing=False\n")
        for item in RUNTIME_SOURCE:
            yield "Source/" + item, (TEMPLATE / "Source" / item).read_bytes()
    yield "StudioGame.uproject", _json(project)
    for item in ("README.txt", "Plugins/SimplibatorMotion/SimplibatorMotion.uplugin",
                 "Plugins/SimplibatorMotion/Content/Python/init_unreal.py",
                 "Plugins/SimplibatorMotion/Content/Python/simplibator_motion.py"):
        yield item, (TEMPLATE / item).read_bytes()


def export_game(project_id, library, request):
    keys = ("projectId", "asset", "version", "rig", "rigVersion", "profile")
    request = {"playable": False, "settings": {}, **request}
    if (set(request) != (set(keys) | {"playable", "settings"}) or type(request["playable"]) is not bool
            or request["projectId"] != project_id or
            any(type(request[k]) is not str or not ID.fullmatch(request[k]) for k in keys[:-1])
            or request["profile"] not in PROFILES):
        raise WorkspaceError("unreal_invalid_selection")
    settings = request["settings"]
    if type(settings) is not dict or set(settings) - PLAYER.keys() or (settings and not request["playable"]):
        raise WorkspaceError("unreal_invalid_settings")
    if request["playable"]:
        values = {key: settings.get(key, spec[2]) for key, spec in PLAYER.items()}
        for key, value in values.items():
            low, high, _ = PLAYER[key]
            if type(value) not in (float, int) or not low <= value <= high:
                raise WorkspaceError("unreal_invalid_settings")
        if values["walk_speed"] > values["sprint_speed"]:
            raise WorkspaceError("unreal_invalid_settings")
        request["settings"] = values
    entry = library.read(request["asset"], request["version"])
    rig, clip = entry["rig"], entry["clip"]
    model = FILE.fullmatch(rig["model"])
    if (entry["version"] != request["version"] or rig["id"] != request["rig"] or
            not model or model.groups() != (request["rigVersion"], "rest.glb")):
        raise WorkspaceError("unreal_stale_rig", "revision_conflict", 409)
    if not rig.get("skin") or not rig.get("mesh") or not clip["tracks"]:
        raise WorkspaceError("unreal_single_skin")
    media = library.store.media.resolve()
    source = media.joinpath(*model.groups())
    if source.resolve() != source or not source.is_file():
        raise WorkspaceError("unreal_missing_model")
    rest = source.read_bytes()
    try:
        if rig.get("modelNodes"):
            clip = remap_clip(clip, rig["modelNodes"])
        glb = export_animation(rest, clip)
        stats = inspect_character(glb)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError,
            RecursionError, struct.error) as exc:
        raise WorkspaceError(str(exc) if str(exc).startswith("unreal_") else "unreal_invalid_skin") from exc
    manifest = dict(request, schema=1, engine="5.9", sourceSha256=_hash(rest),
                    sha256=_hash(glb), loop=clip["loop"], **stats)
    folder = media / entry["version"]
    if folder.resolve() != folder:
        raise WorkspaceError("unreal_invalid_selection")
    folder.mkdir(exist_ok=True)
    stage = folder / (new_id() + ".part")
    try:
        with zipfile.ZipFile(stage, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
            for name, content in project_files(manifest, glb):
                archive.writestr(zipfile.ZipInfo(name), content, compress_type=zipfile.ZIP_DEFLATED, compresslevel=3)
        with stage.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        filename = f"UE59-{request['profile']}-{digest}.zip"
        target = folder / filename
        if target.resolve() != target:
            raise WorkspaceError("unreal_corrupt_archive")
        if not target.exists():
            stage.replace(target)
        else:
            with target.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                    raise WorkspaceError("unreal_corrupt_archive")
    finally:
        stage.unlink(missing_ok=True)
    return {"ok": True, "url": f"/media/{entry['version']}/{filename}", "sha256": digest,
            "character": manifest}

"""Blender worker. Convert an approved local source into a self-contained GLB."""
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit
import json
import math
import re
import struct
import sys
import traceback

import bpy
from bpy_extras import image_utils


class ImportProblem(ValueError):
    pass


def gltf_json(path):
    with path.open("rb") as stream:
        if path.suffix.lower() == ".glb":
            magic, version, declared, size, tag = struct.unpack("<4sIII4s", stream.read(20))
            if (magic, version, declared, tag) != (b"glTF", 2, path.stat().st_size, b"JSON") or not 2 <= size <= min(declared-20, 16<<20):
                raise ImportProblem("Файл не має коректної структури GLB 2.0.")
            return json.loads(stream.read(size))
        if path.stat().st_size > 16<<20:
            raise ImportProblem("Опис glTF завеликий.")
        return json.load(stream)


def check_gltf(path):
    document = gltf_json(path)
    for key in ("buffers", "images"):
        for entry in document.get(key, []):
            uri = entry.get("uri")
            if uri is None:
                continue
            if isinstance(uri, str) and uri.startswith("data:"):
                continue
            if path.suffix.lower() == ".glb" or not isinstance(uri, str):
                raise ImportProblem("GLB має містити вбудовані буфери та зображення.")
            parsed = urlsplit(uri)
            decoded = unquote(parsed.path)
            relative = PurePosixPath(decoded)
            # Reject Windows drive descriptors, UNC paths and parent traversal before any filesystem probe.
            if (parsed.scheme or parsed.netloc or parsed.query or parsed.fragment or "\\" in decoded
                    or ":" in decoded or "\x00" in decoded or relative.is_absolute() or ".." in relative.parts):
                raise ImportProblem("glTF посилається на файл поза папкою імпорту.")
            candidate = (path.parent / decoded).resolve()
            if not candidate.is_relative_to(path.parent) or not candidate.is_file():
                raise ImportProblem("Запакуйте супровідні файли glTF разом із моделлю або використайте GLB.")
    return document


def import_glb(path, scale):
    check_gltf(path)
    bpy.ops.import_scene.gltf(filepath=str(path), disable_bone_shape=True, import_pack_images=True,
                              import_scene_extras=False, import_unused_materials=False,
                              guess_original_bind_pose=False)
    if scale != 1:
        scene = bpy.context.scene
        roots = [obj for obj in scene.objects if obj.parent is None]
        transform = bpy.data.objects.new("Studio import scale", None)
        scene.collection.objects.link(transform)
        for obj in roots:
            obj.parent = transform
        transform.scale = (scale,) * 3


def import_fbx(path, outdir, scale):
    with path.open("rb") as stream:
        if not stream.read(23).startswith(b"Kaydara FBX Binary"):
            raise ImportProblem("Потрібен бінарний FBX. Експортуйте файл ще раз у форматі FBX Binary.")
    original = image_utils.load_image
    image_count = 0

    def embedded_image_only(_filename, **_options):
        nonlocal image_count
        image_count += 1
        # The stock importer packs embedded Content into this placeholder. Never
        # let an FBX choose which path Blender opens on the user's computer.
        image = bpy.data.images.new(f"FBX texture {image_count}", width=1, height=1)
        image.source = "FILE"
        image.filepath = str(outdir/f"embedded-{image_count}.png")
        return image

    image_utils.load_image = embedded_image_only
    try:
        bpy.ops.import_scene.fbx(filepath=str(path), global_scale=scale, use_anim=True,
                                 use_image_search=False, use_custom_props=False,
                                 use_manual_orientation=False, automatic_bone_orientation=False,
                                 bake_space_transform=False)
    finally:
        image_utils.load_image = original
    if any(not image.packed_file for image in bpy.data.images):
        return ["Зовнішні текстури FBX пропущені. Файл з убудованими текстурами збереже їх."]
    return []


def bvh_timing(path):
    # The MOTION header follows the hierarchy. Check it before decoding the frames.
    frames = None
    with path.open("rb") as stream:
        for line in stream:
            count = re.fullmatch(rb"\s*Frames:\s*(\d+)\s*", line, re.I)
            if count:
                frames = int(count[1])
            match = re.fullmatch(rb"\s*Frame\s+Time:\s*([+\-0-9.eE]+)\s*", line, re.I)
            if match:
                seconds = float(match[1])
                if math.isfinite(seconds) and 1/1000 <= seconds <= 1:
                    return frames, 1/seconds
                break
    if frames == 0:
        return frames, None
    raise ImportProblem("BVH має містити коректний Frame Time.")


def import_bvh(source, outdir, scale):
    frames, fps = bvh_timing(source)
    path = source
    if frames == 0:
        # Blender's BVH importer needs one motion frame to construct the
        # armature. Synthesize a zero sample in scratch, then discard its action.
        hierarchy = re.split(rb"^\s*MOTION\s*$", source.read_bytes(), maxsplit=1, flags=re.I|re.M)[0]
        channels = sum(int(n) for n in re.findall(rb"^\s*CHANNELS\s+(\d+)\b", hierarchy, re.I|re.M))
        if not 0 < channels <= 6144:
            raise ImportProblem("BVH має містити коректну ієрархію скелета.")
        path = outdir/source.name
        header = f"\nMOTION\nFrames: 1\nFrame Time: {1/(fps or 24)}\n".encode("ascii")
        path.write_bytes(hierarchy.rstrip()+header+b" ".join([b"0"]*channels)+b"\n")
    bpy.ops.import_anim.bvh(filepath=str(path), target="ARMATURE", global_scale=scale,
                           frame_start=1, use_fps_scale=False, update_scene_fps=True,
                           axis_forward="-Z", axis_up="Y", rotate_mode="NATIVE")
    if frames == 0:
        for action in list(bpy.data.actions):
            bpy.data.actions.remove(action, do_unlink=True)
    return fps


def verify_scene(scene):
    armatures = [obj for obj in scene.objects if obj.type == "ARMATURE" and obj.data.bones]
    if len(armatures) > 1:
        raise ImportProblem("Файл містить кілька незалежних скелетів. Експортуйте один скелет і його кліпи в окремий файл.")
    if sum(len(obj.data.bones) for obj in armatures) > 1024:
        raise ImportProblem("Скелет перевищує ліміт у 1024 кістки.")
    meshes = [obj for obj in scene.objects if obj.type == "MESH"]
    if len(scene.objects) > 2048 or sum(len(obj.data.vertices) for obj in meshes) > 1_000_000:
        raise ImportProblem("Сцена завелика. Залиште скелет, рух і сітку персонажа.")
    actions = list(bpy.data.actions)
    if not actions and not armatures:
        raise ImportProblem("У файлі немає скелета або анімаційних кліпів.")
    if len(actions) > 256:
        raise ImportProblem("Розділіть сцени з понад 256 доріжками анімації.")
    payload = sum(max(1, math.ceil(action.frame_range[1] - action.frame_range[0]) + 1)
                  for action in actions)
    joints = max(len(armatures[0].data.bones) if armatures else 0, len(scene.objects), 1)
    if payload*joints > 3_000_000:
        raise ImportProblem("Забагато кадрів для цього скелета. Розділіть файл на коротші кліпи.")
    return armatures, meshes


def run(source, outdir, scale):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    fps, warnings = None, []
    suffix = source.suffix.lower()
    if suffix == ".fbx":
        warnings = import_fbx(source, outdir, scale)
        fps = scene.render.fps / scene.render.fps_base
    elif suffix == ".bvh":
        fps = import_bvh(source, outdir, scale)
    elif suffix in {".glb", ".gltf"}:
        import_glb(source, scale)
    else:
        raise ImportProblem("Формат анімації не підтримується.")
    armatures, meshes = verify_scene(scene)
    if not armatures:
        warnings.append("У джерелі немає скелета. Імпортовано рух об’єктів.")
    elif not meshes:
        warnings.append("У джерелі немає сітки персонажа.")

    # Blender 5.2's glTF time conversion multiplies by fps_base, while its
    # FBX/BVH importers divide by it. Compensate in this disposable scene.
    if fps is not None and bpy.app.version[:2] == (5, 2):
        scene.render.fps_base = fps / scene.render.fps
    output = outdir/"normalized.glb"
    bpy.ops.export_scene.gltf(filepath=str(output), export_format="GLB",
                             export_animations=bool(bpy.data.actions), export_animation_mode="ACTIONS",
                             export_anim_single_armature=suffix == ".fbx",
                             export_merge_animation="NLA_TRACK",
                             export_force_sampling=suffix in {".fbx", ".bvh"}, export_anim_slide_to_zero=True,
                             export_frame_range=False, export_def_bones=False,
                             export_skins=True, export_all_influences=True,
                             export_rest_position_armature=True)
    if not output.is_file():
        raise ImportProblem("Blender не створив файл GLB.")
    exported = gltf_json(output)
    clips = [clip.get("name") or f"Рух {i+1}" for i, clip in enumerate(exported.get("animations", ()))
             if clip.get("channels")]
    if not clips and not armatures:
        raise ImportProblem("У файлі немає анімацій, сумісних із GLB.")
    if not clips:
        warnings.append("Скелет імпортовано у вихідній позі без анімаційних кліпів.")
    if suffix == ".fbx" and len(clips) < len(bpy.data.actions):
        warnings.append("Деякі доріжки FBX об’єднані або не мають відповідника у GLB.")
    return {"fps": fps, "warnings": warnings, "skeletons": len(armatures),
            "meshes": len(meshes), "clips": clips}


source, workspace, scaling = sys.argv[-3:]
outdir = Path(workspace)
report = outdir/"animation-report.json"
try:
    data = run(Path(source), outdir, float(scaling))
except ImportProblem as exc:
    report.write_text(json.dumps({"error": str(exc)}, ensure_ascii=False), encoding="utf8")
    raise
except (ValueError, RuntimeError, OSError, struct.error, KeyError, TypeError):
    traceback.print_exc()
    report.write_text(json.dumps({"error":"Blender не зміг прочитати структуру анімації."},
                                 ensure_ascii=False), encoding="utf8")
    raise
else:
    report.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")

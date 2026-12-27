"""Fit a local character to a Studio armature and bind its mesh in Blender."""
import json
import math

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mesh_input import validate_glb


def _finite(value, lower, upper):
    return type(value) in (float, int) and math.isfinite(value) and lower <= value <= upper


def _config(folder):
    config = json.loads((folder / "skin.json").read_text(encoding="utf8"))
    if not isinstance(config, dict) or config.get("source") not in ("demo", "input.glb"):
        raise ValueError("Оберіть демонстраційну модель або локальний файл GLB.")
    if config.get("fit", "height") not in ("height", "none"):
        raise ValueError("Невідомий спосіб суміщення.")
    if not _finite(config.get("scale", 1), .001, 1000) or not _finite(config.get("yaw", 0), -360, 360):
        raise ValueError("Некоректний масштаб або поворот.")
    offset = config.get("offset", [0, 0, 0])
    if not isinstance(offset, list) or len(offset) != 3 or not all(_finite(v, -1000, 1000) for v in offset):
        raise ValueError("Потрібні три числові координати зсуву.")
    return config


def _import_meshes(path):
    validate_glb(path)
    before = set(bpy.context.scene.objects)
    actions_before = set(bpy.data.actions)
    bpy.ops.import_scene.gltf(filepath=str(path), disable_bone_shape=True, import_pack_images=True,
                              import_scene_extras=False, import_unused_materials=False)
    objects = set(bpy.context.scene.objects) - before
    meshes = sorted((obj for obj in objects if obj.type == "MESH" and obj.data.polygons), key=lambda obj: obj.name)
    vertices = sum(len(obj.data.vertices) for obj in meshes)
    if not meshes or len(meshes) > 64 or vertices > 300_000:
        raise ValueError("GLB має містити від 1 до 64 сіток і до 300 000 вершин.")
    bpy.context.view_layer.update()
    transforms = {obj: obj.matrix_world.copy() for obj in meshes}
    for obj in meshes:
        obj.parent = None
        obj.animation_data_clear()
        obj.modifiers.clear()
        obj.vertex_groups.clear()
        if obj.data.users > 1:
            obj.data = obj.data.copy()
        if obj.data.shape_keys:
            obj.data.shape_keys.animation_data_clear()
        obj.matrix_world = Matrix.Identity(4)
    for obj in objects.difference(meshes):
        bpy.data.objects.remove(obj, do_unlink=True)
    for action in set(bpy.data.actions) - actions_before:
        bpy.data.actions.remove(action, do_unlink=True)
    return transforms


def _demo_mesh(armature):
    bones = list(armature.data.bones)
    lo = min(min(b.head_local.z, b.tail_local.z) for b in bones)
    hi = max(max(b.head_local.z, b.tail_local.z) for b in bones)
    height = max(hi - lo, max(b.length for b in bones))
    geometry = bmesh.new()
    for bone in bones:
        a, b = bone.head_local, bone.tail_local
        label = bone.name.lower()
        if "голова" in label:
            dimensions = Vector((height * .080, height * .063, height * .084))
            shape = Matrix.Translation(a.lerp(b, .68)) @ Matrix.Diagonal((*dimensions, 1.0))
        else:
            width = height * (.081 if "хребет" in label else .031)
            shape = Matrix.LocRotScale(a.lerp(b, .5), (b-a).to_track_quat("Z", "Y"),
                                       (width, width * .83, bone.length*.5 + width*.72))
        bmesh.ops.create_uvsphere(geometry, u_segments=16, v_segments=10, radius=1, matrix=shape)
    mesh = bpy.data.meshes.new("Сітка манекена")
    geometry.to_mesh(mesh)
    geometry.free()
    obj = bpy.data.objects.new("Манекен", mesh)
    bpy.context.scene.collection.objects.link(obj)
    _select(obj)
    mesh.remesh_voxel_size = height / 103
    bpy.ops.object.voxel_remesh()
    material = bpy.data.materials.new("Теракота")
    material.diffuse_color = (.44, .155, .069, 1)
    obj.data.materials.append(material)
    for face in obj.data.polygons:
        face.use_smooth = True
    return {obj: Matrix.Identity(4)}


def _select(obj, other=None):
    bpy.ops.object.select_all(action="DESELECT")
    if other is not None:
        other.select_set(True)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def _apply_fit(meshes, actor, config):
    rotate = Matrix.Rotation(math.radians(config.get("yaw", 0)), 4, "Z")
    scale = config.get("scale", 1)
    offset = Vector(config.get("offset", [0, 0, 0]))
    source_center = Vector((0, 0, 0))
    if config.get("fit", "height") == "height" and config["source"] != "demo":
        points = [rotate @ xf @ Vector(corner) for obj, xf in meshes.items() for corner in obj.bound_box]
        sources = list(zip(*points))
        source_height = max(sources[2]) - min(sources[2])
        source_center = Vector(((min(sources[0])+max(sources[0]))*.5,
                                (min(sources[1])+max(sources[1]))*.5, min(sources[2])))
        joints = [point for bone in actor.data.bones for point in (bone.head_local, bone.tail_local)]
        targets = list(zip(*joints))
        base = min(targets[2])
        target_height = max(targets[2]) - base
        if min(source_height, target_height) <= 1e-7:
            raise ValueError("Неможливо підігнати висоту моделі до скелета. Виберіть ручне суміщення.")
        scale *= target_height / source_height
        offset += Vector(((min(targets[0])+max(targets[0]))*.5, 0, base))
    align = Matrix.Translation(offset - source_center*scale) @ Matrix.Scale(scale, 4) @ rotate
    for obj, transform in meshes.items():
        full = align @ transform
        obj.data.transform(full, shape_keys=True)
        if full.determinant() < 0:
            obj.data.flip_normals()
        obj.data.update()
    bpy.context.view_layer.update()


def _nearest_weights(coords, bones):
    """Vertex-to-segment distances in armature rest space, batched for large meshes."""
    heads = np.array([b.head_local[:] for b in bones], dtype=np.float64)
    segments = np.array([b.tail_local[:] for b in bones], dtype=np.float64) - heads
    squared_lengths = (segments*segments).sum(axis=1)
    influence_count = min(4, len(bones))
    softness = max(np.median(np.sqrt(squared_lengths))*.12, 1e-7)
    for start in range(0, len(coords), 1024):
        positions = np.array(coords[start:start+1024], dtype=np.float64)
        relative = positions[:, None, :] - heads
        t = (relative*segments).sum(axis=2) / squared_lengths
        closest = relative - np.clip(t, 0, 1)[:, :, None]*segments
        distances = (closest*closest).sum(axis=2)
        nearest = np.argsort(distances, axis=1, kind="stable")[:, :influence_count]
        selected = np.take_along_axis(distances, nearest, axis=1)
        weights = (1 + selected / (softness*softness)) ** -2
        weights /= weights.sum(axis=1)[:, None]
        for labels, row in zip(nearest, weights):
            yield [(bones[idx].name, float(value)) for idx, value in zip(labels, row)]


def _bind_mesh(obj, actor):
    """Use Blender's bone heat when it assigns weights and fill unweighted vertices."""
    bones = list(actor.data.bones)
    bone_names = {b.name for b in bones}
    _select(actor, obj)
    try:
        bpy.ops.object.parent_set(type="ARMATURE_AUTO")
    except RuntimeError as error:
        print(f"Studio bone heat fallback for {obj.name}: {error}", flush=True)
    group_names = {g.index: g.name for g in obj.vertex_groups if g.name in bone_names}
    assignments, missing = [], []
    for vertex in obj.data.vertices:
        weights = sorted(((group_names[group.group], group.weight) for group in vertex.groups
                          if group.group in group_names and math.isfinite(group.weight) and group.weight > 1e-6),
                         key=lambda group: -group[1])[:4]
        total = sum(value for _, value in weights)
        if total > 0:
            assignments.append((vertex.index, [(name, value/total) for name, value in weights]))
        else:
            missing.append(vertex.index)
    coords = [obj.data.vertices[index].co[:] for index in missing]
    assignments.extend(zip(missing, _nearest_weights(coords, bones)))
    obj.vertex_groups.clear()
    groups = {b.name: obj.vertex_groups.new(name=b.name) for b in bones}
    for index, weights in assignments:
        for name, value in weights:
            groups[name].add([index], value, "REPLACE")
    for modifier in list(obj.modifiers):
        if modifier.type == "ARMATURE":
            obj.modifiers.remove(modifier)
    modifier = obj.modifiers.new("Прив’язка до кісток", "ARMATURE")
    modifier.object = actor
    obj.parent = actor
    return len(missing)


def bind_character(folder, actor):
    config = _config(folder)
    meshes = _demo_mesh(actor) if config["source"] == "demo" else _import_meshes(folder / "input.glb")
    _apply_fit(meshes, actor, config)
    fallback = sum(_bind_mesh(obj, actor) for obj in meshes)
    vertices = sum(len(obj.data.vertices) for obj in meshes)
    report = {
        "method": "nearest" if fallback == vertices else ("hybrid" if fallback else "automatic"),
        "vertices": vertices,
        "meshes": len(meshes),
        "fallback_vertices": fallback,
    }
    _select(actor)
    return report

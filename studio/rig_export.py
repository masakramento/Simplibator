"""Blender background script to bake planar rig clips into real skeletal data."""
from pathlib import Path
import json
import math
import sys

import bpy
from mathutils import Matrix, Vector

sys.path.insert(0,str(Path(__file__).resolve().parent))
from rig_sampling import plan, playback_duration, sample

folder = Path(sys.argv[-1])
rig = json.loads((folder/"rig.json").read_text(encoding="utf8"))
ordered = plan(rig)
rest = sample(ordered,None,0)
center_x = sum(p["x"] for p in rig["points"])/len(rig["points"])
floor_y = max(p["y"] for p in rig["points"])


def point(xy):
    return Vector(((xy[0]-center_x)*.01,0,(floor_y-xy[1])*.01))


bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.fps = 24
armature = bpy.data.armatures.new(rig["name"])
actor = bpy.data.objects.new(rig["name"],armature)
scene.collection.objects.link(actor)
bpy.context.view_layer.objects.active = actor
actor.select_set(True)
actor.show_in_front = True
bpy.ops.object.mode_set(mode="EDIT")
names = {}
for uid,(bone,head,tail,_,_) in ordered.items():
    edit = armature.edit_bones.new(bone["name"])
    names[uid] = edit.name
    edit.head,edit.tail = point(head),point(tail)
    if bone["parent"]:
        edit.parent = armature.edit_bones[names[bone["parent"]]]
        edit.inherit_scale = "NONE"
bpy.ops.object.mode_set(mode="OBJECT")
for uid, label in names.items():
    armature.bones[label]["studio_id"] = uid

def add_preview_mesh():
    # A weighted geometric guide makes an armature-only export visible in glTF/Godot.
    vertices, faces, weights, materials, mat_indices = [],[],{},[],[]
    for uid,(bone,_,_,_,_) in ordered.items():
        rest_bone = armature.bones[names[uid]]
        length = rest_bone.length
        radius = min(.025,length*.125)
        start = len(vertices)
        for y,r in ((0,radius),(length,radius*.45)):
            for x,z in ((r,0),(0,r),(-r,0),(0,-r)):
                vertices.append(rest_bone.matrix_local@Vector((x,y,z)))
        weights[uid] = list(range(start,start+8))
        faces.append(tuple(start+i for i in (3,2,1,0)))
        for i in range(4):
            j = (i+1)%4
            faces.append((start+i,start+j,start+j+4,start+i+4))
        faces.append(tuple(start+i for i in (4,5,6,7)))
        material = bpy.data.materials.new(bone["name"])
        color = bone["color"]
        material.diffuse_color = tuple(int(color[i:i+2],16)/255 for i in (1,3,5))+(1,)
        materials.append(material)
        mat_indices.extend([len(materials)-1]*6)
    mesh = bpy.data.meshes.new("Геометрія перегляду")
    mesh.from_pydata(vertices,[],faces)
    mesh.update()
    proxy = bpy.data.objects.new("Кольоровий каркас",mesh)
    scene.collection.objects.link(proxy)
    for material in materials:
        mesh.materials.append(material)
    for polygon,index in zip(mesh.polygons,mat_indices):
        polygon.material_index = index
    for uid, indexes in weights.items():
        proxy.vertex_groups.new(name=names[uid]).add(indexes,1,"REPLACE")
    modifier = proxy.modifiers.new("Прив'язка до скелета","ARMATURE")
    modifier.object = actor
    proxy.parent = actor


skin_report = None
if (folder/"skin.json").is_file():
    from mesh_skinning import bind_character
    skin_report = bind_character(folder, actor)
else:
    add_preview_mesh()

nla = actor.animation_data_create()
for clip in rig["clips"]:
    action = bpy.data.actions.new(clip["name"])
    nla.action = action
    duration = playback_duration(clip)
    frames = max(1,round(duration*24))
    stride = max(1,math.ceil(frames*len(ordered)/24000))
    for frame in sorted(set(range(0,frames+1,stride)) | {frames}):
        world_mats = {}
        pose = sample(ordered,clip,duration*frame/frames)
        for uid,(head,tail,angle,length) in pose.items():
            bone = actor.pose.bones[names[uid]]
            # Rotation about Y is positive clockwise on the XZ canvas.
            roll = Matrix.Rotation(angle-rest[uid][2],4,"Y")
            desired = roll @ bone.bone.matrix_local.copy()
            desired.translation = point(head)
            desired @= Matrix.Diagonal((1,length/rest[uid][3],1,1))
            parent = ordered[uid][0]["parent"]
            parent_args = {"parent_matrix":world_mats[parent],
                           "parent_matrix_local":bone.parent.bone.matrix_local} if parent else {}
            bone.matrix_basis = bone.bone.convert_local_to_pose(desired,bone.bone.matrix_local,
                                                               invert=True,**parent_args)
            world_mats[uid] = desired
            for channel in ("location","rotation_quaternion","scale"):
                bone.keyframe_insert(data_path=channel,frame=frame+1,group=bone.name)
    slot = nla.action_slot
    nla.action = None
    track = nla.nla_tracks.new()
    track.name = action.name
    strip = track.strips.new(action.name,1,action)
    if slot is not None:
        strip.action_slot = slot
    track.mute = True
    scene.frame_end = max(scene.frame_end,frames+1)

# Keep the first clip playable when the .blend is opened.
if nla.nla_tracks:
    nla.nla_tracks[0].mute = False
scene.frame_set(1)
bpy.ops.wm.save_as_mainfile(filepath=str(folder/"rig.blend"))
for track in nla.nla_tracks:
    track.mute = False
bpy.ops.export_scene.gltf(filepath=str(folder/"rig.glb"),export_format="GLB",
                         export_animations=True,export_animation_mode="NLA_TRACKS")
if skin_report is not None:
    (folder/"skin-report.json").write_text(json.dumps(skin_report), encoding="utf8")

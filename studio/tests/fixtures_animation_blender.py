"""Build production-format fixtures without relying on third-party assets."""
from pathlib import Path
import sys
import bpy


def make_motion(path, with_mesh):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps = 30
    scene.render.fps_base = 1.001
    scene.frame_start, scene.frame_end = 1, 31
    armature = bpy.data.armatures.new("Fixture joints")
    actor = bpy.data.objects.new("Fixture character", armature)
    scene.collection.objects.link(actor)
    actor.select_set(True)
    bpy.context.view_layer.objects.active = actor
    bpy.ops.object.mode_set(mode="EDIT")
    pelvis = armature.edit_bones.new("Pelvis")
    pelvis.head, pelvis.tail = (0, 0, 0), (0, 0, 1)
    elbow = armature.edit_bones.new("Arm")
    elbow.head, elbow.tail = (0, 0, 1), (.7, 0, 1.3)
    elbow.parent = pelvis
    bpy.ops.object.mode_set(mode="OBJECT")

    if with_mesh:
        mesh = bpy.data.meshes.new("Fixture test mesh")
        mesh.from_pydata([(-.1,0,.1),(.1,0,.1),(0,0,1),(.8,0,1.3)],
                         [], [(0,1,2),(1,3,2)])
        mesh.update()
        surface = bpy.data.objects.new("Fixture surface", mesh)
        scene.collection.objects.link(surface)
        surface.vertex_groups.new(name="Pelvis").add([0,1,2], 1, "REPLACE")
        surface.vertex_groups.new(name="Arm").add([3], 1, "REPLACE")
        surface.parent = actor
        surface.modifiers.new("Skin", "ARMATURE").object = actor
        uv = mesh.uv_layers.new()
        for loop, coordinates in zip(uv.data, [(0,0),(1,0),(.5,.5),(1,0),(1,1),(.5,.5)]):
            loop.uv = coordinates
        material = bpy.data.materials.new("Fixture material")
        material.use_nodes = True
        texture = material.node_tree.nodes.new("ShaderNodeTexImage")
        texture.image = bpy.data.images.new("Fixture texture",width=4,height=4)
        texture.image.pixels[:] = [.2,.7,.4,1] * 16
        texture.image.filepath_raw=str(path.with_suffix(".png"))
        texture.image.file_format="PNG"
        texture.image.save()
        shader=material.node_tree.nodes.get("Principled BSDF")
        material.node_tree.links.new(texture.outputs["Color"],shader.inputs["Base Color"])
        mesh.materials.append(material)

    ad = actor.animation_data_create()
    for name, amplitude in (("Wave", .8), ("Push", -.4)):
        action = bpy.data.actions.new(name)
        action.use_fake_user = True
        ad.action = action
        arm = actor.pose.bones["Arm"]
        arm.rotation_mode = "XYZ"
        root = actor.pose.bones["Pelvis"]
        for f, a in ((1,0),(16,amplitude),(31,0)):
            arm.rotation_euler[2]=a
            arm.keyframe_insert(data_path="rotation_euler",frame=f)
            root.location[0]=a/3
            root.keyframe_insert(data_path="location",frame=f)
    scene.frame_set(1)
    bpy.ops.export_scene.fbx(filepath=str(path), add_leaf_bones=False,
                            bake_anim_use_all_actions=True, bake_anim_use_nla_strips=False,
                            path_mode="COPY", embed_textures=with_mesh)
    if with_mesh:
        bpy.ops.export_scene.fbx(filepath=str(path.with_stem("external")), add_leaf_bones=False,
                                bake_anim_use_all_actions=True, bake_anim_use_nla_strips=False,
                                path_mode="ABSOLUTE", embed_textures=False)
        bpy.ops.export_scene.gltf(filepath=str(path.with_suffix(".gltf")),
                                 export_format="GLTF_SEPARATE", export_animations=True,
                                 export_anim_single_armature=True, export_all_influences=True)
        bpy.ops.export_scene.fbx(filepath=str(path.with_stem("rest")), add_leaf_bones=False,
                                bake_anim=False, path_mode="COPY", embed_textures=True)
        bpy.ops.export_scene.gltf(filepath=str(path.with_name("rest.gltf")),
                                 export_format="GLTF_SEPARATE", export_animations=False,
                                 export_skins=True, export_all_influences=True)
        second = actor.copy()
        second.data = actor.data.copy()
        second.animation_data_clear()
        second.location.x = 3
        scene.collection.objects.link(second)
        bpy.ops.export_scene.fbx(filepath=str(path.with_stem("multiple")), add_leaf_bones=False,
                                bake_anim_use_all_actions=False, bake_anim_use_nla_strips=False)


base = Path(sys.argv[-1])
base.mkdir(parents=True, exist_ok=True)
make_motion(base/"skin.fbx", True)
make_motion(base/"bones.fbx", False)

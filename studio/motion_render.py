import math
from pathlib import Path
import random
import sys
import bpy
from mathutils import Vector

action, directory, frames = sys.argv[-3:]
scene = bpy.context.scene
scene.frame_start, scene.frame_end = 1, 36
scene.render.fps = 12
scene.render.resolution_x, scene.render.resolution_y = 480, 320
scene.render.resolution_percentage = 100
scene.cycles.samples = 4
scene.cycles.use_denoising = True
camera = scene.camera
if action == "effect":
    rng = random.Random(42)
    background = scene.world.node_tree.nodes.get("Background")
    background.inputs[0].default_value = (.065,.10,.22,1)
    background.inputs[1].default_value = .28
    for light in bpy.data.lights:
        light.energy *= .22
        light.color = (.62,.77,1)
    material = bpy.data.materials.new("Золоте світіння")
    material.use_nodes = True
    shader = material.node_tree.nodes["Principled BSDF"]
    shader.inputs["Emission Color"].default_value = (1,.59,.06,1)
    shader.inputs["Emission Strength"].default_value = 7
    for i in range(22):
        x,y,z = rng.uniform(-2.2,2.2), rng.uniform(-1.9,2), rng.uniform(.8,2.3)
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=1,radius=rng.uniform(.025,.065))
        dot = bpy.context.object
        dot.name = f"Світляк {i+1:02d}"
        dot.data.materials.append(material)
        for frame in (1,10,19,28,36):
            phase = (frame-1)/35*math.tau+i
            dot.location = (x+.27*math.cos(phase), y+.2*math.sin(phase), z+.32*math.sin(phase))
            dot.keyframe_insert(data_path="location",frame=frame)
else:
    for frame, angle in ((1,-1.24),(18,-.95),(36,-.62)):
        camera.location = (12*math.cos(angle),12*math.sin(angle),7.5)
        camera.rotation_euler = (Vector((0,0,.8))-camera.location).to_track_quat("-Z","Y").to_euler()
        camera.keyframe_insert(data_path="location",frame=frame)
        camera.keyframe_insert(data_path="rotation_euler",frame=frame)
scene.frame_set(1)
scene.render.image_settings.file_format="PNG"
scene.render.filepath="//frames/frame-"
bpy.ops.wm.save_as_mainfile(filepath=str(Path(directory)/"motion.blend"))
scene.render.filepath=str(Path(frames)/"frame-")
bpy.ops.render.render(animation=True)

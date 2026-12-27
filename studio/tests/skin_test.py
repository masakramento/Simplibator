"""Run with Blender: blender -b --python-exit-code 3 -P skin_test.py -- <scratch>."""
from pathlib import Path
import hashlib
import json
import runpy
import struct
import sys

import bpy

STUDIO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STUDIO))
from mesh_skinning import _nearest_weights


def key(time, angle):
    return {"time":time, "x":0, "y":0, "angle":angle, "length":1}


def bone(uid, label, a, b, parent, length, anchor=1):
    return {"id":uid,"name":label,"a":a,"b":b,"parent":parent,"defaultLength":length,
            "anchor":anchor,"color":"#C94D45"}


RIG = {
    "schema":1, "name":"Тест прив’язки",
    "points":[{"id":"p"+str(i),"x":x,"y":y} for i,(x,y) in enumerate(
        [(0,0), (0,-100), (42,-100), (92,-100), (0,-132)])],
    "bones":[bone("spine","Хребет","p0","p1",None,100),
             bone("arm","Плече","p1","p2","spine",42),
             bone("forearm","Передпліччя","p2","p3","arm",50),
             bone("head","Голова","p1","p4","spine",32)],
    "clips":[{"id":"clip","name":"Зігнути руку","duration":1,"loop":False,
              "tracks":{"forearm":{"speed":1,"keys":[key(0,0),key(1,1.1)]}}}],
}


def write_json(path, data):
    path.write_text(json.dumps(data,ensure_ascii=False), encoding="utf8")


def invoke(folder, config=None):
    folder.mkdir(exist_ok=True)
    write_json(folder/"rig.json",RIG)
    if config:
        write_json(folder/"skin.json",config)
    previous = sys.argv[:]
    try:
        sys.argv = [str(STUDIO/"rig_export.py"),"--",str(folder)]
        runpy.run_path(sys.argv[0],run_name="__main__")
    finally:
        sys.argv = previous


def glb_document(path):
    with path.open("rb") as stream:
        magic, version, _, size, tag = struct.unpack("<4sIII4s",stream.read(20))
        assert (magic,version,tag)==(b"glTF",2,b"JSON")
        return json.loads(stream.read(size))


def validate_export(folder, expect_fit=False):
    report=json.loads((folder/"skin-report.json").read_text(encoding="utf8"))
    assert report["vertices"]>100
    assert report["fallback_vertices"]<=report["vertices"]
    bpy.ops.wm.open_mainfile(filepath=str(folder/"rig.blend"))
    scene=bpy.context.scene
    armature=next(obj for obj in scene.objects if obj.type=="ARMATURE")
    meshes=[obj for obj in scene.objects if obj.type=="MESH"]
    assert len(meshes)==report["meshes"]
    assert sum(len(obj.data.vertices) for obj in meshes)==report["vertices"]
    if expect_fit:
        bounds=[vertex.co.z for mesh in meshes for vertex in mesh.data.vertices]
        assert abs(min(bounds))<1e-5
        assert abs(max(bounds)-1.32)<1e-5
    for obj in meshes:
        assert len(obj.modifiers)==1 and obj.modifiers[0].object==armature
        before=[]
        for vertex in obj.data.vertices:
            assert 1<=len(vertex.groups)<=4
            assert abs(sum(g.weight for g in vertex.groups)-1)<1e-5
            before.append(vertex.co.copy())
        scene.frame_set(25)
        evaluated=obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        coordinates=[(vertex.co-a).length for vertex,a in zip(evaluated.data.vertices,before)]
        assert max(coordinates)>0.10, "Pose must deform actual mesh vertices"
    fallback=list(_nearest_weights([(0,0,.25),(.9,.2,1.0)], list(armature.data.bones)))
    assert all(len(row)<=4 and abs(sum(w for _,w in row)-1)<1e-6 for row in fallback)
    glb=glb_document(folder/"rig.glb")
    assert len(glb["skins"][0]["joints"])==4
    assert glb["animations"][0]["name"]=="Зігнути руку"
    assert glb["animations"][0]["channels"], "glTF should include animated channels"
    attrs=glb["meshes"][0]["primitives"][0]["attributes"]
    assert "WEIGHTS_0" in attrs and "JOINTS_0" in attrs
    return report


def export_unskinned_fixture(path):
    for obj in list(bpy.context.scene.objects):
        if obj.type == "MESH":
            obj.modifiers.clear()
            obj.vertex_groups.clear()
            obj.parent = None
        else:
            bpy.data.objects.remove(obj, do_unlink=True)
    bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", export_animations=False)
    assert "skins" not in glb_document(path)


scratch=Path(sys.argv[-1]).resolve()
scratch.mkdir(parents=True,exist_ok=True)
demo, upload, plain=(scratch/key for key in ("demo","upload","plain"))
invoke(demo,{"source":"demo","fit":"none"})
print("Mannequin:",validate_export(demo))
upload.mkdir(exist_ok=True)
source=upload/"input.glb"
export_unskinned_fixture(source)
digest=hashlib.sha256(source.read_bytes()).hexdigest()
invoke(upload,{"source":"input.glb","fit":"height"})
print("Imported:",validate_export(upload,expect_fit=True))
assert hashlib.sha256(source.read_bytes()).hexdigest()==digest
invoke(plain)
assert not (plain/"skin-report.json").exists()
assert glb_document(plain/"rig.glb")["animations"][0]["channels"]
print("Checked skinning, animation deformation, normalization, non-destructive upload and rig-only export.")

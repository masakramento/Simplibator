"""Integration tests using the real Blender importers and exporter."""
from pathlib import Path
import json
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from animation_import import convert_animation


BVH = """HIERARCHY
ROOT Hips
{
 OFFSET 0 0 0
 CHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation
 JOINT Spine
 {
  OFFSET 0 1 0
  CHANNELS 3 Zrotation Xrotation Yrotation
  End Site
  {
   OFFSET 0 1 0
  }
 }
}
MOTION
Frames: 4
Frame Time: 0.04
0 0 0 0 0 0 0 0 0
1 0 0 0 0 0 45 0 0
2 0 0 0 0 0 18 0 0
3 0 0 0 0 0 0 0 0
"""


def document(path):
    data = path.read_bytes()
    magic, version, total, size, tag = struct.unpack_from("<4sIII4s", data)
    assert (magic, version, total, tag) == (b"glTF", 2, len(data), b"JSON")
    return json.loads(data[20:20+size])


def duration(animation, glb):
    times = [glb["accessors"][sample["input"]] for sample in animation["samplers"]]
    assert min(t["min"][0] for t in times) == 0, "Expected clip-local time origin"
    return max(t["max"][0] for t in times)


def assert_fbx(result, with_mesh):
    glb = document(result["file"])
    assert result["skeletons"] == 1 and result["meshes"] == int(with_mesh)
    assert abs(result["fps"] - 30/1.001) < 1e-3, result["fps"]
    assert len(glb["animations"]) == 2, result["clips"]
    assert all(abs(duration(clip,glb)-1.001) < 1e-3 for clip in glb["animations"])
    assert len(glb["skins"][0]["joints"]) == 2
    if with_mesh:
        assert "WEIGHTS_0" in glb["meshes"][0]["primitives"][0]["attributes"]
        assert glb["images"][0]["bufferView"] >= 0
    else:
        assert not glb.get("meshes"), "A skeleton-only source stays skeleton only"


def assert_rest(result, with_mesh):
    glb = document(result["file"])
    assert result["skeletons"] == 1 and result["meshes"] == int(with_mesh)
    assert result["clips"] == [] and not glb.get("animations")
    assert len(glb["skins"][0]["joints"]) == 2
    if with_mesh:
        attrs = glb["meshes"][0]["primitives"][0]["attributes"]
        assert "WEIGHTS_0" in attrs and "JOINTS_0" in attrs
        assert glb["images"][0]["bufferView"] >= 0


def main():
    blender = next(Path("C:/AI-Studio/Blender").glob("*/blender.exe"))
    fixture_script = Path(__file__).with_name("fixtures_animation_blender.py")
    with tempfile.TemporaryDirectory(prefix="studio-convert-test-") as sandbox:
        root = Path(sandbox)
        fixtures = root/"sources"
        subprocess.run([str(blender),"--background","--factory-startup","--disable-autoexec",
                        "--python-exit-code","3","--python",str(fixture_script),"--",str(fixtures)],check=True,
                       stdout=subprocess.DEVNULL,stderr=subprocess.STDOUT,timeout=120)
        assert_fbx(convert_animation(fixtures/"skin.fbx",root/"mesh"),True)
        assert_fbx(convert_animation(fixtures/"bones.fbx",root/"skeleton"),False)
        rest_fbx = convert_animation(fixtures/"rest.fbx",root/"rest-fbx")
        assert_rest(rest_fbx,True)
        assert_rest(convert_animation(fixtures/"rest.gltf",root/"rest-gltf"),True)
        assert_rest(convert_animation(rest_fbx["file"],root/"rest-glb"),True)
        external=convert_animation(fixtures/"external.fbx",root/"external")
        assert external["warnings"] and not document(external["file"]).get("images")
        try:
            convert_animation(fixtures/"multiple.fbx",root/"multiple")
        except ValueError as exc:
            assert "кілька незалежних скелетів" in str(exc)
        else:
            raise AssertionError("Independent armatures should not be merged")
        bvh = fixtures/"motion.bvh"
        bvh.write_text(BVH, encoding="ascii")
        result = convert_animation(bvh,root/"bvh",.5)
        glb = document(result["file"])
        assert result["fps"]==25 and result["skeletons"]==1 and result["meshes"]==0
        assert len(glb["skins"][0]["joints"])==2 and len(glb["animations"])==1
        assert abs(duration(glb["animations"][0],glb)-.12)<1e-5
        rest_bvh = fixtures/"rest.bvh"
        rest_bvh.write_text(BVH.split("MOTION",1)[0]+"MOTION\nFrames: 0\nFrame Time: 0.04\n", encoding="ascii")
        assert_rest(convert_animation(rest_bvh,root/"rest-bvh"),False)
        direct = convert_animation(fixtures/"skin.gltf",root/"gltf")
        assert direct["skeletons"]==1 and direct["meshes"]==1 and direct["fps"] is None
        assert len(direct["clips"]) == 2
        binary = convert_animation(direct["file"],root/"glb")
        assert len(binary["clips"]) == 2
        remote = json.loads((fixtures/"skin.gltf").read_text(encoding="utf8"))
        remote["buffers"][0]["uri"]="https://example.invalid/external.bin"
        href=fixtures/"network.gltf"
        href.write_text(json.dumps(remote),encoding="utf8")
        try:
            convert_animation(href,root/"network")
        except ValueError as exc:
            assert "поза папкою" in str(exc)
        else:
            raise AssertionError("A glTF network URI must not be loaded")
    print("FBX with skin and textures, FBX without mesh, BVH, glTF with sidecar and GLB round trips passed.")
    print("Rest-only FBX, BVH, glTF and GLB retained populated skeletons without creating motion clips.")
    print("External FBX textures and glTF network references were blocked, and independent armatures refused.")


if __name__=="__main__":
    main()

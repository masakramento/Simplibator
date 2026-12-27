"""Round-trip a bound triangle, its joint motion and a second isolated project."""
import hashlib
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server
from animation_glb import pack_glb, parse_glb, split_animation
from animation_library import AnimationLibrary
from project_storage import LocalWorkspaces
from store import Store
from unreal_game import inspect_character


def character():
    raw = struct.pack("<9f12B12f", 0,0,0, 0,1,0, 1,0,0, *([0]*12), *([1,0,0,0]*3))
    doc = {"asset":{"version":"2.0"}, "scene":0, "scenes":[{"nodes":[0,1]}],
           "nodes":[{"name":"Root"},{"name":"Skin","mesh":0,"skin":0}],
           "skins":[{"joints":[0],"skeleton":0}],
           "meshes":[{"primitives":[{"attributes":{"POSITION":0,"JOINTS_0":1,"WEIGHTS_0":2}}]}],
           "buffers":[{"byteLength":len(raw)}],
           "bufferViews":[{"buffer":0,"byteOffset":i,"byteLength":n} for i,n in ((0,36),(36,12),(48,48))],
           "accessors":[{"bufferView":0,"componentType":5126,"count":3,"type":"VEC3",
                         "min":[0,0,0],"max":[1,1,0]},
                        {"bufferView":1,"componentType":5121,"count":3,"type":"VEC4"},
                        {"bufferView":2,"componentType":5126,"count":3,"type":"VEC4"}]}
    return pack_glb(doc, raw)


def seed(store):
    lib = AnimationLibrary(store)
    rig = lib.import_files("hero.glb", {"hero.glb":character()}, {})["rigId"]
    clip = lib.save({"rigId":rig, "name":"Jump", "duration":2, "fps":30, "speed":2,
                     "tracks":[{"bone":"0", "path":"translation","times":[0,1,2],
                                "values":[[0,0,0],[0,1,0],[0,0,0]]}]})
    return dict(asset=clip["asset"], version=clip["version"], rig=rig,
                rigVersion=store.read_version(rig)["id"], profile="desktop")


class ExportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        ws = LocalWorkspaces(Store(base/"legacy",base,seed_examples=False),base/"work",base)
        self.a, self.b = (ws.create(k, "game") for k in ("Target","Control"))
        self.film = ws.create("Film", "film")
        self.store, self.other = (ws.open(k.id)[1] for k in (self.a,self.b))
        self.selection = seed(self.store) | {"projectId":self.a.id}
        self.control = seed(self.other) | {"projectId":self.b.id}
        app = ThreadingHTTPServer(("127.0.0.1",0),server.Handler)
        self.port = app.server_port
        self.addCleanup(app.server_close)
        self.enterContext(patch.object(server, "PORT", self.port))
        self.enterContext(patch.object(server.Handler, "log_request", lambda *args: None))
        app.workspaces = ws
        app.recovery = False
        worker = Thread(target=app.serve_forever,args=(.01,),daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(app.shutdown)

    def call(self, body=None, project=None, url=None, status=200):
        c = HTTPConnection("127.0.0.1",self.port,timeout=10)
        try:
            if url:
                c.request("GET",url)
            else:
                c.request("POST",(project or self.a).prefix+"/api/unreal-game",
                          json.dumps(body or self.selection),{"Content-Type":"application/json"})
            res = c.getresponse()
            raw = res.read()
            self.assertEqual(res.status,status,raw[:200])
            return raw if url else json.loads(raw)
        finally:
            c.close()

    def test_scoped_http_download_shared_skeleton_and_immutable_clips(self):
        selected = self.selection
        lib = AnimationLibrary(self.store)
        entry = lib.read(selected["asset"])
        clip = entry["clip"]
        sibling = lib.save(clip | {"name":"Independent"})
        before = lib.read(sibling["asset"])
        control = AnimationLibrary(self.other).list()
        changed = lib.save(clip | {"speed":1},selected["asset"],selected["version"])
        old = self.call()
        self.assertEqual(old,self.call())
        self.assertTrue(old["url"].startswith(self.a.prefix+"/media/"+selected["version"]+"/"))
        data = self.call(url=old["url"])
        self.assertEqual(hashlib.sha256(data).hexdigest(),old["sha256"])
        with ZipFile(io.BytesIO(data)) as archive:
            manifest = json.loads(archive.read("Studio/manifest.json"))
            glb = archive.read("Studio/Character.glb")
            self.assertEqual(manifest,old["character"])
            self.assertEqual(manifest["sha256"],hashlib.sha256(glb).hexdigest())
            self.assertEqual(manifest["seconds"],1)
            self.assertEqual(manifest["version"],selected["version"])
            rig, clips, _, _ = split_animation(*parse_glb(glb),"Round trip")
            self.assertTrue(rig["skin"])
            self.assertEqual(clips[0]["tracks"][0]["times"],[0,.5,1])
            self.assertIn(b"Desktop",archive.read("Config/DefaultEngine.ini"))
            self.assertIn(b"SimplibatorMotion",archive.read("StudioGame.uproject"))
            self.assertFalse(any(".." in n or n.startswith("/") for n in archive.namelist()))
            for name in archive.namelist():
                if name.endswith(".py"):
                    compile(archive.read(name),name,"exec")
        newer = self.call(selected | {"profile":"mobile","version":changed["version"]})
        self.assertNotEqual(newer["url"],old["url"])
        self.assertEqual(newer["character"]["seconds"],2)
        with ZipFile(io.BytesIO(self.call(url=newer["url"]))) as archive:
            self.assertIn(b"TargetedHardware=Mobile",archive.read("Config/DefaultEngine.ini"))
        self.assertEqual(self.call(url=old["url"]),data)
        self.assertEqual(lib.read(sibling["asset"]),before)
        self.assertEqual(AnimationLibrary(self.other).list(),control)
        self.assertFalse(list(self.other.media.rglob("*.zip")))

    def test_scope_and_revision_checks(self):
        for project, allowed in ((self.a,True),(self.film,False)):
            response = self.call(url=project.prefix+"/api/project")
            self.assertIs(json.loads(response)["unrealGameExport"],allowed)
        for bad in ({"projectId":self.b.id},{"profile":"../outside"},{"cmd":"x"},{"version":None}):
            self.call(self.selection | bad,status=400)
        for key in ("rig","rigVersion"):
            self.call(self.selection | {key:"0"*32},status=409)
        self.call(self.selection,project=self.b,status=400)
        self.call(self.selection,project=self.film,status=400)
        self.assertFalse(list(self.store.media.rglob("*.zip")))
        self.assertFalse(list(self.other.media.rglob("*.zip")))

    def test_bad_character_does_not_leave_an_archive(self):
        file = self.store.media/self.selection["rigVersion"]/"rest.glb"
        doc, raw = parse_glb(file.read_bytes())
        doc["buffers"][0]["uri"] = "file:///unrelated"
        file.write_bytes(pack_glb(doc,raw))
        self.call(status=400)
        self.assertFalse(list(self.store.media.rglob("*.part")))
        self.assertFalse(list(self.store.media.rglob("*.zip")))

    def test_editor_rejects_modified_bundle(self):
        import runpy
        from types import SimpleNamespace
        fake = SimpleNamespace(Paths=SimpleNamespace(project_dir=lambda:str(self.store.media),
                               convert_relative_path_to_full=str))
        with ZipFile(io.BytesIO(self.call(url=self.call()["url"]))) as archive:
            archive.extractall(self.store.media)
        file = self.store.media/"Plugins/SimplibatorMotion/Content/Python/simplibator_motion.py"
        with patch.dict(sys.modules,{"unreal":fake}):
            api = runpy.run_path(str(file))
        root, src, data, dest = api["_read_bundle"]()
        self.assertIn(self.a.id,dest)
        self.assertIn(self.selection["version"],dest)
        src.write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError,"Character bytes"):
            api["import_character"]()

    def test_bad_weights_and_out_of_range_joint_are_rejected(self):
        archive = self.call(url=self.call()["url"])
        with ZipFile(io.BytesIO(archive)) as bundle:
            data = bundle.read("Studio/Character.glb")
        doc, raw = parse_glb(data)
        for offset, fmt, value in [(36, "B", 1), (48, "f", 0), (48, "f", float("nan"))]:
            invalid = bytearray(raw)
            struct.pack_into("<"+fmt, invalid, offset, value)
            with self.assertRaisesRegex(ValueError,"unreal_invalid_skin"):
                inspect_character(pack_glb(doc,invalid))

    def test_player_settings_are_scoped_and_validated(self):
        for settings in ({"mesh_scale":True}, {"jump_speed":999999}, {"sprint_speed":120},
                         {"function":"arbitrary"}, {"camera_distance":float("nan")}):
            self.call(self.selection | {"playable":True,"settings":settings},status=400)
        original = self.call()
        playable = self.call(self.selection | {"playable":True,"settings":{"walk_speed":250}})
        self.assertNotEqual(original["url"],playable["url"])
        with ZipFile(io.BytesIO(self.call(url=playable["url"]))) as archive:
            self.assertIn("Source/StudioGame/StudioRunner.cpp",archive.namelist())
            self.assertEqual(playable["character"]["settings"]["walk_speed"],250)
            self.assertTrue(playable["character"]["playable"])
            self.assertEqual(json.loads(archive.read("StudioGame.uproject"))["Modules"][0]["Name"],"StudioGame")
        with ZipFile(io.BytesIO(self.call(url=original["url"]))) as archive:
            self.assertNotIn("Modules",json.loads(archive.read("StudioGame.uproject")))
            self.assertEqual(json.loads(archive.read("Studio/manifest.json"))["settings"],{})


if __name__ == "__main__":
    unittest.main()

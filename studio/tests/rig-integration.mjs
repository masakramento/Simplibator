// Run against a fresh isolated STUDIO_DATA directory.
import assert from "node:assert/strict";
import {humanRig, addPoint, addBone, bindBone, movePoint, setLength} from "../web/rig-geometry.mjs";
import {addClip, setKey, setSpeed} from "../web/rig-animation.mjs";

const root = process.argv[2] || "http://127.0.0.1:8191";
async function request(path, body, status=200) {
  const r = await fetch(root+path,body===undefined ? {} : {
    method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body),
  });
  const val = await r.json();
  assert.equal(r.status,status,JSON.stringify(val));
  return val;
}

const health = await request("/api/health");
assert.equal(health.app, "local-creative-studio");
const main = humanRig();
const rival = humanRig();
main.name = "Перевірка скелета A";
rival.name = "Перевірка скелета B";
const a = await request("/api/rigs",{name:main.name,rig:main});
const b = await request("/api/rigs",{name:rival.name,rig:rival});
const joint = addPoint(main,500,110);
const end = addPoint(main,522,130);
const added = addBone(main,joint.id,end.id,"Перо");
bindBone(main,added.id,main.bones[3].id,0.75);
movePoint(main,end.id,535,136);
setLength(main,added.id,44);
const clip = addClip(main,"Підйом пера",1);
setKey(clip,added.id,0,{angle:0,length:1});
setKey(clip,added.id,0.6,{angle:1,length:1.4});
setSpeed(clip,added.id,2);
const next = await request("/api/rig",{asset:a.asset,expected:a.version,rig:main});
const fetched = await request("/api/rig?asset="+a.asset);
assert.deepEqual(fetched.rig,main);
assert.deepEqual((await request("/api/rig?asset="+b.asset)).rig,rival);
assert.deepEqual((await request("/api/rigs")).assets.find(x=>x.id===a.asset).versions.map(x=>x.id),[next.version,a.version]);
await request("/api/rig",{asset:a.asset,expected:a.version,rig:main},409);
const invalid = structuredClone(main);
invalid.bones[0].parent = invalid.bones[0].id;
await request("/api/rig",{asset:a.asset,expected:next.version,rig:invalid},400);

const result = await request("/api/rig-export",{asset:a.asset,version:next.version});
const bytes = Buffer.from(await (await fetch(root+result.url)).arrayBuffer());
assert.equal(bytes.toString("ascii",0,4),"glTF");
const gltf = JSON.parse(bytes.toString("utf8",20,20+bytes.readUInt32LE(12)));
assert.equal(gltf.skins[0].joints.length,main.bones.length);
assert.deepEqual(gltf.animations.map(x=>x.name).sort(), main.clips.map(x=>x.name).sort());
assert(gltf.animations.every(animation=>animation.channels.length>0));
const range = await fetch(root+result.url,{headers:{Range:"bytes=0-11"}});
assert.equal(range.status,206);
assert.equal((await range.arrayBuffer()).byteLength,12);
const restore = await request("/api/restore",{asset:a.asset,expected:next.version,version:a.version});
assert.notEqual(restore.version,a.version);
assert.equal((await request("/api/rig?asset="+a.asset)).rig.bones.length,15);
assert.deepEqual((await request("/api/rig?asset="+b.asset)).rig,rival);
console.log("Rig round trip, isolated edits, optimistic locking, cycles, history, true GLB skin + two animated clips, range streaming: OK");

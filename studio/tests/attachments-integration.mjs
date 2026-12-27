import assert from "node:assert/strict";
import {readFile,writeFile} from "node:fs/promises";
import {humanRig} from "../web/rig-geometry.mjs";
const [server="http://127.0.0.1:8194", rawMesh, gamePath] = process.argv.slice(2);
const base=server+"/api/";

async function send(path, input, status=200, bytes=false) {
  const options=input===undefined ? {} : {
    method:"POST", headers:{"Content-Type":bytes?"model/gltf-binary":"application/json"},
    body:bytes?input:JSON.stringify(input),
  };
  const response=await fetch(base+path,options);
  const body=await response.json();
  assert.equal(response.status,status,JSON.stringify(body));
  return body;
}

async function model(path) {
  const response=await fetch(server+path);
  assert.equal(response.status,200);
  const bytes=Buffer.from(await response.arrayBuffer());
  const gltf=JSON.parse(bytes.slice(20,20+bytes.readUInt32LE(12)));
  assert.equal(gltf.skins[0].joints.length,15);
  assert(gltf.meshes.some(mesh=>mesh.primitives.some(p=>p.attributes.WEIGHTS_0)));
  assert(gltf.animations.some(a=>a.name==="Жест руки"));
}

const rig=humanRig();
const first=await send("rigs",{name:"Скелет A",rig});
const second=await send("rigs",{name:"Скелет B",rig});
const attach=(target, source, bytes, status)=>send(
  "rig-mesh?"+new URLSearchParams({asset:target.asset,version:target.version,source}),
  bytes??new Uint8Array(),status,true);
const bound=await attach(first,"demo");
await model(bound.binding.model);
await attach(first,"demo",null,409);
assert.equal((await send("rig?asset="+second.asset)).binding,null);
const snapshot=await send("rig?asset="+first.asset+"&version="+first.version);
assert.equal(snapshot.binding,null);
if(rawMesh){
  const source=await readFile(rawMesh);
  await attach(second,"upload",Buffer.from("not a glb"),400);
  const custom=await attach(second,"upload",source);
  await model(custom.binding.model);
  assert.deepEqual(await readFile(rawMesh),source);
  const current=(await send("rig?asset="+second.asset)).rig;
  current.name="Оновлений B";
  const edited=await send("rig",{asset:second.asset,expected:custom.version,rig:current});
  assert.equal(edited.binding,null);
  assert.equal(edited.hasMesh,true);
  const rebound=await attach(edited,"previous");
  await model(rebound.binding.model);
}
assert.equal((await send("rig?asset="+first.asset)).binding.model,bound.binding.model);

const fx={schema:1,name:"Іскри A",preset:"sparks",color:"#efb561",rate:32,size:1,
          target:"object",instance:"lantern-a",bone:null,offset:[0,0,0],enabled:true};
const a=await send("effects",{name:fx.name,effect:fx});
const b=await send("effects",{name:"Іскри B",effect:{...fx,name:"Іскри B",instance:"lantern-b"}});
const newA=await send("effect",{asset:a.asset,expected:a.version,effect:{...fx,color:"#ff2828"}});
assert.equal((await send("effect?asset="+b.asset)).effect.color,fx.color);
assert.equal((await send("effect?asset="+a.asset+"&version="+a.version)).effect.color,fx.color);
const bad={...fx,target:"character",instance:"hero-a",bone:"unknown"};
await send("effect",{asset:a.asset,expected:newA.version,effect:bad},400);
await send("effect",{asset:b.asset,expected:b.version,effect:{...fx,name:"Іскри B",instance:"lantern-b",enabled:false}});
const exported=await send("effect-export",{asset:a.asset,version:newA.version});
const zip=await fetch(server+exported.url);
assert.equal(zip.status,200);
assert.equal(Buffer.from(await zip.arrayBuffer()).subarray(0,2).toString(),"PK");

const game=await send("assets",{name:"Ефекти в грі QA",stage:8});
await send("versions",{asset:game.asset,expected:null,action:"game",prompt:""});
const board=await send("state");
const entry=board.stages[7].assets.find(item=>item.id===game.asset).versions[0];
const project=await fetch(server+entry.url);
assert.equal(project.status,200);
if(gamePath) await writeFile(gamePath,Buffer.from(await project.arrayBuffer()));
console.log("Skin upload and rebind, revision isolation, VFX edits, validation, export and game packaging: OK");

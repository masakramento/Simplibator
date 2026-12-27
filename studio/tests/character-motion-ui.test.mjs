import test from "node:test";
import assert from "node:assert/strict";
import {compatibleMotionClips,createCharacterMotionState,hasPinnedMotionRig,officialMotionUrl} from "../web/character-motion-ui.mjs";
import {resolveAnimationSelection} from "../web/animation-selection.mjs";

const id=n=>String(n).padStart(32,"0");
const pending=()=>{let resolve,reject;const promise=new Promise((r,j)=>{resolve=r;reject=j;});return {promise,resolve,reject};};
const response=(character,other={})=>({character,rigs:[],clips:[],integration:{automaticCapture:false},...other});

test("switching character while loading cannot display another character's results",async()=>{
 let current={id:id(1),revision:id(11)};const first=pending(),updates=[];
 const state=createCharacterMotionState({character:()=>current,onCharacter:c=>updates.push(c),api:async path=>{
  if(path==="project-assets")return {assets:[]};
  if(path.includes(id(1)))return first.promise;
  return response(current);
 }});
 const initial=state.load();current={id:id(2),revision:id(22)};state.reset();await state.load();
 first.resolve(response({id:id(1),revision:id(12)}));assert.equal(await initial,false);
 assert.equal(state.data.character.id,id(2));assert.deepEqual(updates.map(c=>c.id),[id(2)]);
});

test("a delayed binding stays scoped to its original character and does not overwrite the next selection",async()=>{
 let current={id:id(1),revision:id(11)};const binding=pending(),calls=[];let updates=0;
 const state=createCharacterMotionState({character:()=>current,onCharacter:()=>updates++,api:(path,body)=>{calls.push({path,body});return binding.promise;}});
 const work=state.mutate("bind",{motionId:id(31),clip:{asset:id(41),version:id(42)},revision:"ignored"});
 current={id:id(2),revision:id(22)};state.reset();binding.resolve(response({id:id(1),revision:id(12)}));
 assert.equal(await work,false);assert.equal(updates,0);assert.equal(state.data,null);
 assert.equal(calls[0].path,"stages/characters/"+id(1)+"/motion/bind");assert.equal(calls[0].body.revision,id(11));
 assert.deepEqual(calls[0].body.clip,{asset:id(41),version:id(42)});
});

test("motion preparation retains video revisions and updates the selected character",async()=>{
 let current={id:id(1),revision:id(11)};
 const state=createCharacterMotionState({character:()=>current,onCharacter:c=>{current=c;},api:async(path,body)=>{
  if(path==="project-assets")return {assets:[{id:id(3),revision:id(4),mime:"video/mp4"},{id:id(5),revision:id(6),mime:"image/png"}]};
  return response({...current,revision:body?id(12):current.revision});
 }});
 await state.load();assert.equal(state.data.videos.length,1);
 await state.mutate("prepare",{asset:{asset:id(3),revision:id(4)},targetRig:{asset:id(7),revision:id(8)}});
 assert.equal(current.revision,id(12));assert.equal(state.data.videos[0].revision,id(4));assert.equal(state.busy,false);
});

test("only nonempty tracks on the selected skeleton are offered for binding",()=>{
 const clips=[{asset:id(1),rigId:id(5),trackCount:3},{asset:id(2),rigId:id(6),trackCount:3},{asset:id(3),rigId:id(5),trackCount:0}];
 assert.deepEqual(compatibleMotionClips(clips,{targetRig:{asset:id(5)}}).map(c=>c.asset),[id(1)]);
});

test("a linked animation preview requires its pinned skeleton revision, including after reload",()=>{
 const motion=JSON.parse(JSON.stringify({state:"bound",targetRig:{asset:id(5),revision:id(6)},binding:{clip:{asset:id(7),version:id(8)}}}));
 assert.equal(hasPinnedMotionRig([{asset:id(5),revision:id(6)}],motion),true);
 for(const rigs of [[],[{asset:id(5),revision:id(9)}],[{asset:id(4),revision:id(6)}]])
  assert.equal(hasPinnedMotionRig(rigs,motion),false);
 assert.equal(motion.binding.clip.version,id(8));
});

test("old request failures do not surface after character or revision changes",async()=>{
 for(const action of ["load","bind"]){
  for(const changed of [{id:id(2),revision:id(22)},{id:id(1),revision:id(12)}]){
   let current={id:id(1),revision:id(11)};const work=pending();
   const state=createCharacterMotionState({character:()=>current,onCharacter:()=>assert.fail("unexpected update"),api:path=>path==="project-assets"?Promise.resolve({assets:[]}):work.promise});
   const operation=action==="load"?state.load():state.mutate("bind",{});
   current=changed;work.reject(new Error("old request failure"));
   assert.equal(await operation,false);
  }
 }
});

test("a failure for the active character remains visible and releases the pending state",async()=>{
 const current={id:id(1),revision:id(11)};
 const state=createCharacterMotionState({character:()=>current,onCharacter:()=>assert.fail("unexpected update"),api:async()=>{throw new Error("request failure");}});
 await assert.rejects(state.mutate("bind",{}),/request failure/);
 assert.equal(state.busy,false);
});

test("a delayed response cannot restore an older revision after another character edit",async()=>{
 let current={id:id(1),revision:id(11)};const read=pending();let updates=0;
 const state=createCharacterMotionState({character:()=>current,onCharacter:()=>updates++,api:path=>path==="project-assets"?Promise.resolve({assets:[]}):read.promise});
 const loading=state.load();current={...current,revision:id(12)};
 read.resolve(response({id:id(1),revision:id(11)}));
 assert.equal(await loading,false);assert.equal(updates,0);assert.equal(state.data,null);assert.equal(state.busy,false);
});

test("official help links include Fab and reject foreign or credentialed URLs",()=>{
 for(const url of ["https://dev.epicgames.com/documentation/metahuman","https://www.fab.com/listings/example"])
  assert.equal(officialMotionUrl(url),url);
 for(const url of ["javascript:alert(1)","https://dev.epicgames.com.evil.example/help","http://www.fab.com/listings/example","https://name:password@www.fab.com/listings/example",undefined])
  assert.equal(officialMotionUrl(url),null);
});

test("deep links select the pinned historical version instead of the current clip",()=>{
 const clips=[{id:id(1),version:id(3),versions:[{id:id(2)},{id:id(3)}]}];
 assert.deepEqual(resolveAnimationSelection("?asset="+id(1)+"&version="+id(2),clips),{asset:id(1),version:id(2)});
 assert.equal(resolveAnimationSelection("",clips),null);
 for(const search of ["?asset="+id(1),"?asset="+id(9)+"&version="+id(2),"?asset="+id(1)+"&version="+id(9),"?asset="+id(1)+"&asset="+id(1)+"&version="+id(2),"?asset=../../other&version="+id(2)])
  assert.throws(()=>resolveAnimationSelection(search,clips),/animation_selection_/);
});

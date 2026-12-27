import test from 'node:test'
import assert from 'node:assert/strict'
import {makeRig,humanRig,addPoint,addBone,movePoint,removePoint,setLength,bindBone,nearest,validateRig} from '../web/rig-geometry.mjs'
import {pose,setKey,moveKey,removeKey,setSpeed,trackTime,playbackDuration,sampleTrack,setWorldEndpoints,reparentAt,addClip} from '../web/rig-animation.mjs'

const near=(a,b,eps=1e-7)=>assert.ok(Math.abs(a-b)<eps,`${a} != ${b}`)
const pointNear=(a,x,y)=>{near(a.x,x);near(a.y,y)}
function setup(){
  const rig=makeRig(), clip=rig.clips[0]
  const pts=[[0,0],[10,0],[20,0],[8,2],[8,9]].map(([x,y])=>addPoint(rig,x,y))
  const parent=addBone(rig,pts[0].id,pts[1].id), child=addBone(rig,pts[1].id,pts[2].id)
  const free=addBone(rig,pts[3].id,pts[4].id)
  return {rig,clip,pts,parent,child,free}
}
test('reusing a joint leaves the child independent until explicitly bound; snapping finds points and interiors',()=>{
  const {rig,parent,child,clip,pts}=setup()
  assert.notEqual(parent.color,child.color)
  assert.notEqual(parent.id,child.id)
  assert.equal(nearest(rig,10.2,0,1).id,pts[1].id)
  const snap=nearest(rig,4,.2,1);assert.equal(snap.id,parent.id);near(snap.t,.4)
  setKey(clip,parent.id,0,{angle:Math.PI/2,x:1})
  pointNear(pose(rig,clip.id,0)[child.id].a,10,0)
  bindBone(rig,child.id,parent.id)
  const childWorld=pose(rig,clip.id,0)[child.id]
  pointNear(childWorld.a,1,10);pointNear(childWorld.b,1,20)
  assert.throws(()=>bindBone(rig,parent.id,child.id));assert.equal(parent.parent,null)
})
test('changing a parent length follows the chosen point on the segment and holds independent bones',()=>{
  const {rig,parent,free,clip}=setup()
  bindBone(rig,free.id,parent.id,.5)
  setKey(clip,parent.id,0,{length:2})
  const p=pose(rig,clip.id,0)[free.id]
  pointNear(p.a,13,2);pointNear(p.b,13,9)
  setKey(clip,free.id,0,{length:.5});near(pose(rig,clip.id,0)[free.id].length,3.5)
})
test('detaching at a non-rest frame preserves coordinates; later parent motion no longer reaches it',()=>{
  const {rig,clip,parent,child}=setup()
  bindBone(rig,child.id,parent.id)
  setKey(clip,parent.id,.5,{angle:Math.PI/2,x:4,y:3})
  reparentAt(rig,clip.id,child.id,.5,null)
  const detached=pose(rig,clip.id,.5)[child.id]
  pointNear(detached.a,4,13);pointNear(detached.b,4,23)
  setKey(clip,parent.id,.5,{angle:-1,x:90});pointNear(pose(rig,clip.id,.5)[child.id].a,4,13)
})
test('changing the child speed advances only the local motion; parent remains on its own clock',()=>{
  const {rig,clip,parent,child,free}=setup()
  bindBone(rig,child.id,parent.id)
  for(const bone of [parent,child,free])setKey(clip,bone.id,2,{x:8})
  const before=pose(rig,clip.id,.5)
  setSpeed(clip,child.id,2)
  const after=pose(rig,clip.id,.5)
  assert.deepEqual(before[parent.id],after[parent.id]);assert.deepEqual(before[free.id],after[free.id])
  near(after[child.id].a.x,15.25)
  near(trackTime(clip,child.id,1),2)
  near(trackTime(clip,child.id,1.25),.5)
  clip.loop=false;near(trackTime(clip,child.id,9),2)
  setSpeed(clip,child.id,.25);near(trackTime(clip,child.id,4),1)
})
test('dragging posed endpoints records local deltas despite parent rotation and track speed',()=>{
  const {rig,clip,parent,child}=setup()
  bindBone(rig,child.id,parent.id);setKey(clip,parent.id,0,{angle:-2,x:6});setSpeed(clip,child.id,2)
  setWorldEndpoints(rig,clip.id,child.id,.4,{x:3,y:4},{x:9,y:12})
  const actual=pose(rig,clip.id,.4)[child.id]
  pointNear(actual.a,3,4);pointNear(actual.b,9,12)
  near(clip.tracks[child.id].keys[0].time,.8)
  near(sampleTrack(clip,child.id,.4).length,1)
})
test('the global timeline contains complete slow tracks and synchronizes mixed loop rates',()=>{
  const {clip,parent,child}=setup()
  setKey(clip,parent.id,2,{length:2});setKey(clip,child.id,2,{angle:1})
  setSpeed(clip,parent.id,.25);setSpeed(clip,child.id,1.1)
  const period=playbackDuration(clip)
  near(period,40);near(trackTime(clip,parent.id,period),2);near(trackTime(clip,child.id,period),2)
  clip.loop=false;near(playbackDuration(clip),8);near(sampleTrack(clip,parent.id,8).length,2)
})
test('rest dragging updates shared vertices and attached descendants; deleting a shared point also removes its tracks',()=>{
  const {rig,clip,pts,parent,child,free}=setup()
  bindBone(rig,child.id,parent.id)
  setLength(rig,parent.id,12)
  pointNear(pts[1],12,0);pointNear(pts[2],22,0)
  setLength(rig,parent.id,parent.defaultLength);pointNear(pts[2],20,0)
  movePoint(rig,pts[1].id,0,10);pointNear(pts[2],0,20)
  pointNear(pts[3],8,2)
  setKey(clip,parent.id,0,{x:12}); removePoint(rig,pts[1].id)
  assert.deepEqual(rig.bones.map(x=>x.id),[free.id])
  assert.deepEqual(clip.tracks,{})
  assert.equal(validateRig(rig),true)
})
test('key copy, move, delete and clip isolation persist through a JSON round trip',()=>{
  const {rig,clip,child}=setup()
  const other=addClip(rig,'Біг',4)
  setKey(clip,child.id,0,{length:2});moveKey(clip,child.id,0,1,true);moveKey(clip,child.id,1,2)
  removeKey(clip,child.id,0)
  assert.deepEqual(clip.tracks[child.id].keys.map(k=>k.time),[2])
  assert.deepEqual(other.tracks,{})
  const reloaded=JSON.parse(JSON.stringify(rig));validateRig(reloaded)
  assert.deepEqual(pose(rig,clip.id,.7),pose(reloaded,clip.id,.7))
  setSpeed(reloaded.clips[0],child.id,4)
  assert.equal(clip.tracks[child.id].speed,1)
})
test('demo uses valid distinct line colors, nonoverlapping identities and rejects corrupt geometry/keyframes',()=>{
  const a=humanRig(),b=humanRig()
  validateRig(a);validateRig(b)
  assert.equal(new Set(a.bones.map(x=>x.color)).size,a.bones.length)
  assert.notEqual(a.bones[0].id,b.bones[0].id)
  assert.throws(()=>setKey(a.clips[0],a.bones[0].id,3,{}))
  assert.throws(()=>setKey(a.clips[0],a.bones[0].id,0,{length:0}))
  const corrupted=structuredClone(a);corrupted.points[0].x=Infinity;assert.throws(()=>validateRig(corrupted))
  const invalid=structuredClone(b);invalid.bones[0].parent=invalid.bones[0].id;assert.throws(()=>validateRig(invalid))
})

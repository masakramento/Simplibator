import test from 'node:test'
import assert from 'node:assert/strict'
import {autoMap,effectiveDuration,removeKey,retargetClip,reverseClip,sampleClip,sampleTrack,setKey,trimClip} from '../web/animation-core.mjs'

const I=[0,0,0,1],zero=[0,0,0],one=[1,1,1]
const q=(axis,rad)=>[...axis.map(v=>v*Math.sin(rad/2)),Math.cos(rad/2)]
const bone=(id,name,parent,t,r=I)=>({id,name,parent,t,r,s:[...one],joint:true})
const rig=(id,bones)=>({id,name:id,bones})
const track=(bone,path,values,interpolation='LINEAR')=>({bone,path,times:[0,1],values,interpolation})
const clip=(rid,tracks)=>({id:'c',name:'Рух',rigId:rid,tracks,duration:1,fps:30,speed:1,loop:true,tags:['рух']})
const near=(a,b)=>assert.ok(Math.abs(a-b)<1e-6,`${a} != ${b}`)
const vector=(a,b)=>a.forEach((v,i)=>near(v,b[i]))
const quat=(a,b)=>near(Math.abs(a.reduce((s,v,i)=>s+v*b[i],0)),1)
function chain(id,names=['Hips','Spine'],scale=1){
  return rig(id,[bone('0',names[0],null,[0,scale,0]),bone('1',names[1],'0',[0,scale,0])])
}
test('rest TRS and independent per-channel speed share one clip loop, including end-pose scrubbing',()=>{
  const r=chain('a'),c=clip('a',[
    track('0','translation',[[0,1,0],[2,1,0]]),
    track('1','rotation',[I,q([1,0,0],Math.PI)])])
  c.speed=2;c.channelSpeeds={'1:rotation':.25}
  near(effectiveDuration(c),2)
  const mid=sampleClip(r,c,1)
  vector(mid['0'].t,[2,1,0]);quat(mid['1'].r,q([1,0,0],Math.PI/2))
  quat(sampleClip(r,c,2)['1'].r,q([1,0,0],Math.PI))
  quat(sampleClip(r,c,2.5)['1'].r,q([1,0,0],Math.PI/4))
  vector(sampleClip(r,null,0)['1'].s,one)
  mid['1'].t[0]=123;vector(r.bones[1].t,[0,1,0])
})
test('quaternion slerp chooses shortest hemisphere and cubic Hermite uses tangent units per second',()=>{
  quat(sampleTrack(track('0','rotation',[I,[0,0,0,-1]]),.5),I)
  const cubic=track('0','translation',[zero,zero,[1,0,0],[1,0,0],[2,0,0],zero],'CUBICSPLINE')
  cubic.times=[0,2]
  vector(sampleTrack(cubic,1),[1,0,0])
  const c=clip('a',[cubic]);c.duration=2
  for(const t of [0,.1,.5,.9,1])vector(sampleTrack(trimClip(c,.25,1.25).tracks[0],t),sampleTrack(cubic,t+.25))
  for(const t of [0,.2,1,1.8,2])vector(sampleTrack(reverseClip(c).tracks[0],t),sampleTrack(cubic,2-t))
})
test('reverse works for discontinuous STEP tracks, preserving original instantaneous keys and plateaus',()=>{
  const step=track('0','translation',[[0,0,0],[1,0,0],[2,0,0]],'STEP')
  step.times=[0,.25,1]
  const reversed=reverseClip(clip('a',[step])).tracks[0]
  for(const t of [0,.001,.5,.75,.76,1])vector(sampleTrack(reversed,t),sampleTrack(step,1-t))
})
test('mapping understands common prefixes, humanoid side aliases, never guesses between ambiguous candidates',()=>{
  const src=rig('a',[bone('0','mixamorig:Hips',null,zero),bone('1','mixamorig:LeftUpLeg','0',[-1,-1,0]),
    bone('2','mixamorig:RightForeArm','0',[1,0,0]),bone('3','Tail','0',zero)])
  const dst=rig('b',[bone('a','pelvis',null,zero),bone('b','thigh.L','a',zero),bone('c','lowerarm_r','a',zero),
    bone('d','Tail','a',zero),bone('e','Tail','a',zero)])
  assert.deepEqual({...autoMap(src,dst)},{0:'a',1:'b',2:'c'})
})
test('retargeted rest retains target bone offsets and orientations, including an unmatched intermediate parent',()=>{
  const src=chain('s')
  const dst=rig('t',[bone('p','pelvis',null,[2,2,1],q([1,0,0],.3)),
    bone('helper','spacer','p',[0,.2,0],q([0,0,1],.5)),bone('c','Spine','helper',[0,1,0],q([0,1,0],-.7))])
  const {clip:c}=retargetClip(src,dst,clip('s',[track('1','rotation',[I,I])]),{'0':'p','1':'c'})
  const result=sampleClip(dst,c,.7)
  for(const b of dst.bones){vector(result[b.id].t,b.t);quat(result[b.id].r,b.r);vector(result[b.id].s,b.s)}
})
test('rest-rolled child receives the same rotation delta in world space',()=>{
  const src=chain('s'),roll=q([1,0,0],Math.PI/2)
  const dst=rig('t',[bone('p','pelvis',null,[0,1,0]),bone('c','Spine','p',[0,1,0],roll)])
  const turn=q([0,0,1],Math.PI/2)
  const c=retargetClip(src,dst,clip('s',[track('1','rotation',[I,turn])]),{'0':'p','1':'c'}).clip
  // rotZ(90) * rotX(90)
  quat(sampleClip(dst,c,1)['c'].r,[.5,.5,.5,.5])
})
test('mapped parent and child rotate once each; animated unmapped source helper is inherited by a mapped child',()=>{
  const src=rig('s',[bone('0','hips',null,zero),bone('h','helper','0',[0,1,0]),
    bone('1','head','h',[0,1,0])])
  const dst=chain('t',['hips','head'])
  const c=clip('s',[track('0','rotation',[I,q([0,1,0],.8)]),track('h','rotation',[I,q([1,0,0],.6)])])
  const o=retargetClip(src,dst,c,{'0':'0','1':'1'})
  const end=sampleClip(dst,o.clip,1)
  quat(end['0'].r,q([0,1,0],.8));quat(end['1'].r,q([1,0,0],.6))
  assert.ok(o.warnings.some(msg=>msg.includes('helper')))
})
test('root motion modes preserve world units or scale by skeleton size, retaining vertical jumps in place',()=>{
  const src=chain('s'),dst=chain('d',['pelvis','spine'],2)
  const c=clip('s',[track('0','translation',[[0,1,0],[3,2,1]])])
  for(const [mode,want] of [['scaled',[6,4,2]],['copy',[3,3,1]],['inPlace',[0,4,0]]]){
    const o=retargetClip(src,dst,c,autoMap(src,dst),{rootMotion:mode})
    near(o.scaleRatio,2);vector(sampleClip(dst,o.clip,1)['0'].t,want)
  }
})
test('same rig transfer keeps exact tracks and independent ids, edits preserve unrelated data',()=>{
  const src=chain('s'),c=clip('s',[track('0','rotation',[I,q([1,0,0],1)])])
  const before=structuredClone(c),derived=retargetClip(src,src,c).clip
  assert.deepEqual(derived.tracks,c.tracks);assert.notEqual(derived.id,c.id)
  derived.tags.push('копія');derived.tracks[0].values[0][0]=.5
  const next=setKey(c,'1','scale',.3,[2,1,1])
  assert.equal(next.tracks.length,2);assert.deepEqual(removeKey(next,'1','scale',.3),before)
  assert.deepEqual(c,before)
  assert.throws(()=>retargetClip(src,src,c,{'0':'0','1':'0'}))
})
test('anatomical landmark frames align root movement when the target faces another direction',()=>{
  const src=rig('s',[
    bone('0','hips',null,[0,1,0]),bone('1','head','0',[0,1,0]),
    bone('2','LeftArm','0',[-.4,.8,0]),bone('3','RightArm','0',[.4,.8,0])])
  const dst=structuredClone(src);dst.id='t';dst.bones[0].r=q([0,1,0],Math.PI/2)
  const motion=clip('s',[track('0','translation',[[0,1,0],[0,1,2]])])
  const result=retargetClip(src,dst,motion,autoMap(src,dst))
  vector(sampleClip(dst,result.clip,1)['0'].t,[2,1,0])
})
test('world-aligned root translation under a scaled target helper converts back into local metres',()=>{
  const src=chain('s'),dst=rig('d',[
    {...bone('8','Model',null,[10,0,0],q([0,1,0],Math.PI/2)),s:[2,2,2]},
    bone('0','hips','8',[0,1,0]),bone('1','spine','0',[0,1,0])])
  const motion=clip('s',[track('0','translation',[[0,1,0],[2,1,0]])])
  const {clip:c}=retargetClip(src,dst,motion,{'0':'0','1':'1'},{rootMotion:'copy'})
  vector(sampleClip(dst,c,1)['0'].t,[0,1,1])
})
test('retargeting preserves the timing of motion after a STEP plateau to within one bake frame',()=>{
  const src=chain('s'),dst=chain('d',['hips','spine'],2)
  const ch=track('1','rotation',[I,q([1,0,0],Math.PI/2),I],'STEP');ch.times=[0,.5,1]
  const c=retargetClip(src,dst,clip('s',[ch])).clip
  quat(sampleClip(dst,c,.4)['1'].r,I)
  quat(sampleClip(dst,c,.51)['1'].r,q([1,0,0],Math.PI/2))
})

import {along,bindBone,distance,orderBones,requireRig,restMap,rotate,uid} from './rig-geometry.mjs'

const EPS=1e-7
const identity=()=>({x:0,y:0,angle:0,length:1})
const channels=['x','y','angle','length']

export function addClip(rig,name,duration=2){
  requireRig(typeof name==='string'&&name.trim().length>0&&name.length<=100,'Введіть назву анімації.')
  requireRig(Number.isFinite(duration)&&duration>=0.01&&duration<=300,'Тривалість має бути більшою за нуль.')
  const clip={id:uid(),name,duration,loop:true,tracks:{}};rig.clips.push(clip);return clip
}
export function getTrack(clip,id){
  requireRig(typeof id==='string' && !['__proto__','constructor','prototype'].includes(id),'Неприпустимий ID.')
  if(!Object.hasOwn(clip.tracks,id))clip.tracks[id]={speed:1,keys:[]}
  return clip.tracks[id]
}
export function setSpeed(clip,id,speed){
  requireRig(Number.isFinite(speed)&&speed>=0.25&&speed<=4,'Швидкість має бути від 0,25× до 4×.')
  getTrack(clip,id).speed=speed
}
export function playbackDuration(clip){
  const speeds=Object.values(clip.tracks).filter(t=>t.keys.length).map(t=>t.speed)
  const once=clip.duration/Math.min(1,...speeds)
  if(!clip.loop)return once
  // All slider stops are multiples of 1/20. Find the first time at which
  // all independent tracks and the unscaled clip have completed whole cycles.
  const gcd=(a,b)=>b?gcd(b,a%b):a
  let divisor=20
  for(const speed of speeds){
    const tick=speed*20
    if(Math.abs(tick-Math.round(tick))>EPS)return once
    divisor=gcd(divisor,Math.round(tick))
  }
  return clip.duration*20/divisor
}
export function trackTime(clip,id,playhead){
  requireRig(Number.isFinite(playhead),'Перевірте час відтворення.')
  const local=Math.max(0,playhead)*(clip.tracks[id]?.speed??1)
  if(!clip.loop)return Math.min(local,clip.duration)
  const phase=local%clip.duration
  // At the end marker the final key stays selectable, including on looping clips.
  return local>0&&Math.abs(phase)<EPS?clip.duration:phase
}
function sampleLocal(clip,id,time){
  const keys=clip.tracks[id]?.keys
  if(!keys?.length)return identity()
  const idx=keys.findIndex(k=>k.time>=time)
  const end=idx<0?keys.at(-1):keys[idx]
  if(idx<0||Math.abs(end.time-time)<EPS)return Object.fromEntries(channels.map(k=>[k,end[k]]))
  const start=idx===0?{time:0,...identity()}:keys[idx-1]
  const ratio=Math.max(0,Math.min(1,(time-start.time)/(end.time-start.time)))
  const s=ratio*ratio*(3-2*ratio)
  return Object.fromEntries(channels.map(k=>[k,start[k]+(end[k]-start[k])*s]))
}
export function sampleTrack(clip,id,time){
  return sampleLocal(clip,id,trackTime(clip,id,time))
}
export function setKey(clip,id,time,values={}){
  requireRig(Number.isFinite(time)&&time>=0&&time<=clip.duration,'Ключ має бути в межах анімації.')
  const key={...sampleLocal(clip,id,time)}
  for(const c of channels)if(Object.hasOwn(values,c))key[c]=values[c]
  requireRig(channels.every(c=>Number.isFinite(key[c]))&&Math.abs(key.x)<=1e5&&Math.abs(key.y)<=1e5&&Math.abs(key.angle)<=1000&&key.length>=0.001&&key.length<=300000,'Неприпустимі координати, кут або довжина ключа.')
  const track=getTrack(clip,id)
  key.time=time;track.keys=track.keys.filter(k=>Math.abs(k.time-time)>EPS)
  track.keys.push(key);track.keys.sort((a,b)=>a.time-b.time);return key
}
export function removeKey(clip,id,time){
  const tr=clip.tracks[id];if(tr)tr.keys=tr.keys.filter(k=>Math.abs(k.time-time)>EPS)
}
export function moveKey(clip,id,oldTime,newTime,copy=false){
  const key=clip.tracks[id]?.keys.find(k=>Math.abs(k.time-oldTime)<=EPS)
  requireRig(key,'Ключ не знайдено.')
  if(Math.abs(newTime-oldTime)<=EPS)return key
  const result=setKey(clip,id,newTime,key)
  if(!copy)removeKey(clip,id,oldTime)
  return result
}
function attachment(bone,rest,world){
  if(bone.parent===null)return {pivot:rest.get(bone.id).a,rotation:0}
  const source=rest.get(bone.parent), parent=world[bone.parent]
  const from=along(source.a,source.b,bone.anchor),to=along(parent.a,parent.b,bone.anchor)
  const head=rest.get(bone.id).a, rotation=parent.angle-source.angle
  const offset=rotate(head.x-from.x,head.y-from.y,rotation)
  return {pivot:{x:to.x+offset.x,y:to.y+offset.y},rotation}
}
export function pose(rig,clipId=null,time=0){
  const rest=restMap(rig),world=Object.create(null)
  const clip=rig.clips.find(c=>c.id===clipId)
  for(const bone of orderBones(rig.bones)){
    const {pivot,rotation}=attachment(bone,rest,world)
    const sample=clip?sampleTrack(clip,bone.id,time):identity()
    const translation=rotate(sample.x,sample.y,rotation), a={x:pivot.x+translation.x,y:pivot.y+translation.y}
    const original=rest.get(bone.id),angle=original.angle+rotation+sample.angle,length=original.length*sample.length
    world[bone.id]={a,b:{x:a.x+length*Math.cos(angle),y:a.y+length*Math.sin(angle)},angle,length}
  }
  return world
}
export function setWorldEndpoints(rig,clipId,boneId,time,a,b){
  const clip=rig.clips.find(c=>c.id===clipId),bone=rig.bones.find(b=>b.id===boneId)
  requireRig(clip&&bone&&distance(a,b)>EPS,'Для запису ключа потрібна кістка ненульової довжини та анімація.')
  const rest=restMap(rig),world=pose(rig,clipId,time),{pivot,rotation}=attachment(bone,rest,world)
  const delta=rotate(a.x-pivot.x,a.y-pivot.y,-rotation),original=rest.get(boneId)
  let angle=Math.atan2(b.y-a.y,b.x-a.x)-original.angle-rotation
  // Keep multi-turn edits continuous across atan2's +/-π boundary.
  angle+=Math.round((sampleTrack(clip,boneId,time).angle-angle)/(Math.PI*2))*Math.PI*2
  return setKey(clip,boneId,trackTime(clip,boneId,time),{...delta,angle,length:distance(a,b)/original.length})
}
export function reparentAt(rig,clipId,id,time,parentId,anchor=1){
  const before=pose(rig,clipId,time)[id]
  requireRig(before,'Лінію не знайдено.')
  bindBone(rig,id,parentId,anchor)
  const after=pose(rig,clipId,time)[id]
  if(clipId && (distance(before.a,after.a)>EPS||distance(before.b,after.b)>EPS)){
    setWorldEndpoints(rig,clipId,id,time,before.a,before.b)
  }
}

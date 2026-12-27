import {orderBones} from './rig-links.mjs'
export {bindBone,orderBones} from './rig-links.mjs'

const MIN_LENGTH = 0.001
const colors = ['#0F766E','#D45B37','#3775D1','#AE56A0','#C98C19','#537C36','#885DC6','#C64267','#168EA8','#8A5C3E','#6482B6','#995F78']
export const uid = () => crypto.randomUUID()
export const distance = (a,b) => Math.hypot(b.x-a.x,b.y-a.y)
const direction = (a,b) => Math.atan2(b.y-a.y,b.x-a.x)
export const rotate = (x,y,angle) => ({x:x*Math.cos(angle)-y*Math.sin(angle),y:x*Math.sin(angle)+y*Math.cos(angle)})
export const along = (a,b,t) => ({x:a.x+(b.x-a.x)*t,y:a.y+(b.y-a.y)*t})
export function requireRig(condition,message) { if(!condition) throw new Error(message) }
const coordinate = value => Number.isFinite(value) && Math.abs(value)<=1e5
const validId = value => typeof value==='string' && /^[A-Za-z0-9_-]{1,100}$/.test(value) && !['__proto__','prototype','constructor'].includes(value)
const named = value => typeof value==='string' && value.trim().length>0 && value.length<=100
function nextColor(bones){
  const used=new Set(bones.map(b=>b.color.toLowerCase()))
  const available=colors.find(c=>!used.has(c.toLowerCase()))
  if(available)return available
  for(let i=bones.length;;i++){
    const hue=(i*137.507764)%360, saturation=0.62, lightness=0.43+(i%3)*0.04
    const channel=n=>{
      const k=(n+hue/30)%12
      return Math.round(255*(lightness-saturation*Math.min(lightness,1-lightness)*Math.max(-1,Math.min(k-3,9-k,1))))
    }
    const color='#'+[0,8,4].map(n=>channel(n).toString(16).padStart(2,'0')).join('')
    if(!used.has(color))return color
  }
}
export function makeRig(name='Новий скелет') {
  requireRig(named(name),'Введіть назву скелета.')
  return {schema:1,name,points:[],bones:[],clips:[{id:uid(),name:'Рух',duration:2,loop:true,tracks:{}}]}
}
export function addPoint(rig,x,y) {
  requireRig(coordinate(x)&&coordinate(y),'Координати мають бути скінченними числами.')
  const point={id:uid(),x,y}; rig.points.push(point); return point
}
export function addBone(rig,a,b,name) {
  const first=rig.points.find(p=>p.id===a), last=rig.points.find(p=>p.id===b)
  requireRig(first&&last&&distance(first,last)>=MIN_LENGTH,'Виберіть дві різні точки.')
  const idx=rig.bones.length, chosenName=name??('Лінія '+(idx+1))
  requireRig(named(chosenName),'Введіть назву лінії.')
  const bone={id:uid(),a,b,name:chosenName,color:nextColor(rig.bones),parent:null,anchor:1,defaultLength:distance(first,last)}
  rig.bones.push(bone); return bone
}
export function restMap(rig) {
  const points=new Map(rig.points.map(p=>[p.id,p]))
  return new Map(rig.bones.map(bone=>{
    const a=points.get(bone.a), b=points.get(bone.b)
    return [bone.id,{a,b,angle:direction(a,b),length:distance(a,b)}]
  }))
}
export function movePoint(rig,id,x,y) {
  const target=rig.points.find(p=>p.id===id)
  requireRig(target&&coordinate(x)&&coordinate(y),'Неприпустимі координати точки.')
  const rest=restMap(rig), changes=new Map([[id,{x,y}]])
  const ordered=orderBones(rig.bones)
  // A shared rest vertex always has one position. Explicit moves take precedence
  // when several attached branches meet at that vertex.
  for(const bone of ordered){
    if(bone.parent===null)continue
    const parent=rest.get(bone.parent)
    const a=changes.get(parent.a.id), b=changes.get(parent.b.id)
    if(!a&&!b)continue
    const newA=a??parent.a,newB=b??parent.b,oldAnchor=along(parent.a,parent.b,bone.anchor)
    const newAnchor=along(newA,newB,bone.anchor), angle=direction(newA,newB)-parent.angle
    const child=rest.get(bone.id)
    for(const pt of [child.a,child.b]){
      if(changes.has(pt.id)||pt.id===parent.a.id||pt.id===parent.b.id)continue
      const offset=rotate(pt.x-oldAnchor.x,pt.y-oldAnchor.y,angle)
      changes.set(pt.id,{x:newAnchor.x+offset.x,y:newAnchor.y+offset.y})
    }
  }
  for(const {a,b} of rest.values())requireRig(distance(changes.get(a.id)??a,changes.get(b.id)??b)>=MIN_LENGTH,'Лінія має зберігати ненульову довжину.')
  for(const p of rig.points)if(changes.has(p.id))Object.assign(p,changes.get(p.id))
}
export function setLength(rig,id,length) {
  requireRig(Number.isFinite(length)&&length>=MIN_LENGTH,'Довжина повинна бути більшою за нуль.')
  const bone=rig.bones.find(b=>b.id===id);requireRig(bone,'Лінію не знайдено.')
  const {a,b,length:original}=restMap(rig).get(id)
  movePoint(rig,b.id,a.x+(b.x-a.x)*length/original,a.y+(b.y-a.y)*length/original)
}
export function removeBone(rig,id) {
  for(const b of rig.bones)if(b.parent===id)b.parent=null
  rig.bones=rig.bones.filter(b=>b.id!==id)
  for(const clip of rig.clips)delete clip.tracks[id]
}
export function removePoint(rig,id) {
  for(const b of rig.bones.filter(b=>b.a===id||b.b===id))removeBone(rig,b.id)
  rig.points=rig.points.filter(p=>p.id!==id)
}
export function nearest(rig,x,y,radius) {
  let best=null, limit=radius
  for(const p of rig.points){const d=Math.hypot(x-p.x,y-p.y);if(d<=limit){limit=d;best={type:'point',id:p.id,x:p.x,y:p.y,t:0}}}
  if(best)return best
  for(const [id,{a,b,length}] of restMap(rig)){
    const t=Math.max(0,Math.min(1,((x-a.x)*(b.x-a.x)+(y-a.y)*(b.y-a.y))/(length*length)))
    const p=along(a,b,t), d=Math.hypot(x-p.x,y-p.y)
    if(d<=limit){limit=d;best={type:'bone',id,...p,t}}
  }
  return best
}
export function validateRig(rig) {
  requireRig(rig&&rig.schema===1&&named(rig.name),'Невідомий формат або назва скелета.')
  for(const group of [rig.points,rig.bones,rig.clips]){
    requireRig(Array.isArray(group),'Дані скелета пошкоджено.')
    const ids=new Set()
    for(const item of group){requireRig(item&&validId(item.id)&&!ids.has(item.id),'Недійсний або повторний ID.');ids.add(item.id)}
  }
  const points=new Map(rig.points.map(p=>[p.id,p])),bones=new Set(rig.bones.map(b=>b.id))
  for(const p of rig.points)requireRig(coordinate(p.x)&&coordinate(p.y),'Неприпустимі координати.')
  for(const b of rig.bones){
    requireRig(named(b.name)&&/^#[a-f\d]{6}$/i.test(b.color),'Перевірте назву й колір кістки.')
    requireRig(points.has(b.a)&&points.has(b.b)&&distance(points.get(b.a),points.get(b.b))>=MIN_LENGTH,'Неправильні кінці кістки.')
    requireRig(Number.isFinite(b.defaultLength)&&b.defaultLength>=MIN_LENGTH&&b.defaultLength<=300000,'Неправильна стандартна довжина.')
    requireRig((b.parent===null||bones.has(b.parent))&&Number.isFinite(b.anchor)&&b.anchor>=0&&b.anchor<=1,'Неправильна прив’язка.')
  }
  orderBones(rig.bones)
  requireRig(rig.clips.length>0,'Потрібна щонайменше одна анімація.')
  for(const clip of rig.clips){
    requireRig(named(clip.name)&&Number.isFinite(clip.duration)&&clip.duration>=0.01&&clip.duration<=300&&typeof clip.loop==='boolean'&&clip.tracks&&typeof clip.tracks==='object'&&!Array.isArray(clip.tracks),'Перевірте параметри анімації.')
    for(const [id,tr] of Object.entries(clip.tracks)){
      requireRig(bones.has(id)&&tr&&Number.isFinite(tr.speed)&&tr.speed>=0.25&&tr.speed<=4&&Array.isArray(tr.keys),'Неправильна доріжка анімації.')
      let last=-1
      for(const k of tr.keys){
        requireRig(k&&Number.isFinite(k.time)&&k.time>=0&&k.time<=clip.duration&&k.time>last&&coordinate(k.x)&&coordinate(k.y)&&Number.isFinite(k.angle)&&Math.abs(k.angle)<=1000&&Number.isFinite(k.length)&&k.length>=0.001&&k.length<=300000,'Неправильні ключові кадри.')
        last=k.time
      }
    }
  }
  return true
}
export function humanRig() {
  const rig=makeRig('Людський скелет'), joints={}
  function joint(name,x,y){joints[name]=addPoint(rig,x,y).id}
  for(const [name,x,y] of [['hips',300,242],['chest',300,142],['neck',300,113],['head',300,63]])joint(name,x,y)
  function limb(name,a,b,parent=null,anchor=1){
    const bone=addBone(rig,joints[a],joints[b],name);bone.parent=parent?.id??null;bone.anchor=anchor;return bone
  }
  const trunk=limb('Хребет','hips','chest'), neck=limb('Шия','chest','neck',trunk)
  limb('Голова','neck','head',neck)
  let waving
  for(const [tag,sign,side] of [['L',-1,'ліва'],['R',1,'права']]){
    for(const [name,dx,y] of [['shoulder',50,143],['elbow',89,191],['hand',115,238],['hip',22,246],['knee',34,315],['foot',44,386]]){
      joint(tag+name,300+dx*sign,y)
    }
    const collar=limb('Ключиця '+side,'chest',tag+'shoulder',trunk)
    const arm=limb('Плече '+side,tag+'shoulder',tag+'elbow',collar)
    const forearm=limb('Передпліччя '+side,tag+'elbow',tag+'hand',arm)
    const hip=limb('Таз '+side,'hips',tag+'hip',trunk,0)
    const thigh=limb('Стегно '+side,tag+'hip',tag+'knee',hip)
    limb('Гомілка '+side,tag+'knee',tag+'foot',thigh)
    if(sign===1)waving=forearm
  }
  const clip=rig.clips[0];clip.name='Жест руки'
  clip.tracks[waving.id]={speed:1,keys:[0,1,2].map((time,i)=>({time,x:0,y:0,angle:i===1?-0.9:0,length:1}))}
  return rig
}

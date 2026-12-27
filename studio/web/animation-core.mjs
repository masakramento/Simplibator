// glTF local TRS, XYZW quaternions, metres. No renderer or DOM dependencies.
const EPS = 1e-9
const properties = {translation:'t', rotation:'r', scale:'s'}
const identity = [0,0,0,1]
const ones = [1,1,1]
const zero = [0,0,0]
const clamp = (x,min,max) => Math.min(max,Math.max(min,x))
const copy = value => structuredClone(value)
const uid = () => crypto.randomUUID()
const dot = (a,b) => a.reduce((s,v,i)=>s+v*b[i],0)
const add = (a,b) => a.map((v,i)=>v+b[i])
const sub = (a,b) => a.map((v,i)=>v-b[i])
const mul = (a,k) => a.map(v=>v*k)
const mix = (a,b,t) => a.map((v,i)=>v+(b[i]-v)*t)
const cross = (a,b) => [a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]]
function ensure(ok,message){if(!ok)throw new Error(message)}
function norm(v){const d=Math.hypot(...v);ensure(d>EPS,'Нульовий напрямок або кватерніон.');return mul(v,1/d)}
function quaternion(q){return norm(q)}
function inverse(q){return [-q[0],-q[1],-q[2],q[3]]}
function product(a,b) {
  const [x,y,z,w]=a,[i,j,k,l]=b
  return [w*i+x*l+y*k-z*j,w*j-x*k+y*l+z*i,w*k+x*j-y*i+z*l,w*l-x*i-y*j-z*k]
}
function rotate(q,v){return product(product(q,[...v,0]),inverse(q)).slice(0,3)}
function slerp(a,b,t){
  a=quaternion(a);b=quaternion(b)
  let c=dot(a,b)
  if(c<0){b=mul(b,-1);c=-c}
  if(c>0.9995)return quaternion(mix(a,b,t))
  const angle=Math.acos(clamp(c,-1,1)),den=Math.sin(angle)
  return add(mul(a,Math.sin((1-t)*angle)/den),mul(b,Math.sin(t*angle)/den))
}
function trs(b){return {t:[...(b.t??zero)],r:quaternion(b.r??identity),s:[...(b.s??ones)]}}
function valueAt(ch,i){return ch.values[ch.interpolation==='CUBICSPLINE'?i*3+1:i]}
function segment(times,t){
  let lo=0,hi=times.length
  while(lo<hi){const mid=(lo+hi)>>>1;if(times[mid]<=t)lo=mid+1;else hi=mid}
  return lo-1
}
function cubic(ch,i,t){
  const dt=ch.times[i+1]-ch.times[i],u=(t-ch.times[i])/dt,u2=u*u,u3=u2*u
  const a=valueAt(ch,i),b=valueAt(ch,i+1),out=ch.values[i*3+2],inc=ch.values[(i+1)*3]
  const value=a.map((v,k)=>(2*u3-3*u2+1)*v+(u3-2*u2+u)*dt*out[k]+(-2*u3+3*u2)*b[k]+(u3-u2)*dt*inc[k])
  const tangent=a.map((v,k)=>((6*u2-6*u)*v+(-6*u2+6*u)*b[k])/dt+(3*u2-4*u+1)*out[k]+(3*u2-2*u)*inc[k])
  return {value,tangent}
}
export function sampleTrack(track,t){
  const {times,path}=track
  ensure(times.length>0,'Порожня доріжка анімації.')
  const i=segment(times,t)
  let value
  if(i<0 || i===times.length-1 || t===times[i] || track.interpolation==='STEP'){
    value=[...valueAt(track,Math.max(i,0))]
  }else if(track.interpolation==='CUBICSPLINE'){
    value=cubic(track,i,t).value
  }else{
    const u=(t-times[i])/(times[i+1]-times[i])
    value=(path==='rotation'?slerp:mix)(valueAt(track,i),valueAt(track,i+1),u)
  }
  return path==='rotation'?quaternion(value):value
}
function rate(n){ensure(Number.isFinite(n)&&n>0,'Швидкість має бути додатною.');return n}
const keyOf = ch => ch.bone+':'+ch.path
export function effectiveDuration(clip,options={}){
  const global=rate(options.speed??clip.speed??1)
  const speeds=options.channelSpeeds??clip.channelSpeeds??{}
  let slowest=Infinity
  for(const ch of clip.tracks)slowest=Math.min(slowest,rate(speeds[keyOf(ch)]??1))
  return clip.duration/(global*(slowest===Infinity?1:slowest))
}
export function sampleClip(rig,clip,time,options={}){
  const state=Object.create(null)
  for(const b of rig.bones)state[b.id]=trs(b)
  if(!clip)return state
  const duration=effectiveDuration(clip,options),loop=options.loop??clip.loop
  let t=Math.max(0,time)
  if(loop&&duration>0&&t>duration)t%=duration
  else t=Math.min(t,duration)
  const global=options.speed??clip.speed??1,speeds=options.channelSpeeds??clip.channelSpeeds??{}
  for(const ch of clip.tracks){
    if(state[ch.bone]&&Object.hasOwn(properties,ch.path)&&ch.times.length){
      const local=Math.min(clip.duration,t*global*(speeds[keyOf(ch)]??1))
      state[ch.bone][properties[ch.path]]=sampleTrack(ch,local)
    }
  }
  return state
}

function cubicAtBoundary(ch,t){
  const exact=ch.times.indexOf(t)
  if(exact>=0)return ch.values.slice(exact*3,exact*3+3).map(v=>[...v])
  const i=segment(ch.times,t)
  if(i<0||i>=ch.times.length-1){
    const v=sampleTrack(ch,t),z=mul(v,0);return [z,v,[...z]]
  }
  const {value,tangent}=cubic(ch,i,t)
  return [tangent,value,[...tangent]]
}
function cutTrack(ch,start,end,fps){
  const knots=new Set([start,end,...ch.times.filter(t=>t>start&&t<end)])
  let interpolation=ch.interpolation??'LINEAR'
  // Normalized quaternion Hermite is not closed under subdivision at arbitrary
  // boundaries. Sample that one channel at the declared frame rate.
  if(interpolation==='CUBICSPLINE'&&ch.path==='rotation'&&[start,end].some(t=>!ch.times.includes(t))){
    interpolation='LINEAR'
    for(let i=1;start+i/fps<end;i++)knots.add(start+i/fps)
  }
  const times=[...knots].sort((a,b)=>a-b)
  const values=interpolation==='CUBICSPLINE'?times.flatMap(t=>cubicAtBoundary(ch,t)):times.map(t=>sampleTrack(ch,t))
  if(interpolation==='CUBICSPLINE'){
    for(let i=1;i<times.length;i++)if(times[i]<=ch.times[0]||times[i-1]>=ch.times.at(-1)){
      values[(i-1)*3+2]=mul(values[(i-1)*3+1],0);values[i*3]=mul(values[i*3+1],0)
    }
  }
  return {...ch,times:times.map(t=>t-start),values,interpolation}
}
export function trimClip(clip,start,end){
  ensure(Number.isFinite(start)&&Number.isFinite(end)&&start>=0&&end<=clip.duration&&start<end,'Перевірте початок і кінець обрізання.')
  const out=copy(clip)
  out.tracks=out.tracks.map(ch=>cutTrack(ch,start,end,clamp(out.fps||30,1,120)))
  out.duration=end-start
  return out
}
function nextFloat(n){
  const f=new Float32Array([n]),u=new Uint32Array(f.buffer)
  if(f[0]<=n)u[0]++
  return f[0]
}
export function reverseClip(clip){
  const out=copy(clip)
  out.tracks=out.tracks.map(ch=>{
    const times=[],values=[],original=ch.times
    for(let i=original.length-1;i>=0;i--){
      const t=clip.duration-original[i]
      times.push(t)
      if(ch.interpolation==='CUBICSPLINE'){
        values.push(mul(ch.values[3*i+2],-1),[...valueAt(ch,i)],mul(ch.values[3*i],-1))
      }else{
        values.push([...valueAt(ch,i)])
        if(ch.interpolation==='STEP'&&i>0){
          // Reversed steps are left-continuous; one Float32 tick preserves
          // the knot value and the plateau on the far side in a glTF sampler.
          const next=nextFloat(t)
          if(next<clip.duration-original[i-1]){times.push(next);values.push([...valueAt(ch,i-1)])}
        }
      }
    }
    return {...ch,times,values}
  })
  return out
}
export function setKey(clip,bone,path,time,value){
  ensure(Object.hasOwn(properties,path)&&Array.isArray(value)&&value.length===(path==='rotation'?4:3)&&value.every(Number.isFinite),'Некоректне значення ключа.')
  ensure(Number.isFinite(time)&&time>=0,'Час ключа повинен бути невід’ємним.')
  const out=copy(clip),v=path==='rotation'?quaternion(value):[...value]
  let ch=out.tracks.find(x=>x.bone===bone&&x.path===path)
  if(!ch){ch={bone,path,times:[],values:[],interpolation:'LINEAR'};out.tracks.push(ch)}
  let i=ch.times.findIndex(t=>Math.abs(t-time)<1e-7)
  if(i<0){
    i=segment(ch.times,time)+1
    if(ch.interpolation==='CUBICSPLINE'){
      const tangents=cubicAtBoundary(ch,time);ch.values.splice(3*i,0,tangents[0],v,tangents[2])
    }else ch.values.splice(i,0,v)
    ch.times.splice(i,0,time)
  }else ch.values[ch.interpolation==='CUBICSPLINE'?i*3+1:i]=v
  out.duration=Math.max(out.duration,time)
  return out
}
export function removeKey(clip,bone,path,time){
  const out=copy(clip),ch=out.tracks.find(x=>x.bone===bone&&x.path===path)
  const i=ch?.times.findIndex(t=>Math.abs(t-time)<1e-7)??-1
  if(i>=0){
    const stride=ch.interpolation==='CUBICSPLINE'?3:1
    ch.times.splice(i,1);ch.values.splice(stride*i,stride)
    if(!ch.times.length){
      out.tracks=out.tracks.filter(x=>x!==ch)
      if(out.channelSpeeds)delete out.channelSpeeds[keyOf(ch)]
    }
  }
  return out
}

function canonicalName(raw){
  let name=String(raw??'').split(/[|:]/).at(-1)
    .replace(/^mixamorig\d*[_\-.]?/i,'').replace(/^j[_\-.]bip[_\-.][cC]?[_\-.]?/i,'')
    .replace(/([a-z])([A-Z])/g,'$1_$2').toLowerCase()
  let side=''
  if(/left|(?:^|[._\- ])l(?:$|[._\- ])/.test(name))side='l'
  if(/right|(?:^|[._\- ])r(?:$|[._\- ])/.test(name))side='r'
  name=name.replace(/left|right/g,'').replace(/(^|[._\- ])(?:l|r)(?=$|[._\- ])/g,'$1').replace(/[^a-zа-яіїєґ\d]/gu,'')
  const aliases={pelvis:'hips',hip:'hips',upperleg:'thigh',upleg:'thigh',leg:'shin',lowerleg:'shin',calf:'shin',
    upperarm:'arm',lowerarm:'forearm',clavicle:'shoulder',collar:'shoulder',wrist:'hand',ankle:'foot',toebase:'toe',
    stomach:'spine',torso:'chest'}
  name=name.replace(/^hand(thumb|index|middle|ring|pinky)/,'$1').replace(/0+(\d)/g,'$1')
  return side+':'+(aliases[name]??name)
}
function uniqueNameIndex(bones,key){
  const index=new Map()
  for(const b of bones){const k=key(b.name);if(k)index.set(k,index.has(k)?null:b)}
  return index
}
export function autoMap(source,target){
  const map=Object.create(null),used=new Set()
  const reserve=(s,t)=>{map[s.id]=t.id;used.add(t.id)}
  if(source.id===target.id){
    const byId=new Map(target.bones.map(b=>[b.id,b]))
    for(const s of source.bones){const t=byId.get(s.id);if(t&&t.name===s.name)reserve(s,t)}
  }
  for(const key of [s=>String(s??'').trim().toLowerCase(),canonicalName]){
    const available=target.bones.filter(b=>!used.has(b.id)),unmapped=source.bones.filter(b=>!Object.hasOwn(map,b.id))
    const si=uniqueNameIndex(unmapped,key),ti=uniqueNameIndex(available,key)
    for(const [k,s] of si){const t=ti.get(k);if(s&&t)reserve(s,t)}
  }
  return map
}

function makePlan(rig){
  const ids=new Set(),children=new Map(),order=[]
  for(const b of rig.bones){
    ensure(!ids.has(b.id),'Повторний ID кістки.');ids.add(b.id)
    if(b.parent==null)order.push(b)
    else {if(!children.has(b.parent))children.set(b.parent,[]);children.get(b.parent).push(b)}
  }
  for(let i=0;i<order.length;i++)for(const b of children.get(order[i].id)??[])order.push(b)
  ensure(order.length===rig.bones.length,'Цикл або відсутня кістка в ієрархії.')
  return order
}
const matrixVector=(m,v)=>[0,1,2].map(i=>m[0][i]*v[0]+m[1][i]*v[1]+m[2][i]*v[2])
function inverseVector(m,v){
  const [a,b,c]=m, det=dot(a,cross(b,c))
  ensure(Math.abs(det)>1e-15,'Нульовий масштаб батьківської кістки не дає перенести координати.')
  return [dot(v,cross(b,c))/det,dot(v,cross(c,a))/det,dot(v,cross(a,b))/det]
}
function worldTRS(local,parent){
  const linear=[[local.s[0],0,0],[0,local.s[1],0],[0,0,local.s[2]]].map(v=>rotate(local.r,v))
  if(!parent)return {p:[...local.t],q:[...local.r],linear}
  return {p:add(parent.p,matrixVector(parent.linear,local.t)),q:quaternion(product(parent.q,local.r)),
    linear:linear.map(v=>matrixVector(parent.linear,v))}
}
function worlds(order,local){
  const out=Object.create(null)
  for(const b of order)out[b.id]=worldTRS(local?.[b.id]??trs(b),out[b.parent])
  return out
}
function measureScale(source,target,mapping,sw,tw){
  const si=new Map(source.bones.map(b=>[b.id,b])),ti=new Map(target.bones.map(b=>[b.id,b]))
  const ratios=[]
  for(const [sid,tid] of mapping){
    let sp=si.get(sid).parent
    while(sp!=null&&!mapping.has(sp))sp=si.get(sp).parent
    if(sp==null)continue
    let tp=ti.get(tid).parent
    while(tp!=null&&tp!==mapping.get(sp))tp=ti.get(tp).parent
    if(tp==null)continue
    const sd=Math.hypot(...sub(sw[sid].p,sw[sp].p)),td=Math.hypot(...sub(tw[tid].p,tw[tp].p))
    if(sd>1e-6&&td>1e-6)ratios.push(td/sd)
  }
  if(!ratios.length)return 1
  ratios.sort((a,b)=>a-b)
  const m=Math.floor(ratios.length/2)
  return ratios.length%2?ratios[m]:(ratios[m-1]+ratios[m])/2
}
function frameQuat(right,up){
  const x=norm(right),z=norm(cross(x,up)),y=cross(z,x)
  // Rotation matrix columns are the anatomical right, up, forward axes.
  const m=[x,y,z],tr=x[0]+y[1]+z[2]
  if(tr>0){
    const s=2*Math.sqrt(tr+1)
    return quaternion([(y[2]-z[1])/s,(z[0]-x[2])/s,(x[1]-y[0])/s,s/4])
  }
  const i=x[0]>y[1]&&x[0]>z[2]?0:y[1]>z[2]?1:2,j=(i+1)%3,k=(i+2)%3
  const s=2*Math.sqrt(1+m[i][i]-m[j][j]-m[k][k]),q=[0,0,0,0]
  q[i]=s/4;q[j]=(m[i][j]+m[j][i])/s;q[k]=(m[i][k]+m[k][i])/s;q[3]=(m[j][k]-m[k][j])/s
  return quaternion(q)
}
function alignment(source,mapping,sw,tw){
  const names=new Map(source.bones.filter(b=>mapping.has(b.id)).map(b=>[canonicalName(b.name),b.id]))
  const hips=names.get(':hips'),head=names.get(':head')??names.get(':neck')
  if(hips==null||head==null)return identity
  for(const part of ['arm','shoulder','thigh']){
    const l=names.get('l:'+part),r=names.get('r:'+part)
    if(l==null||r==null)continue
    const up=sub(sw[head].p,sw[hips].p),right=sub(sw[r].p,sw[l].p)
    const tup=sub(tw[mapping.get(head)].p,tw[mapping.get(hips)].p),tright=sub(tw[mapping.get(r)].p,tw[mapping.get(l)].p)
    if(Math.hypot(...cross(up,right))<EPS||Math.hypot(...cross(tup,tright))<EPS)continue
    return product(frameQuat(tright,tup),inverse(frameQuat(right,up)))
  }
  return identity
}
function sameBasis(source,target,mapping){
  if(source.id!==target.id||source.bones.length!==target.bones.length||mapping.size!==source.bones.length)return false
  const other=new Map(target.bones.map(b=>[b.id,b]))
  return source.bones.every(b=>{
    const t=other.get(b.id)
    return mapping.get(b.id)===b.id&&t&&t.parent===b.parent&&['t','r','s'].every(k=>JSON.stringify(b[k])===JSON.stringify(t[k]))
  })
}
function closeValue(k,a,b){
  return k==='r'?1-Math.abs(dot(a,b))<1e-12:a.every((v,i)=>Math.abs(v-b[i])<1e-8)
}
function collectKey(samples,time,value,k){
  const last=samples.values.at(-1)
  if(last&&k==='r'&&dot(value,last)<0)value=mul(value,-1)
  if(last&&closeValue(k,last,value)){
    samples.holdUntil=time
    return
  }
  // Keep both ends of plateaus, so that motion following a pause begins at
  // the proper time. A static channel takes one vector regardless of duration.
  if(samples.holdUntil!=null){
    samples.values.push(last);samples.times.push(samples.holdUntil);samples.holdUntil=null
  }
  samples.values.push(value);samples.times.push(time)
}

export function retargetClip(source,target,clip,mapping=autoMap(source,target),options={}){
  ensure(clip.rigId===source.id,'Кліп належить іншому скелету.')
  const srcOrder=makePlan(source),tgtOrder=makePlan(target)
  const availableSrc=new Map(srcOrder.map(b=>[b.id,b])),availableTgt=new Map(tgtOrder.map(b=>[b.id,b]))
  const pairs=new Map(),reverse=new Map(),warnings=[]
  for(const [s,t] of (mapping instanceof Map?mapping.entries():Object.entries(mapping))){
    if(t===null||t===undefined||t==='')continue
    ensure(availableSrc.has(s)&&availableTgt.has(t),'Відповідність містить невідому кістку.')
    ensure(!reverse.has(t),'Одній цільовій кістці відповідають кілька вихідних.')
    pairs.set(s,t);reverse.set(t,s)
  }
  ensure(pairs.size,'Зіставте принаймні одну пару кісток.')
  const rootMode=options.rootMotion??'scaled'
  ensure(['scaled','copy','inPlace'].includes(rootMode),'Невідомий режим перенесення кореня.')
  const copyScale=options.copyScale!==false
  for(const [s,t] of pairs){
    let ancestor=availableSrc.get(s).parent
    while(ancestor!=null&&!pairs.has(ancestor))ancestor=availableSrc.get(ancestor).parent
    if(ancestor==null)continue
    const expected=pairs.get(ancestor)
    let targetAncestor=availableTgt.get(t).parent
    while(targetAncestor!=null&&targetAncestor!==expected)targetAncestor=availableTgt.get(targetAncestor).parent
    if(targetAncestor==null)warnings.push('Інша ієрархія батьків для кістки «'+availableTgt.get(t).name+'». Обертання зіставлено у світових координатах.')
  }
  const skipped=[...new Set(clip.tracks.map(ch=>ch.bone).filter(id=>!pairs.has(id)))]
  if(skipped.length)warnings.push('Без прямої відповідності: '+skipped.map(id=>availableSrc.get(id)?.name??id).join(', ')+'.')
  if(!copyScale&&clip.tracks.some(ch=>ch.path==='scale'))warnings.push('Анімацію масштабу вимкнено.')
  const metadata={id:uid(),rigId:target.id,name:options.name??clip.name}
  if(sameBasis(source,target,pairs)&&rootMode!=='inPlace'&&copyScale&&!options.alignment){
    return {clip:{...copy(clip),...metadata},warnings,scaleRatio:1}
  }
  const sw=worlds(srcOrder),tw=worlds(tgtOrder)
  const ratio=measureScale(source,target,pairs,sw,tw)
  const orient=options.alignment?quaternion(options.alignment):alignment(source,pairs,sw,tw)
  const translationBones=new Set(clip.tracks.filter(ch=>ch.path==='translation').map(ch=>ch.bone))
  const scaleBones=new Set(clip.tracks.filter(ch=>ch.path==='scale').map(ch=>ch.bone))
  if(srcOrder.concat(tgtOrder).some(b=>b.s?.some(v=>v<=0)))warnings.push('Дзеркальні або нульові масштаби можуть спотворювати перенесений рух.')
  if(srcOrder.concat(tgtOrder).some(b=>b.s&&Math.max(...b.s)-Math.min(...b.s)>1e-6)){
    warnings.push('За нерівномірного масштабу напрямок обертання переноситься як кватерніон без зсуву осей.')
  }
  let root=options.rootBone??srcOrder.find(b=>pairs.has(b.id)&&canonicalName(b.name)===':hips')?.id
  if(root==null)root=srcOrder.find(b=>pairs.has(b.id)&&canonicalName(b.name)===':root')?.id??srcOrder.find(b=>pairs.has(b.id)).id
  ensure(pairs.has(root),'Для кореневої кістки потрібна відповідність.')
  const rootChain=new Set([root])
  for(let p=availableSrc.get(root).parent;p!=null;p=availableSrc.get(p).parent)rootChain.add(p)
  const duration=effectiveDuration(clip),fps=Number(options.fps??clip.fps??30)
  ensure(Number.isFinite(fps)&&fps>=1&&fps<=120,'Частота кадрів має бути від 1 до 120.')
  const intervals=Math.ceil(duration*fps)
  ensure((intervals+1)*pairs.size<=1_500_000,'Зменште тривалість або частоту кадрів для цієї кількості кісток.')
  const times=Array.from({length:intervals+1},(_,i)=>Math.min(i/fps,duration))
  const sampled=new Map([...reverse.keys()].map(id=>[id,Object.fromEntries(['t','r','s'].map(k=>[k,{times:[],values:[]}]))]))
  for(const t of times){
    const locals=sampleClip(source,clip,t,{loop:false}),animated=worlds(srcOrder,locals),world=Object.create(null)
    for(const bone of tgtOrder){
      const pose=trs(bone),pid=bone.parent,parent=world[pid],sid=reverse.get(bone.id)
      if(sid!==undefined){
        const src=availableSrc.get(sid),rest=sw[sid],anim=animated[sid],srcParent=animated[src.parent]
        const globalDelta=product(product(orient,product(anim.q,inverse(rest.q))),inverse(orient))
        const targetQ=product(globalDelta,tw[bone.id].q)
        pose.r=quaternion(parent?product(inverse(parent.q),targetQ):targetQ)
        if(sid===root){
          const delta=mul(rotate(orient,sub(anim.p,rest.p)),rootMode==='copy'?1:ratio)
          if(rootMode==='inPlace'){delta[0]=0;delta[2]=0}
          const position=add(tw[bone.id].p,delta)
          pose.t=parent?inverseVector(parent.linear,sub(position,parent.p)):position
        }else if(translationBones.has(sid)){
          const localDiff=sub(locals[sid].t,src.t??zero)
          const delta=mul(rotate(orient,srcParent?matrixVector(srcParent.linear,localDiff):localDiff),
            rootChain.has(sid)&&rootMode==='copy'?1:ratio)
          if(rootChain.has(sid)&&rootMode==='inPlace'){delta[0]=0;delta[2]=0}
          pose.t=add(pose.t,parent?inverseVector(parent.linear,delta):delta)
        }
        if(copyScale&&scaleBones.has(sid)){
          pose.s=pose.s.map((v,i)=>{const base=(src.s??ones)[i];ensure(Math.abs(base)>EPS,'Неможливо перенести масштаб із нульової бази.');return v*locals[sid].s[i]/base})
        }
        const channels=sampled.get(bone.id)
        for(const k of ['t','r','s'])collectKey(channels[k],t,pose[k],k)
      }
      world[bone.id]=worldTRS(pose,parent)
    }
  }
  const tracks=[]
  let valueCount=0
  for(const [id,data] of sampled){
    const rest=trs(availableTgt.get(id))
    for(const [path,k] of Object.entries(properties)){
      const channel=data[k]
      if(channel.values.length===1&&closeValue(k,channel.values[0],rest[k]))continue
      valueCount+=channel.values.length*(k==='r'?4:3)
      ensure(valueCount<=700000,'Для збереження цього руху зменште частоту кадрів або обріжте кліп.')
      tracks.push({bone:id,path,interpolation:'LINEAR',times:channel.times,values:channel.values})
    }
  }
  // A still pose remains a usable glTF animation even when all mapped deltas were zero.
  if(!tracks.length){
    const id=pairs.get(root)
    tracks.push({bone:id,path:'rotation',times:[0],values:[trs(availableTgt.get(id)).r],interpolation:'LINEAR'})
  }
  return {clip:{...copy(clip),...metadata,speed:1,channelSpeeds:{},duration,fps,tracks},warnings,scaleRatio:ratio}
}

import {makeRig,humanRig,addPoint,addBone,movePoint,removePoint,removeBone,setLength,bindBone,nearest,validateRig} from "./rig-geometry.mjs";
import {addClip,getTrack,sampleTrack,pose,setKey,moveKey,removeKey,setSpeed,setWorldEndpoints,reparentAt,trackTime,playbackDuration} from "./rig-animation.mjs";
import {meshForm, showMesh} from "./rig-binding.mjs";
import {projectKey} from "./project-context.mjs";

const $=id=>document.getElementById(id);
const svg=$("drawing"),ns="http://www.w3.org/2000/svg";
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n};
const S=(tag,attrs,parent)=>{const n=document.createElementNS(ns,tag);for(const [key,value] of Object.entries(attrs))n.setAttribute(key,value);parent.append(n);return n};
const copy=x=>structuredClone(x);
const round=(x,k=3)=>Number(Number(x).toFixed(k));
const clamp=(x,a,b)=>Math.max(a,Math.min(b,x));
const distance=(a,b)=>Math.hypot(a.x-b.x,a.y-b.y);
const vec=(x,y)=>({x,y});
const button=(title,fn,cls)=>{const b=el("button",title,cls);b.type="button";b.onclick=fn;return b};
const opt=(value,text)=>new Option(text,value);
let rig=humanRig(),library=[],aid=null,vid=null,dirty=false,chosen=null,pointId=null;
let cid=rig.clips[0]?.id,t=0,tab="motion",tool="select",mode="geometry",lineStart=null,hover=null,drag=null;
let playing=false,frame=0,last=0,selectedKey=null,saving=false,messageTimer=0;
let view={x:0,y:0,scale:1},lastPoses={},undo=[],redo=[];
let binding=null,hasMesh=false;
const storageKey=projectKey("studio.rig.editor.v1");
const bone=()=>rig.bones.find(b=>b.id===chosen);
const clip=()=>rig.clips.find(c=>c.id===cid);
const point=id=>rig.points.find(p=>p.id===id);
const minKey=.0001;
function message(msg){clearTimeout(messageTimer);$("rig-message").textContent=String(msg);$("rig-message").hidden=false;messageTimer=setTimeout(()=>{$("rig-message").hidden=true},5500)}
function persist(){try{localStorage.setItem(storageKey,JSON.stringify({rig,aid,vid,dirty,cid,t,tab,chosen,pointId,view,mode,snap:$("snap").checked}))}catch{}}
function status(){const a=library.find(x=>x.id===aid);$("save-status").textContent=saving?"Зберігаємо…":dirty?"Незбережені зміни":a?"Збережено":"Локальна чернетка";$("save-rig").disabled=saving;$("export-glb").disabled=saving;$("bind-mesh").disabled=saving||!rig.bones.length;$("mesh-preview").hidden=!binding||dirty}
function remember(before){if(JSON.stringify(before)===JSON.stringify(rig))return;undo.push(before);if(undo.length>60)undo.shift();redo=[];dirty=true;persist()}
function mutate(fn){if(saving)return;stop();const before=copy(rig);try{fn();validateRig(rig);remember(before)}catch(e){rig=before;message(e.message)}render()}
function undoEdit(reverse=false){if(saving)return;stop();const from=reverse?redo:undo,to=reverse?undo:redo;if(!from.length)return;to.push(copy(rig));rig=from.pop();dirty=true;repairSelection();render();persist()}
function repairSelection(){if(!clip())cid=rig.clips[0]?.id;if(!bone())chosen=rig.bones[0]?.id??null;if(!point(pointId))pointId=null;t=clamp(t,0,clip()?playbackDuration(clip()):0);selectedKey=null}
function reset(r,{asset=null,version=null,skin=null,storedMesh=false}={}){stop();rig=r;aid=asset;vid=version;binding=skin;hasMesh=storedMesh;cid=r.clips[0]?.id;t=0;chosen=r.bones[0]?.id??null;pointId=null;selectedKey=null;lineStart=null;hover=null;undo=[];redo=[];dirty=false;mode="geometry";tool="select";fit();render();persist()}
async function api(route,data){const res=await fetch("./api/"+route,data?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)}:{cache:"no-store"});const val=await res.json();if(!res.ok||val.ok===false)throw Error(val.error||val.message||"Не вдалося виконати дію.");return val}
async function list(){library=(await api("rigs")).assets}
async function load(id,version=null){
  const data=await api("rig?asset="+encodeURIComponent(id)+(version?"&version="+encodeURIComponent(version):""));validateRig(data.rig);
  reset(data.rig,{asset:id,version:typeof data.version==="string"?data.version:data.version.id,skin:data.binding,storedMesh:data.hasMesh});
}
async function save(){
  if(saving)return false;stop();saving=true;status();
  try{validateRig(rig);const result=await api(aid?"rig":"rigs",aid?{asset:aid,expected:vid,rig}:{name:rig.name,rig});aid=typeof result.asset==="string"?result.asset:result.asset?.id||aid;vid=typeof result.version==="string"?result.version:result.version?.id;
    dirty=false;binding=result.binding;hasMesh=result.hasMesh;persist();await list();message("Версію скелета збережено.");return true
  }catch(e){message(e.message);return false}finally{saving=false;render()}
}
function dialog(title){const d=$("rig-dialog");$("rig-dialog-title").textContent=title;const h=$("rig-dialog-content");h.replaceChildren();if(!d.open)d.showModal();return h}
$("rig-dialog-close").onclick=()=>$("rig-dialog").close();
function askName(title,preset,cb){const host=dialog(title),form=el("form",null,"rig-form"),label=el("label","Назва"),input=el("input");input.required=true;input.value=preset;input.maxLength=100;label.append(input);form.append(label);const footer=el("div",null,"rig-form-actions"),ok=el("button","Продовжити","primary");ok.type="submit";footer.append(ok);form.append(footer);host.append(form);input.focus();input.select();form.onsubmit=e=>{e.preventDefault();if(!input.value.trim())return;$("rig-dialog").close();cb(input.value.trim())}}
function canSwitch(){return !dirty||window.confirm("Залишити поточні незбережені зміни?")}
function fit(){const pts=rig.points;if(!pts.length){view={x:0,y:0,scale:1};return}
  const xs=pts.map(p=>p.x),ys=pts.map(p=>p.y),x0=Math.min(...xs),x1=Math.max(...xs),y0=Math.min(...ys),y1=Math.max(...ys);
  const width=svg.clientWidth||700,height=svg.clientHeight||380;
  view={x:(x0+x1)/2,y:(y0+y1)/2,scale:clamp(Math.min(width/Math.max(x1-x0+60,100),height/Math.max(y1-y0+55,100)),.05,12)};
}
function mapBounds(){const w=(svg.clientWidth||600)/view.scale,h=(svg.clientHeight||350)/view.scale;svg.setAttribute("viewBox",[view.x-w/2,view.y-h/2,w,h].join(" "))}
function world(e){const m=svg.getScreenCTM();if(!m)return vec(0,0);return new DOMPoint(e.clientX,e.clientY).matrixTransform(m.inverse())}
function snapAt(pos,ignore=null){if(!$("snap").checked)return {x:pos.x,y:pos.y};
  const found=nearest(rig,pos.x,pos.y,10/view.scale);
  if(found&&found.id!==ignore){if(found.type==="bone"&&ignore){const b=rig.bones.find(x=>x.id===found.id);if(b?.a===ignore||b?.b===ignore)return {x:pos.x,y:pos.y}}
    return found}
  return {x:pos.x,y:pos.y}
}
function currentPose(){return pose(rig,mode==="pose"||playing?cid:null,t)}
function draw(){
  mapBounds();svg.replaceChildren();lastPoses=currentPose();const layer=S("g",{},svg);
  const glow=S("g",{"pointer-events":"none"},layer);
  const parts=S("g",{},layer),dots=S("g",{},layer);
  for(const b of rig.bones){
    const line=lastPoses[b.id];if(!line)continue;const {a,b:end}=line,dx=end.x-a.x,dy=end.y-a.y,len=Math.hypot(dx,dy)||1;
    const width=Math.min(len*.14,5/view.scale),rx=-dy/len*width,ry=dx/len*width,px=a.x+dx*.24,py=a.y+dy*.24;
    if(b.id===chosen)S("line",{x1:a.x,y1:a.y,x2:end.x,y2:end.y,stroke:"#f9eeff","stroke-width":12/view.scale,opacity:.23,"stroke-linecap":"round"},glow);
    S("line",{x1:a.x,y1:a.y,x2:end.x,y2:end.y,stroke:"transparent","stroke-width":17/view.scale,"data-bone":b.id},parts);
    S("polygon",{points:[a.x+","+a.y,(px+rx)+","+(py+ry),end.x+","+end.y,(px-rx)+","+(py-ry)].join(" "),fill:b.color,stroke:b.id===chosen?"#fffcff":b.color,"stroke-width":(b.id===chosen?1.5:.8)/view.scale,"data-bone":b.id},parts);
  }
  const unique=new Map();
  for(const b of [...rig.bones.filter(b=>b.id!==chosen),...rig.bones.filter(b=>b.id===chosen)]){
    const line=lastPoses[b.id];if(!line)continue;
    for(const [id,p,endpoint] of [[b.a,line.a,"a"],[b.b,line.b,"b"]]){const k=id+"@"+round(p.x,2)+","+round(p.y,2);unique.set(k,{id,p,bone:b.id,endpoint})}
  }
  for(const p of rig.points)if(!rig.bones.some(b=>b.a===p.id||b.b===p.id))unique.set(p.id,{id:p.id,p,bone:"",endpoint:""});
  for(const d of unique.values()){
    const selected=d.id===pointId&&(!chosen||d.bone===chosen),r=(selected?5.4:3.7)/view.scale;
    S("circle",{cx:d.p.x,cy:d.p.y,r:r+3/view.scale,fill:"transparent","data-point":d.id,"data-bone":d.bone,"data-end":d.endpoint},dots);
    S("circle",{cx:d.p.x,cy:d.p.y,r,fill:selected?"#fdde9e":"#eaecf3",stroke:selected?"#d3abff":"#181b22","stroke-width":1.4/view.scale,"data-point":d.id,"data-bone":d.bone,"data-end":d.endpoint},dots);
  }
  if(lineStart){S("circle",{cx:lineStart.x,cy:lineStart.y,r:5/view.scale,fill:"#ffce85","pointer-events":"none"},layer);
    if(hover)S("line",{x1:lineStart.x,y1:lineStart.y,x2:hover.x,y2:hover.y,stroke:"#ffcf87","stroke-width":2/view.scale,"stroke-dasharray":(5/view.scale)+" "+(3/view.scale),"pointer-events":"none"},layer)}
  if(hover?.type&&tool==="line")S("circle",{cx:hover.x,cy:hover.y,r:9/view.scale,fill:"none",stroke:"#d5beff","stroke-width":1.5/view.scale,"pointer-events":"none"},layer);
  $("view-label").textContent=(mode==="pose"||playing?"Поза":"Геометрія")+" · "+Math.round(view.scale*100)+" %";
}
function selectJoint(id,bid){pointId=id||null;if(bid)chosen=bid;selectedKey=null}
function beginDrag(e){
  if(saving||e.button>1)return;svg.focus();const p=world(e),target=e.target;
  if(tool==="pan"||e.button===1){drag={kind:"pan",x:e.clientX,y:e.clientY,view:{...view}};svg.setPointerCapture(e.pointerId);return}
  if(playing)stop();
  if(tool==="line"){
    const pos=snapAt(p);
    if(!lineStart){lineStart=pos;hover=null;draw();guidance();return}
    if(distance(lineStart,pos)<1e-5){message("Оберіть іншу кінцеву точку.");return}
    mutate(()=>{const ensure=q=>q.type==="point"?q.id:addPoint(rig,q.x,q.y).id;
      const b=addBone(rig,ensure(lineStart),ensure(pos));chosen=b.id;pointId=null;lineStart=null;hover=null});return
  }
  const bid=target.getAttribute("data-bone"),pid=target.getAttribute("data-point");
  if(!bid&&!pid){pointId=null;render();return}
  selectJoint(pid,bid);render();const poseEntry=lastPoses[chosen];
  if(pid||mode==="pose"&&poseEntry){drag={kind:mode==="pose"&&poseEntry?"key":"point",start:p,before:copy(rig),id:pid,end:target.getAttribute("data-end"),entry:copy(poseEntry||{})};svg.setPointerCapture(e.pointerId)}
}
function moveDrag(e){
  const pos=world(e);if(!drag){if(tool==="line"){hover=snapAt(pos);draw()}return}
  if(drag.kind==="pan"){view.x=drag.view.x-(e.clientX-drag.x)/view.scale;view.y=drag.view.y-(e.clientY-drag.y)/view.scale;draw();return}
  try{
    if(drag.kind==="point"){const q=snapAt(pos,drag.id);movePoint(rig,drag.id,q.x,q.y)}
    else{let a=drag.entry.a,b=drag.entry.b;
      if(drag.end==="a")a=pos;else if(drag.end==="b")b=pos;else{const dx=pos.x-drag.start.x,dy=pos.y-drag.start.y;a=vec(a.x+dx,a.y+dy);b=vec(b.x+dx,b.y+dy)}
      setWorldEndpoints(rig,cid,chosen,t,a,b)}
    draw();
  }catch(err){message(err.message)}
}
function endDrag(){if(!drag)return;if(drag.kind!=="pan"){try{validateRig(rig);remember(drag.before)}catch(e){rig=drag.before;message(e.message)}}drag=null;render();persist()}
svg.addEventListener("pointerdown",beginDrag);svg.addEventListener("pointermove",moveDrag);svg.addEventListener("pointerup",endDrag);svg.addEventListener("pointercancel",endDrag);
function zoom(k){view.scale=clamp(view.scale*k,.05,20);draw();persist()}
svg.addEventListener("wheel",e=>{e.preventDefault();const before=world(e);zoom(Math.exp(-e.deltaY*.001));const after=world(e);view.x+=before.x-after.x;view.y+=before.y-after.y;draw();persist()},{passive:false});
$("zoom-out").onclick=()=>zoom(1/1.25);$("zoom-in").onclick=()=>zoom(1.25);$("fit").onclick=()=>{fit();draw();persist()};
new ResizeObserver(()=>draw()).observe(svg);
function guidance(){
  $("canvas-hint").textContent=tool==="line"?(lineStart?"Оберіть кінець кістки. Esc скасовує лінію.":"Оберіть початок кістки на полотні."):(tool==="pan"?"Перетягніть полотно. Колесо змінює масштаб.":mode==="pose"?"Перетягніть кістку або суглоб, щоб записати ключ у поточній позі.":"Перетягніть суглоб, щоб змінити геометрію.");
  svg.style.cursor=tool==="pan"?"grab":tool==="line"?"crosshair":"default";
  document.querySelectorAll("[data-tool]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.tool===tool)));
}
document.querySelectorAll("[data-tool]").forEach(b=>b.onclick=()=>{tool=b.dataset.tool;lineStart=null;hover=null;if(tool==="line"){stop();mode="geometry"}render();persist()});
$("edit-mode").onchange=e=>{stop();mode=e.target.value;if(mode==="pose"&&tool==="line")tool="select";lineStart=null;render();persist()};$("snap").onchange=persist;

function inputField(text,type,value,min,max,step,fn){
  const label=el("label",text),control=el("input");control.type=type;control.value=value;if(min!=null)control.min=min;if(max!=null)control.max=max;if(step)control.step=step;label.append(control);
  control.onchange=()=>{if(!control.reportValidity())return;const n=control.valueAsNumber;if(Number.isFinite(n))fn(n)};return {label,control}
}
function liveSlider(label,value,min,max,step,apply,output){
  const it=inputField(label,"range",value,min,max,step,()=>{});let before=null;
  it.control.oninput=()=>{if(saving)return;if(!before)before=copy(rig);try{apply(it.control.valueAsNumber);output.textContent=String(round(it.control.valueAsNumber));draw()}catch(e){rig=before;before=null;message(e.message)}};
  it.control.onchange=()=>{if(before){try{validateRig(rig);remember(before)}catch(e){rig=before;message(e.message)}before=null;render()}};return it.label
}
function setModePose(){mode="pose";tool="select";lineStart=null}
function track(){return clip()?.tracks?.[chosen]}
function localTime(){return trackTime(clip(),chosen,t)}
function channels(){return sampleTrack(clip(),chosen,t)}
function keyAt(time){return track()?.keys?.find(k=>Math.abs(k.time-time)<minKey)}
function showInspect(){
  const host=$("inspector");host.replaceChildren();const b=bone(),c=clip();document.querySelectorAll("[data-tab]").forEach(x=>x.setAttribute("aria-selected",String(x.dataset.tab===tab)));
  if(!b||!c){host.append(el("p","Виберіть кістку на полотні або додайте нову лінію.","ins-hint"));return}
  const row=()=>{const r=el("div",null,"field-row");host.append(r);return r};
  if(tab==="parent"){
    const line=row(),label=el("label","Батьківська кістка"),par=el("select");par.id="parent-bone";par.add(opt("","Незалежна"));
    const hasAncestor=(origin,id)=>{let cur=origin;const seen=new Set();while(cur&&!seen.has(cur.id)){if(cur.id===id)return true;seen.add(cur.id);cur=rig.bones.find(x=>x.id===cur.parent)}return false};
    for(const other of rig.bones.filter(x=>!hasAncestor(x,b.id)))par.add(opt(other.id,other.name));par.value=b.parent??"";label.append(par);
    const anchor=inputField("Точка з’єднання, %","number",round((b.anchor??1)*100),0,100,1,()=>{});anchor.control.id="bind-anchor";
    const apply=button("Застосувати зв’язок",()=>{if(!anchor.control.reportValidity())return;const value=Number(anchor.control.value)/100;
      mutate(()=>reparentAt(rig,cid,b.id,t,par.value||null,value))});
    line.append(label,anchor.label,apply);if(b.parent)line.append(button("Від’єднати",()=>mutate(()=>reparentAt(rig,cid,b.id,t,null,1))));
    host.append(el("p","0 % — початок батьківської кістки, 100 % — кінець.","ins-hint"));return
  }
  if(tab==="speed"){
    const speed=track()?.speed??1,r=row(),out=el("output",String(speed));
    r.append(liveSlider("Темп",speed,.25,4,.05,x=>{setModePose();setSpeed(c,b.id,x)},out),out,el("span","×"));
    for(const n of [.25,.5,1,2,4])r.append(button(n+"×",()=>mutate(()=>{setModePose();setSpeed(c,b.id,n)})));
    host.append(el("p","Темп діє на власні ключі вибраної кістки у цій анімації.","ins-hint"));return
  }
  const baseLength=distance(point(b.a),point(b.b)),ch=channels();
  function updateChannels(patch){setModePose();setKey(c,b.id,localTime(),{...channels(),...patch});selectedKey=localTime()}
  if(tab==="length"){
    const r=row(),base=mode==="geometry",value=base?baseLength:baseLength*ch.length;
    const apply=n=>{if(base)setLength(rig,b.id,n);else updateChannels({length:n/baseLength})};
    const out=el("output",String(round(value,1)));r.append(liveSlider(base?"Довжина":"Довжина у кадрі",value,.1,Math.max(value*1.25,b.defaultLength*2,50),.1,apply,out),out);
    const exact=inputField("Точно","number",round(value),.01,null,.01,n=>mutate(()=>apply(n)));r.append(exact.label,button("Стандартна",()=>mutate(()=>apply(b.defaultLength))));
    if(base)r.append(button("Анімувати довжину",()=>{setModePose();render();persist()}));return
  }
  const r=row();r.append(inputField("Зсув X","number",round(ch.x),null,null,.1,x=>mutate(()=>updateChannels({x}))).label,
    inputField("Зсув Y","number",round(ch.y),null,null,.1,y=>mutate(()=>updateChannels({y}))).label,
    inputField("Кут, °","number",round(ch.angle*180/Math.PI),null,null,.1,n=>mutate(()=>updateChannels({angle:n*Math.PI/180}))).label,
    button("＋ Ключ",()=>mutate(()=>updateChannels({}))));
  const keys=track()?.keys||[];if(!keys.length){host.append(el("p","Додайте ключ у поточний момент або перетягніть суглоб у режимі «Поза в кадрі».","ins-hint"));return}
  const marks=el("div",null,"key-list");
  for(const k of keys){const keyButton=button("◆ "+round(k.time,3)+" с",()=>{stop();setModePose();selectedKey=k.time;t=clamp(k.time/(track()?.speed||1),0,playbackDuration(c));render();persist()});keyButton.setAttribute("aria-pressed",String(selectedKey===k.time));marks.append(keyButton)}host.append(marks);
  const selected=selectedKey!=null&&keyAt(selectedKey);if(!selected)return;
  const edit=row(),dest=inputField("Час ключа, с","number",round(selected.time,3),0,c.duration,.001,()=>{});edit.append(dest.label);
  function transfer(duplicate){if(!dest.control.reportValidity())return;const target=Number(dest.control.value);if(Math.abs(target-selected.time)<minKey){message("Введіть інший час ключа.");return}mutate(()=>{moveKey(c,b.id,selected.time,target,duplicate);selectedKey=target;t=clamp(target/(track()?.speed||1),0,playbackDuration(c))})}
  edit.append(button("Перемістити",()=>transfer(false)),button("Копіювати",()=>transfer(true)),button("Видалити ключ",()=>mutate(()=>{removeKey(c,b.id,selected.time);selectedKey=null})));
}
function inspectorSide(){
  const parentNames=new Map(rig.bones.map(b=>[b.id,b.name])),list=$("bones");
  list.replaceChildren();$("bone-count").textContent=rig.bones.length;
  for(const b of rig.bones){const n=button("",()=>{chosen=b.id;pointId=null;selectedKey=null;render();persist()},"bone-row");
    n.setAttribute("aria-pressed",String(chosen===b.id));const col=el("span",null,"color");col.style.background=b.color;
    const meta=el("span",null,"bone-meta");meta.append(el("strong",b.name),el("small",b.id+" · "+(parentNames.get(b.parent)||"Незалежна")));n.title=b.id+(b.parent?" → "+b.parent:"");n.append(col,meta);list.append(n)}
  const b=bone();$("bone-name").value=b?.name||"";$("bone-name").disabled=!b;$("bone-color").value=b?.color||"#ffffff";$("bone-color").disabled=!b;$("remove-selection").disabled=!b&&!pointId;
  const fields=$("point-selection");fields.replaceChildren();
  const p=point(pointId);if(!p)return;const posed=mode==="pose"&&b?lastPoses[b.id]:null;
  const end=posed&&(b.a===p.id?"a":b.b===p.id?"b":null);const coords=end?posed[end]:p;
  const form=el("div",null,"point-fields");form.append(el("strong",end?"Суглоб у кадрі":"Координати суглоба"));
  for(const k of ["x","y"]){form.append(inputField(k.toUpperCase(),"number",round(coords[k],2),null,null,.01,n=>mutate(()=>{
      if(end){const a={...posed.a},tip={...posed.b};(end==="a"?a:tip)[k]=n;setWorldEndpoints(rig,cid,b.id,t,a,tip)}else movePoint(rig,p.id,k==="x"?n:p.x,k==="y"?n:p.y)
    })).label)}fields.append(form)
}
function versionsPanel(){
  const select=$("rig-file");select.replaceChildren(opt("",!aid?rig.name+" · чернетка":"Оберіть скелет"));for(const a of library)select.add(opt(a.id,a.name));select.value=aid||"";
  const panel=$("rig-versions");panel.replaceChildren();const a=library.find(x=>x.id===aid);if(!a){panel.append(el("p","Збережіть першу версію.","ins-hint"));return}
  a.versions.forEach((v,i)=>{const b=button("Версія "+(a.versions.length-i)+(v.id===a.current?" · поточна":" · відновити"),async()=>{
    if(!canSwitch())return;try{await api("restore",{asset:aid,expected:vid,version:v.id});await list();await load(aid);message("Версію відновлено.")}catch(e){message(e.message)}});b.disabled=v.id===a.current;panel.append(b)});
}
function fillTime(){const c=clip();if(!c)return;const span=playbackDuration(c);$("scrub").max=span;$("scrub").value=t;$("time").value=round(t,3);$("time").max=span;$("timeline-ticks").replaceChildren(...[0,.25,.5,.75,1].map(n=>el("span",round(span*n,2)+" с")))}
function render(){
  $("edit-mode").value=mode;guidance();draw();inspectorSide();showInspect();versionsPanel();status();
  $("undo").disabled=!undo.length||saving;$("redo").disabled=!redo.length||saving;
  const c=clip();$("clips").replaceChildren(...rig.clips.map(a=>opt(a.id,a.name)));$("clips").value=cid;
  $("duration").value=c?.duration||0;$("loop").checked=c?.loop??false;fillTime();$("play").textContent=playing?"Ⅱ Пауза":"▶ Пуск";
}
function stop(){playing=false;cancelAnimationFrame(frame);$("play").textContent="▶ Пуск"}
function tick(now){if(!playing)return;const c=clip();let next=t+(now-last)/1000;last=now;const span=playbackDuration(c);if(next>=span){if(c.loop)next%=span;else{t=span;stop();render();return}}t=next;fillTime();draw();frame=requestAnimationFrame(tick)}
$("play").onclick=()=>{if(playing){stop();showInspect();inspectorSide();return}if(!clip())return;setModePose();if(t>=playbackDuration(clip()))t=0;playing=true;last=performance.now();render();frame=requestAnimationFrame(tick)};
$("stop").onclick=()=>{stop();t=0;render();persist()};
function seek(v){stop();if(!Number.isFinite(v))return;t=clamp(v,0,playbackDuration(clip()));setModePose();selectedKey=null;render();persist()}
$("time").onchange=e=>seek(e.target.valueAsNumber);$("scrub").oninput=e=>seek(e.target.valueAsNumber);
$("duration").onchange=e=>{const value=e.target.valueAsNumber;if(!e.target.reportValidity()||!Number.isFinite(value)){render();return}mutate(()=>{clip().duration=value;t=Math.min(t,playbackDuration(clip()))})};
$("loop").onchange=e=>mutate(()=>{clip().loop=e.target.checked});
$("clips").onchange=e=>{stop();cid=e.target.value;t=0;selectedKey=null;setModePose();render();persist()};
$("add-clip").onclick=()=>askName("Нова анімація","Анімація "+(rig.clips.length+1),name=>mutate(()=>{cid=addClip(rig,name,2).id;t=0;selectedKey=null;setModePose()}));
document.querySelectorAll("[data-tab]").forEach(x=>x.onclick=()=>{tab=x.dataset.tab;showInspect();persist()});
$("bone-name").onchange=e=>{const value=e.target.value.trim();if(value&&bone())mutate(()=>{bone().name=value});else render()};
$("bone-color").onchange=e=>{if(bone())mutate(()=>{bone().color=e.target.value})};
function removeSelected(){if(!bone()&&!pointId)return;mutate(()=>{if(pointId)removePoint(rig,pointId);else removeBone(rig,chosen);pointId=null;chosen=rig.bones[0]?.id??null})}
$("remove-selection").onclick=removeSelected;$("undo").onclick=()=>undoEdit();$("redo").onclick=()=>undoEdit(true);
$("save-rig").onclick=save;
$("rig-file").onchange=async e=>{const value=e.target.value;if(!value||!canSwitch()){versionsPanel();return}try{await load(value)}catch(err){message(err.message);versionsPanel()}};
for(const [id,a,create] of [["new-rig","Новий скелет",makeRig],["new-human","Людина",humanRig]])$(id).onclick=()=>{if(!canSwitch())return;askName(a,a,name=>{const r=create(name);r.name=name;reset(r);dirty=true;render();persist()})};
function download(url,filename){const a=el("a");a.href=url;a.download=filename||"";document.body.append(a);a.click();a.remove()}
$("export-json").onclick=()=>{const u=URL.createObjectURL(new Blob([JSON.stringify(rig,null,2)],{type:"application/json"}));download(u,rig.name+".json");setTimeout(()=>URL.revokeObjectURL(u),6000)};
async function exportRig(format){
  if((dirty||!aid)&&!await save())return;
  const expectedName=rig.name;
  try {
    $("export-glb").disabled=true;$("export-blend").disabled=true;
    $("save-status").textContent="Blender готує експорт…";
    const output=await api("rig-export",{asset:aid,version:vid});
    const file=format==="blend"?output.blend:output.url;
    const url=new URL(file,location.origin);
    if(!file||url.origin!==location.origin)throw Error("Некоректний файл експорту.");
    download(url.href,expectedName+"."+format);message("Файл підготовлено.");
  } catch(e){message(e.message)}
  finally{$("export-blend").disabled=false;status()}
}
$("export-glb").onclick=()=>exportRig("glb");
$("export-blend").onclick=()=>exportRig("blend");
$("mesh-preview").onclick=()=>showMesh(dialog("Прив’язана модель"),binding);
$("library-rig").onclick=async()=>{
  if(saving||!rig.bones.length){message("Спочатку додайте хоча б одну кістку.");return}
  if((dirty||!aid)&&!await save())return;
  saving=true;status();
  try {
    const result=await api("animation-rig",{asset:aid,version:vid});
    const host=dialog("Скелет у бібліотеці");
    host.append(el("p",result.clips.length ? "Кліпів у бібліотеці: "+result.clips.length :
      "Скелет готовий для імпорту руху та перенесення кліпів."));
    for(const text of result.warnings||[])host.append(el("p",text));
    const open=el("a","Відкрити бібліотеку");
    open.href="./animations.html";
    open.className="primary";
    host.append(open);
  }catch(error){message(error.message)}
  finally{saving=false;status()}
};
$("bind-mesh").onclick=()=>{
  if(saving||!rig.bones.length)return;
  stop();
  const host=dialog("Прив’язати сітку до скелета");
  meshForm(host,{hasMesh,binding,submit:async(options,file)=>{
    if((dirty||!aid)&&!await save())throw Error("Спочатку виправте помилку збереження скелета.");
    saving=true;status();
    try{
      const query=new URLSearchParams({asset:aid,version:vid,...options});
      const response=await fetch("./api/rig-mesh?"+query,{
        method:"POST",
        headers:{"Content-Type": "model/gltf-binary"},
        body:file||new Uint8Array(),
      });
      const result=await response.json();
      if(!response.ok)throw Error(result.error);
      vid=result.version;
      binding=result.binding;
      hasMesh=true;
      persist();
      await list();
      return binding;
    }finally{saving=false;render()}
  }});
};
document.addEventListener("keydown",e=>{if($("rig-dialog").open||e.target.closest("input,textarea,select"))return;
  if((e.ctrlKey||e.metaKey)&&e.code==="KeyZ"){e.preventDefault();undoEdit(e.shiftKey)}
  else if((e.ctrlKey||e.metaKey)&&e.code==="KeyY"){e.preventDefault();undoEdit(true)}
  else if(e.code==="Delete"&&e.target===svg){e.preventDefault();removeSelected()}
  else if(e.code==="Escape"){lineStart=null;hover=null;drag=null;stop();render()}
  else if(e.code==="Space"&&e.target===svg){e.preventDefault();$("play").click()}
});
async function start(){
  try{await list()}catch(e){message(e.message)}
  try{const data=JSON.parse(localStorage.getItem(storageKey));if(data?.rig){validateRig(data.rig);const remote=library.find(a=>a.id===data.aid);
      if(remote&&!data.dirty){await load(remote.id);return}
      if(remote&&data.vid){const saved=await api("rig?asset="+encodeURIComponent(remote.id)+"&version="+encodeURIComponent(data.vid));hasMesh=saved.hasMesh}
      rig=data.rig;aid=data.aid;vid=data.vid;dirty=data.dirty;cid=data.cid;t=data.t||0;tab=data.tab||"motion";chosen=data.chosen;pointId=data.pointId;mode=data.mode||"geometry";view=data.view||view;
      $("snap").checked=data.snap!==false;repairSelection();render();return}
  }catch{}
  if(library[0]){try{await load(library[0].id);return}catch(e){message(e.message)}}
  reset(humanRig());
}
start();

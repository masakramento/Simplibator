import {sampleClip,sampleTrack,effectiveDuration,autoMap,retargetClip,trimClip,reverseClip,setKey,removeKey} from "./animation-core.mjs";
import {inProjectMedia,projectKey,projectPrefix} from "./project-context.mjs";
import {showUnrealExport} from "./unreal-game.mjs";
import {resolveAnimationSelection} from "./animation-selection.mjs";
import {createLocalizer} from "./projects-i18n.mjs";

const $=id=>document.getElementById(id);
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n};
const option=(value,text)=>new Option(text,value);
const button=(text,fn,cls)=>{const b=el("button",text,cls);b.type="button";b.addEventListener("click",fn);return b};
const field=(name,node)=>{const l=el("label",name);l.append(node);return l};
const row=(...nodes)=>{const r=el("div",null,"fieldline");r.append(...nodes);return r};
const round=(v,d=3)=>Number(Number(v).toFixed(d));
const clamp=(v,a,b)=>Math.max(a,Math.min(b,v));
const copy=structuredClone;
const paths={translation:"Переміщення",rotation:"Обертання",scale:"Масштаб"};
const components={translation:"t",rotation:"r",scale:"s"};
const speeds=[.25,.5,.75,1,1.25,1.5,2,3,4];
const speedOptions=()=>speeds.map(x=>option(x,x+"×"));
const timeEPS=.00001;
let library={rigs:[],clips:[]},rig=null,clip=null,original=null,version=null,asset=null;
let selectedBone=null,channel="rotation",tab="keys",sourceView=false,dirty=false,busy=false;
let time=0,playing=false,frame=0,lastFrame=0,viewer=null,loadSeq=0,viewSeq=0;
let baseline="",history=[],future=[],clipboard=null,activeKey=null,noticeTimeout=0,loadedRig=null;
function toast(text){clearTimeout(noticeTimeout);$("a-notice").textContent=text;$("a-notice").hidden=false;noticeTimeout=setTimeout(()=>{$("a-notice").hidden=true},6500)}
function currentTrack(){return clip?.tracks.find(t=>String(t.bone)===String(selectedBone)&&t.path===channel)}
function selectNode(){return rig?.bones.find(b=>String(b.id)===selectedBone)}
function clipNow(){return sourceView?original:clip}
function span(){const c=clipNow();return c?effectiveDuration(c):0}
function speedOf(c,p){return (c.speed||1)*(c.channelSpeeds?.[String(selectedBone)+":"+p]||1)}
function localTime(){return clamp(time*speedOf(clip,channel),0,clip.duration)}
function canEdit(){return Boolean(clip&&!sourceView&&!busy)}
function confirmSwitch(){return !dirty||confirm("Залишити поточний кліп без збереження змін?")}
async function api(path,body){
  const form=body instanceof FormData;const req=body==null?{cache:"no-store"}:{method:"POST",...(form?{}:{headers:{"Content-Type":"application/json"}}),body:form?body:JSON.stringify(body)};
  const res=await fetch("./api/"+path,req);let out;try{out=await res.json()}catch{throw Error("Сервер не повернув результат.")}if(!res.ok||out.ok===false)throw Error(out.error||out.message||"Не вдалося виконати дію.");return out;
}
async function refresh(){library=await api("animations");library.rigs??=[];library.clips??=[];filters()}
const textInput=(value="",type="text",max=150)=>{const i=el("input");i.type=type;i.value=value??"";if(type==="text")i.maxLength=max;return i};
function numberInput(value,min,max,step='any'){const i=textInput(round(value??0,5),"number");if(min!=null)i.min=min;if(max!=null)i.max=max;i.step=step;return i}
function selector(choices,current){const s=el("select");s.append(...choices.map(([id,name])=>option(id,name)));if(current!=null)s.value=String(current);return s}
function fixedField(label,value){return [el("dt",label),el("dd",String(value??"—"))]}
function status(msg){
  $("status").textContent=msg||(busy?"Виконується…":dirty?"Незбережені зміни":clip?"Збережена версія":rig?"Скелет вибрано":"Готово");
  $("save").disabled=!dirty||!canEdit();$("undo").disabled=!canEdit()||!history.length;$("redo").disabled=!canEdit()||!future.length;
  $("duplicate").disabled=!clip||busy;$("export").disabled=!clip||busy;$("import").disabled=busy;
  $("retarget").disabled=!clip||busy;$("new-clip").disabled=!rig||busy;
}
function resetHistory(){baseline=JSON.stringify(clip);history=[];future=[];activeKey=null;dirty=false;sourceView=false;time=0;pause()}
function push(array,v){
  const bytes=JSON.stringify(v).length;array.push({v,bytes});let sum=0;
  for(let i=array.length-1;i>=0;i--){sum+=array[i].bytes;if((sum>15e6||array.length-i>45)&&i<array.length-1){array.splice(0,i+1);break}}
}
function edit(fn){
  if(!canEdit())return;pause();const old=copy(clip);
  try{const updated=fn();if(updated&&updated!==clip)clip=updated;push(history,old);future=[];dirty=true;time=clamp(time,0,span());render()}
  catch(e){clip=old;toast(e.message);render()}
}
function undo(redo=false){if(!canEdit())return;const from=redo?future:history,to=redo?history:future;if(!from.length)return;pause();push(to,copy(clip));clip=from.pop().v;activeKey=null;dirty=baseline!==JSON.stringify(clip);render()}
function dialog(title,wide=false){const d=$("a-dialog");$("dialog-title").textContent=title;$("contents").replaceChildren();d.classList.toggle("wide",wide);if(!d.open)d.showModal();return $("contents")}
$("dismiss").onclick=()=>$("a-dialog").close();
function mapID(value){return typeof value==="string"?value:value?.id}
async function getClip(id,ver=null){
  const seq=++loadSeq;const x=await api("animation?asset="+encodeURIComponent(id)+(ver?"&version="+encodeURIComponent(ver):""));if(seq!==loadSeq)return;
  rig=x.rig||library.rigs.find(r=>r.id===x.clip.rigId);clip=x.clip;original=x.original||copy(clip);version=mapID(x.version);asset=id;
  resetHistory();selectDefaultBone();try{localStorage.setItem(projectKey("studio.anim.last"),id)}catch{}render();await showRig()
}
function selectDefaultBone(){if(!rig)return;if(!selectNode()){selectedBone=String(clip?.tracks[0]?.bone??rig.bones.find(b=>b.joint)?.id??rig.bones[0]?.id??"")}
  const track=clip?.tracks.find(t=>String(t.bone)===selectedBone&&t.path===channel)||clip?.tracks.find(t=>String(t.bone)===selectedBone);if(track)channel=track.path}
function chooseBone(id){selectedBone=String(id);activeKey=null;selectDefaultBone();showHierarchy();showEditor();viewer?.select(id)}
function chooseRig(id){
  if(!confirmSwitch())return;++loadSeq;rig=library.rigs.find(r=>r.id===id);clip=null;original=null;asset=null;version=null;resetHistory();selectDefaultBone();render();showRig()
}
async function save(){
  if(!clip||busy)return false;busy=true;status();try{
    const data=await api("animation",{asset,expected:version,clip});const id=mapID(data.asset)||asset;await refresh();await getClip(id);toast("Нову версію збережено.");return true
  }catch(e){toast(e.message);return false}finally{busy=false;status()}
}
async function create(data){
  busy=true;status();try{const result=await api("animations",{clip:data});await refresh();const id=mapID(result.asset)||mapID(result.clip)||mapID(result.id);if(!id)throw Error("Бракує ID створеного кліпу.");await getClip(id);$("a-dialog").close();toast("Кліп додано до бібліотеки.")}
  catch(e){toast(e.message)}finally{busy=false;status()}
}
function filters(){for(const [id,attr,label] of [["collection-filter","collection","Усі колекції"],["category-filter","category","Усі категорії"]]){const node=$(id),value=node.value;const items=[...new Set(library.clips.map(c=>c[attr]).filter(Boolean))].sort();node.replaceChildren(option("",label),...items.map(x=>option(x,x)));if(items.includes(value))node.value=value}}
function showLibrary(){
  const q=$("search").value.trim().toLocaleLowerCase("uk");const cf=$("collection-filter").value,cat=$("category-filter").value;
  const items=library.clips.filter(c=>(!cf||cf===c.collection)&&(!cat||cat===c.category)&&[c.name,c.category,c.collection,...(Array.isArray(c.tags)?c.tags:[])].join(" ").toLocaleLowerCase("uk").includes(q));
  $("clip-count").textContent=library.clips.length;$("clips").replaceChildren(...items.map(c=>{
    const b=button("",async()=>{if(c.id!==asset&&confirmSwitch())try{await getClip(c.id)}catch(e){toast(e.message)}});
    b.append(el("strong",c.name),el("small",[round(c.duration||0,2)+" с",c.category||"",c.collection||""].filter(Boolean).join(" · ")));b.setAttribute("aria-pressed",String(c.id===asset));b.disabled=busy;return b
  }));
  if(!items.length)$("clips").append(el("p",library.clips.length?"Нічого не знайдено.":"Імпортуйте файл із рухом або створіть кліп для скелета.","empty-msg"));
  $("rigs").replaceChildren(...library.rigs.map(r=>{const b=button("",()=>chooseRig(r.id));b.append(el("strong",r.name),el("small",r.bones.filter(x=>x.joint).length+" кісток"+(r.skin?" · зі шкірою":"")));b.setAttribute("aria-pressed",String(r.id===rig?.id));b.disabled=busy;return b}));
}
function showHierarchy(){
  const h=$("bone-list");h.replaceChildren();const all=rig?.bones||[],q=$("bone-filter").value.toLowerCase(),ids=new Map(all.map(b=>[String(b.id),b]));$("bone-count").textContent=all.filter(b=>b.joint).length;
  for(const b of all.filter(x=>x.name.toLowerCase().includes(q)||String(x.id)===q)){
    let depth=0,parent=b.parent;const seen=new Set();while(parent!=null&&ids.has(String(parent))&&!seen.has(String(parent))){seen.add(String(parent));depth++;parent=ids.get(String(parent)).parent}
    const n=button("",()=>chooseBone(b.id),"bonebtn");n.style.paddingLeft=(8+Math.min(7,depth)*8)+"px";n.title=b.name+" · "+b.id;
    n.append(el("span",b.joint?"◈":"◇","bone-symbol"),el("span",b.name),el("span",String(b.id),"bone-extra"));n.setAttribute("aria-pressed",String(String(b.id)===selectedBone));h.append(n)
  }
}
async function showRig(){
  if(!viewer){return}
  const seq=++viewSeq;
  try{
    const signature=rig?rig.id+"|"+(rig.model||""):"";if(loadedRig!==signature){loadedRig=signature;await viewer.setRig(rig)}
    if(seq!==viewSeq)return;
    $("viewer-message").textContent=rig?"":"Імпортуйте анімацію або відкрийте скелет.";viewer.select(selectedBone);updatePose()
  }catch(e){if(seq===viewSeq){$("viewer-message").textContent=e.message;loadedRig=null}}
}
function updatePose(){viewer?.setPose(clipNow(),time)}
function transport(){
  const c=clipNow(),duration=span();$("play").textContent=playing?"Ⅱ Пауза":"▶ Пуск";
  for(const id of ["play","prev-frame","next-frame","stop","scrub","seek"])$(id).disabled=!c;
  $("loop").checked=Boolean(c?.loop);$("loop").disabled=!canEdit();
  $("speed").replaceChildren(...speedOptions());if(c&&!speeds.includes(c.speed||1))$("speed").add(option(c.speed,c.speed+"×"));$("speed").value=String(c?.speed||1);$("speed").disabled=!canEdit();
  $("edited").setAttribute("aria-pressed",String(!sourceView));$("original").setAttribute("aria-pressed",String(sourceView));$("original").disabled=!original;
  $("seek").max=round(duration,5);$("scrub").max=duration||1;$("tick-labels").replaceChildren(...[0,.25,.5,.75,1].map(n=>el("span",round(duration*n,2)+" с")));updateTime();
}
function updateTime(){const c=clipNow();$("seek").value=round(time,3);$("scrub").value=time;$("time-chip").textContent=time.toFixed(2)+" с";$("frame-label").textContent=c?"Кадр "+Math.round(time*(c.fps||30))+" · "+round(c.fps||30,3)+" FPS"+(c.fps?"":" перегляду"):""}
function pause(){playing=false;cancelAnimationFrame(frame);$("play").textContent="▶ Пуск"}
function setTime(t){pause();time=clamp(Number(t)||0,0,span());updateTime();updatePose();showEditor()}
function tick(now){const c=clipNow();if(!playing||!c)return;const duration=span();time+=(now-lastFrame)/1000;lastFrame=now;
  if(time>=duration){if(c.loop&&duration>0)time%=duration;else{setTime(duration);return}}updatePose();updateTime();frame=requestAnimationFrame(tick)}
function render(){showLibrary();showHierarchy();$("now-name").textContent=clip?.name||rig?.name||"Оберіть кліп";transport();showEditor();status();updatePose()}
$("fit").onclick=()=>viewer?.fit();for(const id of ["skeleton","mesh"])$(id).onchange=()=>viewer?.visibility($("mesh").checked,$("skeleton").checked);
$("play").onclick=()=>{if(playing){pause();showEditor();return}if(!clip)return;if(time>=span())time=0;playing=true;lastFrame=performance.now();$("play").textContent="Ⅱ Пауза";frame=requestAnimationFrame(tick)};
$("stop").onclick=()=>setTime(0);$("seek").onchange=e=>setTime(e.target.value);$("scrub").oninput=e=>setTime(e.target.value);
$("prev-frame").onclick=()=>setTime(time-1/(clipNow().fps||30));$("next-frame").onclick=()=>setTime(time+1/(clipNow().fps||30));
$("speed").onchange=e=>edit(()=>{clip.speed=Number(e.target.value)});$("loop").onchange=e=>edit(()=>{clip.loop=e.target.checked});
for(const [id,value] of [["edited",false],["original",true]])$(id).onclick=()=>{pause();sourceView=value;time=clamp(time,0,span());render()};
$("search").oninput=showLibrary;$("collection-filter").onchange=showLibrary;$("category-filter").onchange=showLibrary;$("bone-filter").oninput=showHierarchy;
$("undo").onclick=()=>undo();$("redo").onclick=()=>undo(true);$("save").onclick=save;
document.querySelectorAll("[data-tab]").forEach(b=>b.onclick=()=>{tab=b.dataset.tab;showEditor()});

function quatEuler(q){
  const [x,y,z,w]=q;const sy=clamp(2*(x*z+y*w),-1,1);
  const rx=Math.abs(sy)<.999999?Math.atan2(2*(x*w-y*z),1-2*(x*x+y*y)):Math.atan2(2*(y*z+x*w),1-2*(x*x+z*z));
  const rz=Math.abs(sy)<.999999?Math.atan2(2*(z*w-x*y),1-2*(y*y+z*z)):0;
  return [rx,Math.asin(sy),rz].map(v=>v*180/Math.PI)
}
function eulerQuat([x,y,z]){
  const [a,b,c]=[x,y,z].map(v=>v*Math.PI/360),c1=Math.cos(a),s1=Math.sin(a),c2=Math.cos(b),s2=Math.sin(b),c3=Math.cos(c),s3=Math.sin(c);
  return [s1*c2*c3+c1*s2*s3,c1*s2*c3-s1*c2*s3,c1*c2*s3+s1*s2*c3,c1*c2*c3-s1*s2*s3]
}
function convertTrack(track,next){
  if(next===track.interpolation)return;
  const values=track.interpolation==="CUBICSPLINE"?track.times.map((_,i)=>track.values[i*3+1]):track.values;
  if(next==="CUBICSPLINE"){track.values=values.flatMap(v=>[v.map(()=>0),v,v.map(()=>0)])}else{track.values=values}
  track.interpolation=next;
}
function relativeKeyTime(at){return clamp(at/speedOf(clip,channel),0,effectiveDuration(clip))}
function seekKey(at){activeKey=at;setTime(relativeKeyTime(at))}
function currentV(){const tr=currentTrack(),rest=selectNode()?.[components[channel]];return tr?.times.length?sampleTrack(tr,localTime()):rest}
function shiftKey(target,keep){
  const tr=currentTrack(),idx=tr?.times.findIndex(v=>Math.abs(v-activeKey)<timeEPS);if(idx==null||idx<0)return;
  const source=tr.times[idx];if(target<0||target>clip.duration||!Number.isFinite(target))throw Error("Час ключа має бути в межах кліпу.");
  if(Math.abs(target-source)<timeEPS)throw Error("Введіть інший час.");
  if(tr.times.some(v=>Math.abs(v-target)<timeEPS))throw Error("У цей момент уже є ключ.");
  const stride=tr.interpolation==="CUBICSPLINE"?3:1,values=copy(tr.values.slice(idx*stride,(idx+1)*stride));
  if(!keep){tr.times.splice(idx,1);tr.values.splice(idx*stride,stride)}
  const insert=tr.times.findIndex(v=>v>target),next=insert===-1?tr.times.length:insert;tr.times.splice(next,0,target);tr.values.splice(next*stride,0,...values);activeKey=target;time=relativeKeyTime(target);
}
function keyPanel(host){
  const b=selectNode(),c=clip,tr=currentTrack();
  if(!b){host.append(el("p","Виберіть кістку в ієрархії.","muted"));return}
  if(sourceView){host.append(el("p","Перегляд вихідної анімації. Щоб редагувати ключі, відкрийте поточну версію.","muted"));return}
  const ch=selector(Object.entries(paths),channel);ch.onchange=()=>{channel=ch.value;activeKey=null;showEditor()};
  const sr=selector(speeds.map(n=>[n,n+"×"]),c.channelSpeeds?.[selectedBone+":"+channel]||1);
  sr.disabled=!tr;
  sr.onchange=()=>edit(()=>{clip.channelSpeeds??={};clip.channelSpeeds[selectedBone+":"+channel]=Number(sr.value)});
  const interp=selector([["LINEAR","Лінійна"],["STEP","Крокова"],["CUBICSPLINE","Кубічна"]],tr?.interpolation||"LINEAR");
  interp.disabled=!tr;interp.onchange=()=>edit(()=>convertTrack(currentTrack(),interp.value));
  host.append(row(el("strong",b.name),field("Канал",ch),field("Темп каналу",sr),field("Інтерполяція",interp)));
  const v=currentV()||[0,0,0],vals=channel==="rotation"?quatEuler(v):v,controls=vals.map(n=>numberInput(n,null,null));
  const units=channel==="rotation"?"°":"";
  function writeValues(){const xyz=controls.map(x=>x.valueAsNumber);if(xyz.some(x=>!Number.isFinite(x)))throw Error("Перевірте координати ключа.");
    const at=localTime();activeKey=at;return setKey(clip,selectedBone,channel,at,channel==="rotation"?eulerQuat(xyz):xyz)}
  const keyControls=row(...controls.map((n,i)=>field(["X","Y","Z"][i]+units,n)),button("Записати ключ",()=>edit(writeValues),"primary"));
  host.append(keyControls);
  if(tr?.times.length){
    const k=tr.times.findIndex(v=>Math.abs(v-localTime())<timeEPS);if(activeKey!=null&&!tr.times.some(v=>Math.abs(v-activeKey)<timeEPS))activeKey=null;
    const idx=k>=0?k:Math.max(0,tr.times.findIndex(v=>v>=localTime()));const start=Math.max(0,Math.min(tr.times.length-40,idx-19)),end=Math.min(tr.times.length,start+40);const marks=el("div",null,"keys");
    if(start>0)marks.append(button("…",()=>seekKey(tr.times[Math.max(0,start-20)])));
    for(let i=start;i<end;i++){const at=tr.times[i],n=button(round(at)+" с",()=>seekKey(at));n.setAttribute("aria-pressed",String(activeKey!=null&&Math.abs(activeKey-at)<timeEPS));marks.append(n)}
    if(end<tr.times.length)marks.append(button("…",()=>seekKey(tr.times[Math.min(tr.times.length-1,end+19)])));
    host.append(marks);
    if(activeKey!=null){
      const target=numberInput(activeKey,0,clip.duration);
      host.append(row(field("Час ключа, с",target),button("Перемістити",()=>edit(()=>shiftKey(target.valueAsNumber,false))),
        button("Копіювати",()=>{clipboard={path:channel,value:copy(sampleTrack(tr,activeKey))};toast("Значення ключа скопійовано.");showEditor()}),
        button("Дублювати",()=>edit(()=>shiftKey(target.valueAsNumber,true))),
        button("Видалити",()=>edit(()=>{const result=removeKey(clip,selectedBone,channel,activeKey);activeKey=null;return result}))));
    }
  }
  if(clipboard?.path===channel)host.append(row(button("Вставити ключ у поточний момент",()=>edit(()=>{activeKey=localTime();return setKey(clip,selectedBone,channel,activeKey,clipboard.value)}))));
}
function clipPanel(host){
  const c=clip;const name=textInput(c.name),category=textInput(c.category),collection=textInput(c.collection),tags=textInput((c.tags||[]).join(", "), "text",500);
  const fps=numberInput(c.fps||30,1,240);
  host.append(row(field("Назва",name),field("FPS перегляду",fps)),row(field("Категорія",category),field("Колекція",collection),field("Теги через кому",tags)),
    row(button("Застосувати властивості",()=>edit(()=>{if(!name.value.trim()||!fps.reportValidity())throw Error("Перевірте назву та FPS.");Object.assign(clip,{name:name.value.trim(),category:category.value.trim(),collection:collection.value.trim(),fps:fps.valueAsNumber,tags:[...new Set(tags.value.split(",").map(v=>v.trim()).filter(Boolean))]})}))));
  const a=numberInput(0,0,c.duration),z=numberInput(c.duration,0,c.duration),len=numberInput(c.duration,.001,1200);
  host.append(row(field("Від, с",a),field("До, с",z),button("Обрізати",()=>edit(()=>{const next=trimClip(clip,a.valueAsNumber,z.valueAsNumber);activeKey=null;time=0;return next}))),
    row(field("Нова тривалість, с",len),button("Розтягнути в часі",()=>edit(()=>{
      if(!len.reportValidity()||len.valueAsNumber<=0)throw Error("Введіть додатну тривалість.");const ratio=len.valueAsNumber/clip.duration;
      for(const tr of clip.tracks){tr.times=tr.times.map(x=>x*ratio);if(tr.interpolation==="CUBICSPLINE")tr.values=tr.values.map((v,i)=>i%3===1?v:v.map(x=>x/ratio))}
      clip.duration=len.valueAsNumber;activeKey=null;time*=ratio
    })),button("Обернути рух",()=>edit(()=>{activeKey=null;return reverseClip(clip)}))));
}
function infoPanel(host){
  const c=clipNow(),r=rig,x=library.clips.find(i=>i.id===asset);const meta=c?.source??x?.source??r?.source;
  const source=typeof meta==="string"?meta:meta?.filename||meta?.name||meta?.file||meta?.format;
  const g=el("dl",null,"data-grid");
  g.append(...fixedField("Скелет",r?.name),...fixedField("Кісток / вузлів",(r?.bones.filter(b=>b.joint).length||0)+" / "+(r?.bones.length||0)),
    ...fixedField("Геометрія",r?.mesh?(r.skin?"Сітка з вагами":"Сітка"):"Лише каркас"),...fixedField("Джерело",source),
    ...fixedField("Орієнтація",r?.coordinateSystem||r?.orientation||"glTF · Y вгору"),
    ...fixedField("Тривалість ключів",c?round(c.duration,4)+" с":"—"),...fixedField("Тривалість перегляду",c?round(effectiveDuration(c),4)+" с":"—"),
    ...fixedField("FPS",c?.fps??"Без фіксованого FPS"),...fixedField("Канали / ключі",c?c.tracks.length+" / "+c.tracks.reduce((n,t)=>n+t.times.length,0):"—"));
  if(c?.retarget)g.append(...fixedField("Джерельний скелет",c.retarget.sourceRig||c.retarget.sourceRigId));
  host.append(g);
}
function versionsPanel(host){
  const records=library.clips.find(c=>c.id===asset)?.versions||[];if(!records.length){host.append(el("p","Збережіть кліп, щоб побачити його версії.","muted"));return}
  records.forEach((v,i)=>{const item=el("div",null,"record"),current=v.id===version;
    item.append(el("span","Версія "+(records.length-i)+(v.created?" · "+new Date(v.created).toLocaleString("uk-UA"):"")));
    const b=button(current?"Поточна":"Відновити",async()=>{if(!confirmSwitch())return;try{await api("restore",{asset,expected:version,version:v.id});await refresh();await getClip(asset);toast("Версію відновлено.")}catch(e){toast(e.message)}});b.disabled=current||busy;item.append(b);host.append(item)})
}
function showEditor(){const host=$("editor-panel");host.replaceChildren();document.querySelectorAll("[data-tab]").forEach(b=>b.setAttribute("aria-selected",String(b.dataset.tab===tab)));
  if(tab==="info"&&rig){infoPanel(host);return}if(!clip){host.append(el("p",rig?"Створіть кліп для цього скелета або виберіть готову анімацію.":"Імпортуйте персонажа або готовий рух, щоб відкрити редактор.","muted"));return}
  if(tab==="keys")keyPanel(host);else if(tab==="clip"){if(sourceView)host.append(el("p","Для редагування відкрийте поточну версію.","muted"));else clipPanel(host)}else if(tab==="versions")versionsPanel(host)
}
function nameDialog(title,value,fn){
  const host=dialog(title),form=el("form",null,"dialog-form"),name=textInput(value);name.required=true;const ok=el("button","Створити","primary");ok.type="submit";form.append(field("Назва кліпу",name),ok);host.append(form);name.focus();name.select();form.onsubmit=e=>{e.preventDefault();if(name.value.trim())fn(name.value.trim())}
}
$("new-clip").onclick=()=>{if(!rig||!confirmSwitch())return;nameDialog("Новий кліп","Новий рух",name=>create({id:crypto.randomUUID(),rigId:rig.id,name,duration:2,fps:30,tracks:[],speed:1,channelSpeeds:{},loop:true,category:"",collection:"",tags:[]}))};
$("duplicate").onclick=()=>{if(clip)nameDialog("Копія кліпу",clip.name+" · копія",name=>create({...copy(clip),id:crypto.randomUUID(),name}))};
function beginDownload(url){const u=new URL(url,location.origin);if(!inProjectMedia(u))throw Error("Неприпустима адреса файлу.");const a=el("a");a.href=u.href;a.download="";document.body.append(a);a.click();a.remove()}
$("export").onclick=()=>{if(!clip)return;const host=dialog("Експорт анімації");for(const [format,label] of [["glb","Завантажити GLB"],["json","Завантажити JSON Студії"]]){
    const btn=button(label,async()=>{if(dirty&&!await save())return;btn.disabled=true;
      try{const r=await api("animation-export",{asset,version,format});beginDownload(r.url);$("a-dialog").close()}catch(e){toast(e.message)}finally{btn.disabled=false}});host.append(btn)}
  const exportPanel=el("div");
  host.append(exportPanel);
  showUnrealExport(exportPanel,projectPrefix,api,async()=>{
    if(dirty&&!await save())return null;
    return {asset,version,rig};
  },beginDownload).catch(e=>toast(e.message));
};
function progress(host,label){
  const note=el("p",label,"dialog-hint");note.setAttribute("role","status");host.append(note);
  return value=>{note.textContent=value}
}
$("import").onclick=async()=>{
  if(!confirmSwitch())return;
  const host=dialog("Імпорт анімації"),file=el("input");file.type="file";file.multiple=true;file.accept=".fbx,.glb,.gltf,.bvh,.json,.bin,.png,.jpg,.jpeg,.webp";
  let picked=[];const zone=field("Виберіть файл або перетягніть його сюди",file);zone.className="dropzone";const accepted=el("p","FBX, GLB, glTF, BVH або JSON Студії. Для glTF додайте файли буферів і текстур.","dialog-hint");host.append(zone,accepted);
  function files(values){picked=Array.from(values);accepted.textContent=picked.map(f=>f.name).join(" · ")}
  file.onchange=()=>files(file.files);zone.ondragover=e=>{e.preventDefault();zone.classList.add("drag")};zone.ondragleave=()=>zone.classList.remove("drag");zone.ondrop=e=>{e.preventDefault();zone.classList.remove("drag");files(e.dataTransfer.files)};
  const name=textInput(""),scale=numberInput(1,.0001,10000),target=selector([["","Визначити автоматично"],...library.rigs.map(r=>[r.id,r.name])],"");
  host.append(field("Назва скелета (за бажанням)",name),row(field("Масштаб імпорту",scale),field("Сумісний скелет",target)));
  const add=button("Імпортувати файл",async()=>{
    const main=picked.filter(f=>/\.(fbx|glb|gltf|bvh|json)$/i.test(f.name));
    if(main.length!==1){report("Виберіть один основний файл і, за потреби, його супутні файли.");return}
    if(!scale.reportValidity())return;
    const data=new FormData();data.append("file",main[0]);for(const f of picked.filter(f=>f!==main[0]))data.append("sidecar",f);
    if(name.value.trim())data.append("name",name.value.trim());if(target.value)data.append("rig",target.value);data.append("scale",scale.value);
    add.disabled=true;report("Зчитуємо скелет і канали анімації…");
    try{const result=await api("animation-import",data);await refresh();const id=mapID(result.clips?.[0]);if(id)await getClip(id);else{dirty=false;chooseRig(result.rigId)}
      $("a-dialog").close();toast([result.reused?"Використано сумісний скелет.":"Імпорт завершено.","Додано кліпів: "+(result.clips?.length||0)+".",...(result.warnings||[])].join(" "))
    }catch(e){report(e.message)}finally{add.disabled=false}
  },"primary");host.append(add);const report=progress(host,"");
  try{
    const rigs=(await api("rigs")).assets||[];if(!$("a-dialog").open||$("dialog-title").textContent!=="Імпорт анімації"||!rigs.length)return;
    const selectorRig=selector(rigs.map(r=>[r.id,r.name]),rigs[0].id);
    const take=button("Додати зі Студії",async()=>{
      take.disabled=true;report("Готуємо скелет Студії…");
      try{const result=await api("animation-rig",{asset:selectorRig.value});await refresh();const id=mapID(result.clips?.[0]);if(id)await getClip(id);else{dirty=false;chooseRig(result.rigId)}$("a-dialog").close();toast("Скелет додано.")}catch(e){report(e.message)}finally{take.disabled=false}
    });host.append(row(field("Скелет із проєкту",selectorRig),take))
  }catch{}
};
let comparison=null,comparisonFrame=0;
function closePreview(){cancelAnimationFrame(comparisonFrame);comparisonFrame=0;comparison?.dispose();comparison=null}
$("a-dialog").addEventListener("close",closePreview);
function retarget(){
  if(!rig||!clip)return;const targets=library.rigs.filter(r=>r.id!==rig.id);
  const host=dialog("Перенести рух на скелет",true);closePreview();
  if(!targets.length){host.append(el("p","Для перенесення потрібен другий скелет. Імпортуйте іншого персонажа або додайте скелет із проєкту.","dialog-hint"));return}
  const targetSelect=selector(targets.map(r=>[r.id,r.name]),targets[0].id),title=textInput(clip.name+" · перенесення");
  const rootMode=selector([["scaled","За пропорціями"],["copy","У вихідному масштабі"],["inPlace","Рух на місці"]],"scaled"),scales=el("input");scales.type="checkbox";scales.checked=true;
  const rootBone=selector([["","Автоматично"],...rig.bones.map(b=>[String(b.id),b.name])],"");
  host.append(row(field("На скелет",targetSelect),field("Назва нового кліпу",title)),row(field("Рух кореня",rootMode),field("Коренева кістка",rootBone),field("Копіювати масштаб",scales)));
  const panel=el("div",null,"mapped"),tools=el("div",null,"tools");host.append(tools,panel);
  const report=progress(host,"");let dest=null,links={};const inputs=new Map();
  const key=()=>projectKey("studio.anim.mapping."+rig.id+"."+dest.id);
  function assign(mapping){for(const [id,input] of inputs){input.value=String(mapping[id]??"");links[id]=input.value}}
  function populate(){dest=targets.find(r=>r.id===targetSelect.value);links={};inputs.clear();panel.replaceChildren(el("h3","Вихідна кістка"),el("h3","Цільова кістка"));
    const available=[["","Пропустити"],...dest.bones.map(b=>[String(b.id),b.name])];for(const b of rig.bones){
      const input=selector(available,"");const k=String(b.id);input.setAttribute("aria-label","Відповідність для "+b.name);const label=el("label",b.name);
      input.onchange=()=>{links[k]=input.value};inputs.set(k,input);panel.append(label,input)}
    let saved=null;try{saved=JSON.parse(localStorage.getItem(key()))}catch{}assign(saved||autoMap(rig,dest));
  }
  tools.append(button("Автозіставлення",()=>assign(autoMap(rig,dest))),button("Очистити",()=>assign({})),button("Запам’ятати відповідності",()=>{try{localStorage.setItem(key(),JSON.stringify(links));report("Відповідності збережено на цьому комп’ютері.")}catch{report("Браузер не дозволив зберегти налаштування.")}}));
  targetSelect.onchange=populate;populate();
  function produce(){
    if(!title.value.trim())throw Error("Введіть назву цільового кліпу.");
    const result=retargetClip(rig,dest,clip,links,{rootMotion:rootMode.value,rootBone:rootBone.value||undefined,copyScale:scales.checked,name:title.value.trim()});
    result.clip.retarget={sourceRigId:rig.id,sourceAsset:asset,sourceVersion:version,mapping:{...links},rootMotion:rootMode.value,scale:result.scaleRatio};
    report(["Масштаб руху "+round(result.scaleRatio,3)+"×.",...result.warnings].join(" "));return result.clip;
  }
  const pv=el("div",null,"retarget-preview");
  const previewBtn=button("Переглянути результат",async()=>{closePreview();pv.replaceChildren();
    try{const c=produce();const canvas=el("canvas");pv.append(canvas);const {AnimationViewer}=await import("./animation-viewer.mjs");if(!canvas.isConnected)return;
      const local=new AnimationViewer(canvas,()=>{});comparison=local;await local.setRig(dest);if(local!==comparison)return;
      const start=performance.now();function animate(){if(comparison!==local)return;local.setPose(c,((performance.now()-start)/1000)%effectiveDuration(c));comparisonFrame=requestAnimationFrame(animate)}animate()
    }catch(e){report(e.message)}
  });
  host.append(row(previewBtn,button("Зберегти новий кліп",async()=>{try{const c=produce();if(confirmSwitch())await create(c)}catch(e){report(e.message)}},"primary")),pv);
}
$("retarget").onclick=retarget;
document.addEventListener("keydown",e=>{
  if($("a-dialog").open||e.target.closest("input,textarea,select"))return;
  if((e.metaKey||e.ctrlKey)&&e.code==="KeyZ"){e.preventDefault();undo(e.shiftKey)}
  if((e.metaKey||e.ctrlKey)&&e.code==="KeyS"){e.preventDefault();if(dirty)save()}
  if(e.code==="Space"&&e.target===document.body&&clip){e.preventDefault();$("play").click()}
});
window.addEventListener("beforeunload",e=>{if(dirty){e.preventDefault();e.returnValue=""}});
async function start(){
  try{await refresh();const requested=resolveAnimationSelection(location.search,library.clips);
    if(requested)await getClip(requested.asset,requested.version);
    else {let id;try{id=localStorage.getItem(projectKey("studio.anim.last"))}catch{}const chosen=library.clips.find(c=>c.id===id)||library.clips[0];
      if(chosen)await getClip(chosen.id);else if(library.rigs.length)chooseRig(library.rigs[0].id);else render()}
  }catch(e){const message=e.message.startsWith("animation_selection_")?(createLocalizer().locale==="uk"?"Запитана версія кліпу недоступна в цьому проєкті. Вибери кліп у бібліотеці.":"The requested clip version is unavailable in this project. Choose a clip from the library."):e.message;render();status(message);toast(message)}
  if(new URLSearchParams(location.search).get("tool")==="unreal"){
    if(clip)$("export").click();else $("import").click();
  }
  try{const {AnimationViewer}=await import("./animation-viewer.mjs");viewer=new AnimationViewer($("canvas"),chooseBone);await showRig()}
  catch(e){$("viewer-message").textContent="Перегляд 3D недоступний. "+e.message}
}
start();

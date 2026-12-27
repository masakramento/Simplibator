import {createLocalizer, initializeLanguage} from "./projects-i18n.mjs";
import {projectPrefix,inProjectMedia} from "./project-context.mjs";
import {mountTraining} from "./film-training-ui.mjs";
import {mountCharacterMotion} from "./character-motion-ui.mjs";

const $=id=>document.getElementById(id);
const locale=createLocalizer();
const words={
 director:["Film Director","Режисер фільму"],title:["Character workshop","Майстерня персонажів"],cast:["Character voices ↗","Озвучення персонажів ↗"],
 characters:["Characters","Персонажі"],new:["New character","Новий персонаж"],empty:["Create a character to prepare its reference sheet.","Створи персонажа, щоб підготувати його референси."],
 edit:["Edit character","Редагувати персонажа"],sheet:["Reference sheet","Референси"],training:["Train LoRA","Навчання LoRA"],motion:["Motion from video","Рух із відео"],capture:["Generate references","Генерація персонажа та ракурсів"],
 group:["Capture group","Група матеріалів"],detail:["Emotion, letter or sound","Назва емоції, літера або звук"],angle:["Camera angle","Ракурс"],anchor:["Identity reference","Зразок зовнішності"],
 prompt:["Generation prompt","Промпт генерації"],suggest:["Suggest a prompt","Підібрати промпт"],one:["Generate image","Згенерувати зображення"],batch:["Generate a set","Згенерувати серію"],
 genOptions:["Model, adapter and seed","Модель, адаптер і сід"],adapter:["SD 1.5 character LoRA","LoRA персонажа для SD 1.5"],strength:["LoRA strength","Сила LoRA"],
 denoise:["Change from reference (0.15–0.95)","Відхилення від зразка (0,15–0,95)"],seed:["Seed (optional)","Сід (необов’язково)"],
 addMedia:["Add existing material","Додати готові матеріали"],fromProject:["Film media","Медіа фільму"],sourceNote:["Source or rights note","Джерело або примітка про права"],
 attach:["Add selected media","Додати вибраний ресурс"],upload:["Import files…","Імпортувати файли…"],clips:["Use a video clip or one frame","Використати відеофрагмент або його кадр"],
 frame:["Frame number (from 0)","Номер кадру (від 0)"],extract:["Capture selected frame","Взяти кадр"],take:["Current Director take","Дубль режисера"],
 attachTake:["Add clip to sheet","Додати відеофрагмент"],review:["Review samples","Перевірка матеріалів"],filter:["Filter samples","Фільтр зразків"],
 reviewHelp:["Accept consistent samples for training. Set aside examples for validation against the trained adapter.","До навчання приймай зразки з упізнаваним персонажем. Окремі приклади відкладай для перевірки навченого адаптера."],
 name:["Character name","Ім’я персонажа"],visual:["Appearance and costume","Зовнішність і костюм"],trigger:["LoRA trigger","Тригер LoRA"],
 triggerHelp:["This word links your character to its adapter. Leave it blank to generate one.","Це слово пов’язує персонажа з адаптером. Залиши поле порожнім, щоб студія створила тригер."],
 save:["Save","Зберегти"],cancel:["Cancel","Скасувати"],auto:["Cycle through views","Чергувати ракурси"],none:["None","Без зразка"],noLora:["Base model only","Лише базова модель"],
 choose:["Choose media","Вибрати ресурс"],all:["All groups","Усі групи"],selected:["Selected group","Вибрана група"],
 pending:["Awaiting review","Очікує перевірки"],accepted:["Training","Навчання"],validation:["Validation only","Лише перевірка"],rejected:["Excluded","Відхилено"],
 caption:["Training caption","Підпис для навчання"],state:["Use this sample for","Призначення зразка"],saveSample:["Save review","Зберегти оцінку"],
 lead:["Use as first frame","На перший кадр"],last:["Use as final frame","На останній кадр"],shot:["Film shot","Кадр сценарію"],
 queued:["Queued","У черзі"],running:["Generating","Генерація"],stopping:["Stopping after current image","Зупинка після поточного зображення"],cancelled:["Cancelled","Скасовано"],
 failed:["Failed","Помилка"],completed:["Completed","Готово"],interrupted:["Interrupted","Перервано"],refresh:["Reload sheet","Оновити перелік"],
 current:["Current adapter","Поточний адаптер"],untitled:["Untitled","Без назви"],noSamples:["No samples in this view yet.","У цій групі поки немає зразків."],
 inspect:["Inspect image","Переглянути зображення"],closeView:["Close","Закрити"],prev:["Previous","Назад"],next:["Next","Далі"],original:["Download original","Завантажити оригінал"],
 classify:["Edit capture group and view","Змінити групу та ракурс"]
};
export const l=(en,uk)=>locale.locale==="uk"?uk:en;
const t=key=>words[key]?l(...words[key]):key;
export const elem=(tag,txt,cls)=>{const e=document.createElement(tag);if(txt!=null)e.textContent=txt;if(cls)e.className=cls;return e};
export async function api(path,body){
 if(!projectPrefix)throw Error(l("Open a Film project first.","Спочатку відкрий проєкт фільму."));
 const res=await fetch(projectPrefix+"/api/"+path,body===undefined?{cache:"no-store"}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
 const data=await res.json();if(!res.ok)throw Error(data.error||String(res.status));return data;
}
const endpoint=(verb,body)=>api("stages/characters"+verb,body);
let people=[],groups=[],angles=[],assets=[],charactersJobs=[],char=null,director=null,tab="sheet",adapters=[],batchJob=null,watch=null;
let editing=false,writing=false,projectName="";
const isRunning=job=>job && ["running","queued","stopping"].includes(job.state);
const revision=()=>({characterId:char.id,revision:char.revision});
const currentGroup=()=>groups.find(g=>g.id===$("group").value);
const select=(el,opts,desired)=>{el.replaceChildren(...opts.map(([value,label])=>new Option(label,value)));if(opts.some(([v])=>v===desired))el.value=desired;};
function notice(msg="",error=false){$("notice").textContent=msg;$("notice").classList.toggle("error",error);}
async function action(fn){
 if(writing)return;
 writing=true;notice();
 try{await fn()}catch(e){notice(e.message,true)}finally{writing=false;}
}
function mediaUrl(value){
 if(!value)return "";
 const url=new URL(value,location.origin);
 return inProjectMedia(url)?url.href:"";
}
function ref(value){if(!value)return null;const [asset,revision]=value.split("/");return {asset,revision};}
const key=a=>a.id+"/"+a.revision;
const matches=i=>i.category===$("group").value && (!i.category.endsWith("-custom")||i.detail===$("detail").value.trim());
const groupLabel=id=>groups.find(g=>g.id===id)?.name[locale.locale]||id;
function renderPeople(){
 const p=$("people");p.replaceChildren();
 for(const row of people){
  const b=elem("button",row.name,"cw-person");b.type="button";b.setAttribute("aria-pressed",String(row.id===char?.id));b.onclick=()=>action(()=>choose(row.id));p.append(b);
 }
}
function renderSources(){
 const media=assets.filter(a=>a.mediaType==="image"||a.mediaType==="video");
 const images=media.filter(a=>a.mediaType==="image");
 select($("anchor"),[["auto",l("Auto · approved reference or first image","Авто · схвалений зразок або перше зображення")],["none",t("none")],...images.map(a=>[key(a),a.name])],$("anchor").value);
 select($("source"),[["",t("choose")],...media.map(a=>[key(a),a.name])],$("source").value);
 const takes=(director?.shots||[]).filter(s=>s.take);
 select($("take"),[["",t("choose")],...takes.map((s,i)=>[s.take.id,(i+1)+". "+(director.plan.shots.find(a=>a.id===s.id)?.prompt||"").slice(0,68)])],$("take").value);
 select($("gen-adapter"),[["",t("noLora")],...adapters.filter(a=>a.model==="sd15"&&a.characterId===char?.id).map(a=>[a.id,a.name+" · "+a.sha256.slice(0,8)])],$("gen-adapter").value);
}
async function refreshAssets(){assets=(await api("project-assets")).assets;renderSources();}
function render(){
 document.querySelectorAll("[data-cw]").forEach(e=>e.textContent=t(e.dataset.cw));$("film-name").textContent=projectName;
 renderPeople();$("empty").hidden=!!char;$("character").hidden=!char;if(!char)return;
 $("name").textContent=char.name;$("identity").textContent=char.trigger+" · "+char.revision.slice(0,8);
 $("tab-samples").setAttribute("aria-pressed",String(tab==="sheet"));$("tab-training").setAttribute("aria-pressed",String(tab==="training"));
 $("tab-motion").setAttribute("aria-pressed",String(tab==="motion"));
 $("samples").hidden=tab!=="sheet";$("training").hidden=tab!=="training";$("motion").hidden=tab!=="motion";
 select($("group"),groups.map(g=>[g.id,g.name[locale.locale]]),$("group").value);
 select($("angle"),[["",t("auto")],...angles.map(a=>[a.id,a.name[locale.locale]])],$("angle").value);
 select($("filter"),[["all",t("all")],["selected",t("selected")],...["pending","accepted","validation","rejected"].map(i=>[i,t(i)])],$("filter").value);
 renderSources();groupState();renderGallery();renderJob();
 if(tab==="training")training.render();
 if(tab==="motion")motion.render();
}
function groupState(){
 const g=currentGroup();if(!g)return;
 $("detail-label").hidden=!g.id.endsWith("-custom");
 const samples=char.items.filter(matches), accepted=samples.filter(i=>i.state==="accepted").length;
 $("coverage").textContent=l("Training samples: ","Зразки для навчання: ")+accepted+" / "+g.goal+l(" suggested · awaiting review: "," рекомендовано · очікують перевірки: ")+samples.filter(i=>i.state==="pending").length;
 const motion=g.id==="motion";
 for(const id of ["generate","batch","suggest"])$(id).disabled=motion||isRunning(batchJob);
 $("batch").textContent=t("batch")+" ("+Math.min(10,Math.max(1,g.goal-accepted-samples.filter(i=>i.state==="pending").length))+")";
}
let viewing=[],position=0;
function showSample(samples,index){
 viewing=samples;position=index;
 const item=samples[index],url=mediaUrl(item?.url);if(!url)return;
 $("sample-title").textContent=char.name+" · "+groupLabel(item.category);
 $("view-image").src=url;$("view-image").alt=item.caption;$("view-caption").textContent=item.caption;
 $("view-count").textContent=(index+1)+" / "+samples.length;$("view-file").href=url;
 $("view-prev").disabled=index===0;$("view-next").disabled=index===samples.length-1;
 if(!$("sample-view").open)$("sample-view").showModal();
}
$("close-view").onclick=()=>$("sample-view").close();
$("view-prev").onclick=()=>showSample(viewing,position-1);
$("view-next").onclick=()=>showSample(viewing,position+1);
$("sample-view").addEventListener("keydown",e=>{
 if(e.key==="ArrowLeft"&&position>0)$("view-prev").click();
 if(e.key==="ArrowRight"&&position<viewing.length-1)$("view-next").click();
});
function renderGallery(){
 const out=$("gallery"),filter=$("filter").value;out.replaceChildren();
 const items=char.items.filter(i=>filter==="selected"?matches(i):["all",""].includes(filter)||i.state===filter);
 const portraits=char.items.filter(i=>i.kind==="image"&&i.state!=="rejected");
 const identity=portraits.find(i=>i.state==="accepted"&&i.category==="neutral")||portraits.find(i=>i.state==="accepted")||portraits[0];
 const portrait=$("portrait");portrait.hidden=!identity;
 if(identity){portrait.firstElementChild.src=mediaUrl(identity.url);portrait.setAttribute("aria-label",t("inspect")+" · "+char.name);portrait.onclick=()=>showSample(portraits,portraits.indexOf(identity));}
 const images=items.filter(i=>i.kind==="image").reverse();
 if(!items.length){out.append(elem("small",t("noSamples")));return;}
 for(const item of [...items].reverse()){
  const c=elem("article",null,"cw-card"),preview=elem(item.kind==="video"?"video":"img");const url=mediaUrl(item.url);
  if(url)preview.src=url;if(item.kind==="video"){preview.controls=true;preview.preload="metadata"}else{preview.loading="lazy";preview.alt=item.caption;}
  const cap=elem("textarea");cap.rows=2;cap.value=item.caption;cap.maxLength=500;cap.setAttribute("aria-label",t("caption"));
  const choice=elem("select");choice.setAttribute("aria-label",t("state"));select(choice,["pending","accepted","validation","rejected"].map(k=>[k,t(k)]),item.state);
  const classify=elem("details"),summary=elem("summary",t("classify"));classify.append(summary);
  let edits=null;
  classify.ontoggle=()=>{
   if(!classify.open||edits)return;
   const category=elem("select"),angle=elem("select"),detail=elem("input");detail.maxLength=90;detail.value=item.detail||"";
   select(category,groups.map(g=>[g.id,groupLabel(g.id)]),item.category);
   select(angle,angles.map(a=>[a.id,a.name[locale.locale]]),item.angle);
   const label=(title,input)=>{const lab=elem("label");input.setAttribute("aria-label",t(title));lab.append(elem("span",t(title)),input);return lab;};
   const named=label("detail",detail),sync=()=>{named.hidden=!category.value.endsWith("-custom");};
   category.onchange=sync;sync();classify.append(label("group",category),named,label("angle",angle));
   edits=()=>({category:category.value,detail:named.hidden?"":detail.value,angle:angle.value});
  };
  const b=elem("button",t("saveSample"),"action action-secondary");b.type="button";b.onclick=()=>action(async()=>{
   await setChar((await endpoint("/review",{...revision(),sample:item.id,state:choice.value,caption:cap.value,...(edits?edits():{})})).character);
  });
  let panel=preview;
  if(item.kind==="image"&&url){
   panel=elem("a",null,"cw-zoom");panel.href=url;panel.setAttribute("aria-label",t("inspect")+" · "+(item.caption||groupLabel(item.category)));
   panel.onclick=e=>{if(!e.ctrlKey&&!e.metaKey){e.preventDefault();showSample(images,images.indexOf(item));}};panel.append(preview);
  }
  c.append(panel,elem("strong",groupLabel(item.category)+(item.detail?" · "+item.detail:"")),elem("small",(angles.find(a=>a.id===item.angle)?.name[locale.locale]||item.angle)+" · "+t(item.state)),cap,choice,b);
  if(item.kind==="image" && director?.plan?.shots?.length){
   const d=elem("details"),summary=elem("summary",t("shot")),which=elem("select");select(which,director.plan.shots.map((s,i)=>[s.id,(i+1)+". "+s.prompt.slice(0,48)]),"");
   const box=elem("div",null,"cw-actions");for(const [side,cmd] of [["first","lead"],["last","last"]]){
    const btn=elem("button",t(cmd),"action action-secondary");btn.type="button";btn.onclick=()=>action(async()=>{
     const res=await endpoint("/use-frame",{...revision(),sample:item.id,side,shot:which.value,expectedPlan:director.revision});
     director=res.director;notice(l("Saved the shot’s guide.","Збережено референс вибраного кадру."));
    });box.append(btn);
   }d.append(summary,which,box);c.append(d);
  }c.append(classify);out.append(c);
 }
}
async function setChar(value){
 char=value;people=(await endpoint("")).characters;render();
}
async function choose(id){
 motion.reset();render();
 char=(await endpoint("/"+id)).character;
 history.replaceState(null,"","#"+char.id);$("prompt").value="";$("anchor").value="";$("detail").value="";
 const j=charactersJobs.find(j=>j.character===id);batchJob=j||null;
 await training.load();if(tab==="motion")await motion.load();render();if(isRunning(batchJob))watchJob();
}
function options(){
 return {...revision(),category:$("group").value,detail:$("detail").value,
   angle:$("angle").value||null,index:char.items.filter(matches).length};
}
async function captureOptions(){
 const setup=options();const prompt=await endpoint("/prompt",setup);
 return {...setup,angle:prompt.angle,caption:prompt.caption,sourceNote:$("source-note").value};
}
$("suggest").onclick=()=>action(async()=>{$("prompt").value=(await endpoint("/prompt",options())).prompt;});
async function generate(batch){
 const args=options(), count=batch?Math.min(10,Math.max(1,currentGroup().goal-char.items.filter(i=>matches(i)&&["pending","accepted"].includes(i.state)).length)):1;
 const anchor=$("anchor").value;
 const result=await endpoint("/generate",{...args,count,autoAnchor:anchor!=="none",reference:anchor.includes("/")?ref(anchor):null,prompt:$("prompt").value,
    adapterId:$("gen-adapter").value||null,strength:Number($("strength").value),denoise:Number($("denoise").value),seed:$("seed").value===""?null:Number($("seed").value)});
 batchJob=result.job;renderJob();groupState();watchJob();
}
$("generate").onclick=()=>action(()=>generate(false));$("batch").onclick=()=>action(()=>generate(true));
function renderJob(){
 const w=$("capture-job");w.replaceChildren();if(!batchJob||batchJob.character!==char.id)return;
 const label=elem("p",t(batchJob.state)+" · "+batchJob.done+"/"+batchJob.total+(batchJob.detail?" · "+batchJob.detail:""));w.append(label);
 if(isRunning(batchJob)){const progress=elem("progress");progress.max=batchJob.total;progress.value=batchJob.done;w.append(progress);
 const cancel=elem("button",t("cancel"),"action action-secondary");cancel.type="button";cancel.onclick=()=>action(async()=>{batchJob=(await endpoint("/cancel",{jobId:batchJob.id})).job;renderJob()});w.append(cancel);}
}
function watchJob(){
 clearTimeout(watch);const job=batchJob;if(!isRunning(job))return;
 watch=setTimeout(async()=>{try{
  if(!batchJob||batchJob.id!==job.id)return;
  const result=(await endpoint("/job/"+job.id)).job;if(batchJob?.id!==job.id)return;
  const added=result.done!==batchJob.done;batchJob=result;renderJob();
  if(added||!isRunning(result)){char=(await endpoint("/"+char.id)).character;await refreshAssets();groupState();renderGallery();}
  if(isRunning(result))watchJob();
 }catch(e){notice(e.message,true);}},1600);
}
$("attach").onclick=()=>action(async()=>{const asset=ref($("source").value);if(!asset)throw Error(t("choose"));
 await setChar((await endpoint("/attach",{...await captureOptions(),asset})).character);});
$("extract").onclick=()=>action(async()=>{await setChar((await endpoint("/frame",{...await captureOptions(),asset:ref($("source").value),frame:Number($("frame").value)})).character);await refreshAssets();});
$("attach-take").onclick=()=>action(async()=>{await setChar((await endpoint("/take",{...await captureOptions(),category:"motion",take:$("take").value})).character);await refreshAssets();});
$("upload").onchange=()=>action(async()=>{
 const files=[...$("upload").files];$("upload").value="";
 for(const file of files){
  const answer=await fetch(projectPrefix+"/api/project-assets?name="+encodeURIComponent(file.name),{method:"POST",headers:{"Content-Type":"application/octet-stream"},body:file});
  const body=await answer.json();if(!answer.ok)throw Error(body.error);
  char=(await endpoint("/attach",{...await captureOptions(),asset:{asset:body.asset.id,revision:body.asset.revision}})).character;
 }await refreshAssets();await setChar(char);
});
$("group").onchange=()=>{$("prompt").value="";groupState();renderGallery()};$("detail").oninput=()=>{groupState();renderGallery()};
$("angle").onchange=()=>{$("prompt").value=""};$("filter").onchange=renderGallery;
function metadata(edit){editing=edit;$("metadata-title").textContent=t(edit?"edit":"new");$("character-name").value=edit?char.name:"";
 $("description").value=edit?char.description:"";$("trigger").value=edit?char.trigger:"";$("trigger").disabled=edit;$("metadata-error").textContent="";$("metadata").showModal();}
$("new").onclick=()=>metadata(false);$("edit").onclick=()=>metadata(true);$("close").onclick=()=>$("metadata").close();
$("metadata-form").onsubmit=async e=>{e.preventDefault();const submit=e.submitter;submit.disabled=true;
 try{const result=await endpoint(editing?"/edit":"/create",{...(editing?revision():{}),name:$("character-name").value,description:$("description").value,trigger:$("trigger").value});$("metadata").close();
 people=(await endpoint("")).characters;await choose(result.character.id);}
 catch(e){$("metadata-error").textContent=e.message;}finally{submit.disabled=false;}};
$("tab-samples").onclick=()=>{tab="sheet";render();};
$("tab-training").onclick=()=>action(async()=>{tab="training";await training.load();render();});
$("tab-motion").onclick=()=>action(async()=>{tab="motion";render();await motion.load();render();});
const training=mountTraining({host:$("training"),api,character:()=>char,tr:l,report:notice,onModels:rows=>{adapters=rows;renderSources();}});
const motion=mountCharacterMotion({host:$("motion"),api,character:()=>char,tr:l,report:notice,
 onCharacter:value=>{if(value.id===char?.id){char=value;people=people.map(p=>p.id===value.id?{...p,name:value.name}:p);render();}}});
initializeLanguage(locale,()=>{if(groups.length)render();else document.querySelectorAll("[data-cw]").forEach(e=>e.textContent=t(e.dataset.cw));});
async function init(){
 const [p,lib,media,d]=await Promise.all([api("project"),endpoint(""),api("project-assets"),api("director")]);
 projectName=p.project.name;people=lib.characters;groups=lib.groups;angles=lib.angles;charactersJobs=lib.jobs;assets=media.assets;director=d;
 const wanted=location.hash.slice(1);const id=people.find(i=>i.id===wanted)?.id||people[0]?.id;
 if(id)await choose(id);else render();
 if(id && ["training","motion"].includes(wanted))$("tab-"+wanted).click();
}
init().catch(e=>notice(e.message,true));

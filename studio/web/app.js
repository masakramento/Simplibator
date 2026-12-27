"use strict";
import {inProjectMedia,projectKey,projectPrefix} from "./project-context.mjs";
import {videoLocale} from "./video-i18n.mjs";
const $ = id => document.getElementById(id);
const paths = {
  folder:"M3 6h6l2 2h10v11H3z",sliders:"M4 7h6m4 0h6M4 17h10m4 0h2M10 4v6m6 4v6",
  layers:"m12 3 9 5-9 5-9-5z M3 12l9 5 9-5M3 16l9 5 9-5",plus:"M12 5v14M5 12h14",
  frame:"M8 4H4v4m12-4h4v4M4 16v4h4m12-4v4h-4M8 15l3-3 3 2 3-4",
  compare:"M3 5h18v14H3z M12 3v18",expand:"M8 3H3v5m13-5h5v5M3 16v5h5m13-5v5h-5",
  box:"m12 3 8 4.5v9L12 21l-8-4.5v-9z M4 7.5l8 4.5 8-4.5m-8 4.5v9",
  open:"M13 4h7v7m0-7-10 10m-1-9H4v15h15v-5",spark:"m11 3 2.2 6.8L20 12l-6.8 2.2L11 21l-2.2-6.8L2 12l6.8-2.2z M19 2v4m-2-2h4",
  arrow:"M4 12h15m-6-6 6 6-6 6",history:"M3 5v5h5M4 9a8 8 0 1 1 .5 8M12 7v5l3 2",
  close:"m6 6 12 12M6 18 18 6",world:"M3 18 9 7l5 8 2-4 5 7z M16 5h2",
  user:"M15 8a3 3 0 1 1-6 0 3 3 0 1 1 6 0z M5 20v-2a7 7 0 0 1 14 0v2",
  effects:"m12 3 2.2 6.8L21 12l-6.8 2.2L12 21l-2.2-6.8L3 12l6.8-2.2z",
  motion:"m13 6 3 3-4 5 4 5m-8-1 3-5-3-3M3 8h4m-5 5h3 M18 4h1",
  map:"m3 5 6-2 6 3 6-2v15l-6 2-6-3-6 2z M9 3v15m6-12v15",
  book:"M12 6q-4-4-9-2v14q5-2 9 2 4-4 9-2V4q-5-2-9 2z M12 6v14",
  game:"M7 7h10q3 0 4 8t-4 3l-2-2H9l-2 2q-5 5-4-3t4-8z M8 10v4m-2-2h4m5-1h.1m2 2h.1",
  film:"M3 7h18v13H3z M4 7l-1-4h17l1 4M7 3l3 4m3-4 3 4",
  note:"M5 3h10l4 4v14H5z M14 3v5h5m-11 4h8m-8 4h6",chat:"M3 4h18v13H9l-5 4v-4H3z",
  check:"m4 12 5 5 11-11",restore:"M4 5v5h5m-5-1a8 8 0 1 1 1 9",image:"M3 4h18v16H3z m0 12 6-6 5 5 3-3 4 4M16 8h.1"
};
function el(tag, cls, value) {
  const n=document.createElement(tag);
  if(cls)n.className=cls;
  if(value!=null)n.textContent=value;
  return n;
}
function icon(name) {
  const holder=el("i"); holder.dataset.icon=name; holder.setAttribute("aria-hidden","true");
  const ns="http://www.w3.org/2000/svg", svg=document.createElementNS(ns,"svg"), path=document.createElementNS(ns,"path");
  svg.setAttribute("viewBox","0 0 24 24");path.setAttribute("d",paths[name]||paths.note);
  svg.append(path);holder.append(svg);return holder;
}
document.querySelectorAll("[data-icon]").forEach(n=>n.replaceWith(icon(n.dataset.icon)));
const navIcons=["world","user","box","effects","motion","map","book","game","film"];
const kindNames={image:"Зображення",scene:"3D-сцена",game:"Проєкт гри",video:"Відео",note:"Нотатка",chat:"Відповідь чату"};
const kindIcons={image:"image",scene:"box",game:"game",video:"film",note:"note",chat:"chat"};
const actions={
  refine:["Змінити зображення","Застосувати","Опишіть зміни до поточного зображення…","image"],
  image:["Зображення","Згенерувати","Опишіть вигляд, кольори та настрій зображення…","image"],
  chat:["Локальний чат","Надіслати","Напишіть запит до локального помічника…","chat"],
  note:["Нотатка","Зберегти","Запишіть ідею або побажання для цього об’єкта…",null],
  scene:["Сцена містка · Blender","Створити сцену","Побажання до шаблону сцени містка…","blender"],
  game:["Демогра · Godot","Зібрати демогру","Опишіть задум для демогри…","game"],
  video:["Катсцена · LTX 2.5","Згенерувати","Опишіть сцену, рух і роботу камери…","video"],
  effect:["Світляки у сцені","Створити ефект","Побажання до сцени зі світляками…","blender"],
  animation:["Проліт камери","Створити анімацію","Побажання до прольоту камери…","blender"]
};
const stageActions=[["image"],["image"],["image"],["effect"],["animation"],["scene","image"],[],["game"],["video"]];
const placeholders=["Опишіть свій світ","Створіть персонажа","Додайте об’єкт","Додайте ефект","Додайте анімацію","Зберіть сцену","Запишіть правила або сюжет","Створіть проєкт гри","Додайте катсцену"];
const draftText=new Map();
const videoDrafts=new Map();
let videoImages=null, videoLoading=false, videoLoadError=false;
let state=null,stageId=1,assetId=null,viewId=null,action=null,busy=false,modelShown=false;
let noticeTimer=null;
function persist(){try{localStorage.setItem(projectKey("studio.selection"),JSON.stringify({stageId,assetId}))}catch{}}
try{const x=JSON.parse(localStorage.getItem(projectKey("studio.selection")));if(x){stageId=x.stageId;assetId=x.assetId}}catch{}
if(new URLSearchParams(location.search).get("tool")==="ltx25"){stageId=9;assetId=null;action="video"}
const workflowStage=new URLSearchParams(location.search).get("stage");
if(["1","2","3","4","5","6","8"].includes(workflowStage)){stageId=Number(workflowStage);assetId=null;action=null}
function stage(){return state.stages.find(s=>s.id===stageId)||state.stages[0]}
function asset(){return stage()?.assets.find(a=>a.id===assetId)}
function versions(){return asset()?.versions||[]}
function picked(){return versions().find(v=>v.id===viewId)}
function versionNo(v){return versions().length-versions().indexOf(v)}
function notify(message){clearTimeout(noticeTimer);$("notice").textContent=message;$("notice").hidden=false;noticeTimer=setTimeout(()=>{$("notice").hidden=true},6000)}
function validURL(raw){if(!raw||typeof raw!=="string")return null;try{const u=new URL(raw,location.origin);return inProjectMedia(u)?u.href:null}catch{return null}}
function opButton(title,cls,fn,symbol){const b=el("button",cls);b.type="button";if(symbol)b.append(icon(symbol));b.append(title);b.addEventListener("click",fn);return b}
function date(v){if(!v)return "";const d=new Date(v);return Number.isNaN(+d)?"":d.toLocaleString("uk-UA",{day:"2-digit",month:"short",hour:"2-digit",minute:"2-digit"})}
async function api(path,body){
  const opts=body?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}:{cache:"no-store"};
  const resp=await fetch("./api/"+path,opts);let data;try{data=await resp.json()}catch{throw Error("Сервер повернув неочікувану відповідь.")}
  if(!resp.ok||data.ok===false)throw Error(typeof data.error==="string"?data.error:data.message||"Не вдалося виконати дію.");
  return data;
}
async function refresh(){
  state=await api("state");const s=stage();stageId=s.id;
  if(!asset())assetId=s.assets[0]?.id??null;
  if(!picked())viewId=asset()?.current??null;
  $("boot").hidden=true;$("workspace").hidden=false;render();
}
function renderNav(){
  $("stages").replaceChildren(...state.stages.map(s=>{
    const b=opButton("","stage-btn"+(s.id===stageId?" active":""),()=>{
      saveDraft();stageId=s.id;assetId=null;viewId=null;action=null;modelShown=false;
      assetId=stage().assets[0]?.id??null;viewId=asset()?.current??null;render();persist();
    },navIcons[s.id-1]);
    b.append(el("span","",s.title));b.setAttribute("aria-current",s.id===stageId?"step":"false");b.disabled=busy;return b;
  }));
}
function saveDraft(){if(assetId!=null)draftText.set(assetId,$("prompt").value)}
function media(v){
  if(!v){const wrap=el("div","placeholder");wrap.append(icon(navIcons[stageId-1]),el("h3","",placeholders[stageId-1]||"Почніть роботу"),el("p","",asset()?"Перший результат з’явиться тут. Напишіть запит нижче.":"Додайте об’єкт, щоб зберігати його варіанти."));return wrap}
  const src=validURL(v.preview)||((v.kind==="image"||v.kind==="video")?validURL(v.url):null);
  if(src){const n=el(v.kind==="video"?"video":"img");n.src=src;
    if(n.tagName==="VIDEO"){n.controls=true;n.playsInline=true;n.preload="metadata"}else{n.alt=asset().name+" — версія "+versionNo(v)}
    n.addEventListener("error",()=>{const p=el("div","placeholder");p.append(icon("frame"),el("p","","Файл перегляду недоступний."));n.replaceWith(p)},{once:true});return n;
  }
  return el("div","document-preview",v.reply||v.prompt||kindNames[v.kind]||"Версія");
}
function renderPreview(){
  const v=picked(),viewer=$("viewer");viewer.replaceChildren();const model=validURL(v?.modelUrl);
  if(model&&modelShown){const frame=el("iframe","model-frame");frame.src="./viewer.html?model="+encodeURIComponent(new URL(model).pathname);frame.title="Інтерактивний 3D-перегляд";viewer.append(frame)}else{viewer.append(media(v))}
  if(v){const tag=el("span","preview-tag");tag.append(icon(kindIcons[v.kind]),kindNames[v.kind]||"Версія");viewer.append(tag)}
  if(model){const b=opButton(modelShown?"Зображення":"Обертати у 3D","model-toggle",()=>{modelShown=!modelShown;renderPreview()},modelShown?"image":"box");viewer.append(b)}
  $("compare").disabled=!v||!asset()?.current||asset()?.current===v.id;
  $("expand").disabled=!v;$("file-link").hidden=!validURL(v?.url);$("file-link").href=validURL(v?.url)||"";
}
function renderHistory(){
  const all=versions(),v=picked();$("history-count").textContent=all.length;
  const host=$("versions");host.replaceChildren();
  if(!all.length)host.append(el("p","empty-hist","Збережені версії з’являться тут."));
  all.forEach(item=>{
    const b=opButton("","version"+(v?.id===item.id?" selected":""),()=>{viewId=item.id;modelShown=false;renderPreview();renderHistory()});b.disabled=busy;
    const src=validURL(item.preview);
    if(src&&item.kind!=="video"){const img=el("img","thumb");img.src=src;img.alt="";b.append(img)}else{const thumb=el("div","thumb");thumb.append(icon(kindIcons[item.kind]));b.append(thumb)}
    const desc=el("div","vbody");desc.append(el("span","vtitle","Версія "+versionNo(item)),el("span","vdate",[item.id===asset().current?"Поточна":"",date(item.created)].filter(Boolean).join(" · ")));b.append(desc);
    if(item.approved){const mark=el("span","check");mark.title="Затверджено";mark.append(icon("check"));b.append(mark)}
    host.append(b);
  });
  const info=$("version-info");info.replaceChildren();if(!v)return;
  if(v.approved){const p=el("span","pill","Затверджено");info.append(p)}
  info.append(el("div","detail-head","Запит до версії"),el("div","detail-body",v.prompt||"Початкова версія проєкту."));
  if(v.reply&&v.kind!=="chat")info.append(el("p","hint",v.reply));
  const btns=el("div","record-actions");
  if(v.kind==="game")btns.append(opButton("Грати з поточними ефектами","text-btn",async()=>{try{await api("play",{asset:assetId,version:viewId});notify("Гру запущено")}catch(e){notify(e.message)}},"game"));
  if(!v.approved)btns.append(opButton("Затвердити","text-btn",()=>versionAction("approve"),"check"));
  if(v.id!==asset().current)btns.append(opButton("Відновити","text-btn",()=>versionAction("restore"),"restore"));
  btns.querySelectorAll("button").forEach(b=>b.disabled=busy);info.append(btns);
}
function usable(key){
  const tool=actions[key][3];if(!tool)return true;
  if(tool==="game")return state.tools.game??true;
  return Boolean(state.tools[tool]);
}
function videoDraft(){return videoDrafts.get(assetId) || {preset:"standard",image:""}}
async function loadVideoImages(){
  if(videoLoading)return;
  videoLoading=true;videoLoadError=false;renderVideoOptions();
  try{
    const {assets}=await api("project-assets");
    videoImages=assets.filter(item=>item.mime==="image/png"&&item.size<=32*1024*1024);
  }catch{videoLoadError=true}
  finally{videoLoading=false;renderVideoOptions()}
}
function renderVideoOptions(){
  const visible=action==="video", t=videoLocale.text;
  $("video-options").hidden=!visible;
  if(!visible)return;
  const draft=videoDraft(), preset=$("video-preset"), frame=$("video-first-frame");
  for(const [id,key] of [["video-options-title","title"],["video-preset-label","preset"],
                       ["video-first-frame-label","firstFrame"],["video-import","media"],["video-reload","reload"]]){
    $(id).textContent=t("video."+key);
  }
  preset.replaceChildren(...["standard","cartoon"].map(key=>new Option(t("video."+key),key)));
  preset.value=draft.preset;preset.disabled=busy||!asset();
  const images=videoImages||[];
  const missing=draft.image&&!images.some(image=>image.id===draft.image);
  frame.replaceChildren(new Option(t("video.textOnly"),""),...images.map(image=>new Option(image.name,image.id)));
  if(missing)frame.add(new Option(t("video.missing"),draft.image));
  frame.value=draft.image;frame.disabled=busy||!asset()||videoLoading;
  $("video-reload").disabled=busy||videoLoading;
  $("video-options-hint").textContent=t(videoLoading?"video.loading":videoLoadError?"video.loadError":"video.hint");
  if(!videoImages&&!videoLoading&&!videoLoadError)void loadVideoImages();
}
$("video-preset").onchange=e=>videoDrafts.set(assetId,{...videoDraft(),preset:e.target.value});
$("video-first-frame").onchange=e=>videoDrafts.set(assetId,{...videoDraft(),image:e.target.value});
$("video-reload").onclick=loadVideoImages;
function renderActions(){
  const list=[...(stageActions[stageId-1]||[]),"chat","note"];
  if(list.includes("image")&&versions().some(v=>v.id===asset()?.current && v.kind==="image"))list.splice(1,0,"refine");
  if(!list.includes(action))action=list.find(usable)||"note";
  $("action").replaceChildren(...list.map(k=>{const opt=new Option(actions[k][0]+(usable(k)?"":" · недоступно"),k);return opt}));
  $("action").value=action;$("action").disabled=busy||!asset();
  const enabled=usable(action),text=$("prompt");text.placeholder=actions[action][2];text.disabled=!asset()||busy;
  $("submit-label").textContent=busy?"Виконується…":actions[action][1];$("submit").disabled=busy||!asset()||!enabled;
  const hints={image:"Для генерації потрібні ComfyUI та модель зображень.",video:"Для катсцен потрібні локальні ваги LTX 2.5 та відеопроцес.",chat:"Потрібні Ollama та локальна мовна модель.",game:"Для цієї дії потрібен Godot.",effect:"Потрібен Blender.",animation:"Потрібен Blender.",scene:"Потрібен Blender."};
  const hint=enabled?({scene:"Створює редаговану сцену містка за готовим шаблоном.",game:"Створює демопроєкт Godot за готовим шаблоном.",effect:"Створює анімацію світляків за готовим шаблоном.",animation:"Створює анімацію камери за готовим шаблоном."}[action]||""):hints[action];
  $("action-hint").hidden=!hint;$("action-hint").textContent=hint||"";
  renderVideoOptions();
}
function render(){
  renderNav();$("step-label").textContent="Етап "+String(stageId).padStart(2,"0")+" / "+String(state.stages.length).padStart(2,"0");
  $("stage-title").textContent=stage().title;document.title=stage().title+" · Студія";$("new-asset").disabled=busy;
  $("rig-stage-link").hidden=stageId!==2&&stageId!==5;
  $("animation-stage-link").hidden=stageId!==2&&stageId!==5;
  $("effects-stage-link").hidden=stageId!==4&&stageId!==8;
  const unrealLink=$("unreal-stage-link");
  if(unrealLink)unrealLink.hidden=stageId!==8;
  const select=$("assets");select.replaceChildren(...stage().assets.map(a=>new Option(a.name,a.id)));
  if(!asset())select.add(new Option("Поки що порожньо",""));select.value=String(assetId??"");select.disabled=busy||!asset();
  $("prompt").value=draftText.get(assetId)||"";renderPreview();renderActions();renderHistory();
}
function dialog(title,wide=false){
  const d=$("dialog");$("dialog-title").textContent=title;$("dialog-content").replaceChildren();d.classList.toggle("wide-dialog",wide);
  if(!d.open)d.showModal();return $("dialog-content");
}
$("close-dialog").onclick=()=>$("dialog").close();
$("dialog").addEventListener("click",e=>{if(e.target===$("dialog")){const r=$("dialog").getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)$("dialog").close()}});
$("dialog").addEventListener("close",()=>{$("dialog-content").replaceChildren()});
$("cloud-info").onclick=()=>{dialog("Хмарний помічник").append(el("p","","Адаптер Codex для хмарного режиму ще не підключено. Зараз запити виконує локальна студія."))};
$("tools-button").onclick=async()=>{
  const host=dialog("Локальні інструменти");host.append(el("p","","Перевіряємо доступність…"));
  try{const fresh=await api("state");if(!host.isConnected||!$("dialog").open||$("dialog-title").textContent!=="Локальні інструменти")return;
    state.tools=fresh.tools;host.replaceChildren();renderActions();
    for(const [label,value] of [["Генерація зображень",state.tools.image],["Blender",state.tools.blender],["Збирання демопроєкту Godot",usable("game")],["Локальний чат",state.tools.chat],["LTX 2.5",state.tools.video]]){
      const row=el("div","tools-row");row.append(el("span","",label),el("span",value?"yes":"",""+(value?"Доступно":"Недоступно")));host.append(row);
    }
  }catch(e){host.textContent=e.message}
};
$("assets").onchange=e=>{saveDraft();assetId=stage().assets.find(a=>String(a.id)===e.target.value)?.id??null;viewId=asset()?.current??null;modelShown=false;render();persist()};
$("action").onchange=e=>{action=e.target.value;renderActions()};
$("prompt").addEventListener("input",saveDraft);
$("new-asset").onclick=()=>{
  const host=dialog("Новий об’єкт"),f=el("form"),label=el("label","","Назва"),input=el("input");
  label.htmlFor="asset-name";input.id="asset-name";input.required=true;input.maxLength=100;input.autocomplete="off";input.placeholder="Введіть назву";
  const foot=el("div","dialog-actions"),submit=el("button","primary","Створити");submit.type="submit";foot.append(submit);
  f.append(label,input,foot);host.append(f);input.focus();
  f.onsubmit=async e=>{e.preventDefault();if(!input.value.trim())return;submit.disabled=true;
    const ids=new Set(stage().assets.map(a=>a.id));
    try{saveDraft();const r=await api("assets",{stage:stageId,name:input.value.trim()});await refresh();
      assetId=r.asset?.id??stage().assets.find(a=>!ids.has(a.id))?.id??assetId;viewId=asset()?.current??null;modelShown=false;
      $("dialog").close();render();persist();$("prompt").focus();
    }catch(err){notify(err.message);submit.disabled=false}
  };
};
async function versionAction(op){
  if(busy||!picked()||!asset())return;saveDraft();busy=true;render();
  try{await api(op,{asset:assetId,version:viewId,expected:asset().current??null});await refresh();if(op==="restore")viewId=asset()?.current??null;notify(op==="restore"?"Версію відновлено":"Версію затверджено")}
  catch(e){notify(e.message);await refresh().catch(()=>{})}
  finally{busy=false;render()}
}
$("command-form").onsubmit=async e=>{
  e.preventDefault();if(busy||!asset()||!usable(action))return;
  const prompt=$("prompt").value.trim();
  if(!prompt&&!["scene","game","effect","animation"].includes(action)){$("prompt").focus();notify("Введіть текст запиту.");return}
  const payload={asset:assetId,expected:asset().current??null,prompt,action};
  if(action==="video"){
    const {preset,image}=videoDraft(), frame=videoImages?.find(item=>item.id===image);
    if(image&&!frame){notify(videoLocale.text("video.missing"));return}
    payload.video={preset,firstFrame:frame?{asset:frame.id,revision:frame.revision}:null};
  }
  saveDraft();busy=true;render();
  try{await api("versions",payload);draftText.delete(assetId);await refresh();viewId=asset()?.current??null;modelShown=false;notify("Нову версію збережено")}
  catch(err){notify(err.message);await refresh().catch(()=>{})}
  finally{busy=false;render()}
};
$("prompt").addEventListener("keydown",e=>{if((e.ctrlKey||e.metaKey)&&e.key==="Enter"){$("command-form").requestSubmit();e.preventDefault()}});
$("expand").onclick=()=>{const v=picked();if(!v)return;const host=dialog(asset().name+" · Версія "+versionNo(v),true),wrap=el("div","dialog-media");wrap.append(media(v));host.append(wrap)};
$("compare").onclick=()=>{const current=versions().find(v=>v.id===asset().current);if(!current||!picked())return;const host=dialog("Порівняння версій",true),grid=el("div","comparison");
  for(const [v,label] of [[picked(),"Вибрана"],[current,"Поточна"]]){const col=el("div"),wrap=el("div","dialog-media");wrap.append(media(v));col.append(el("h3","",label+" · Версія "+versionNo(v)),wrap);grid.append(col)}host.append(grid);
};
async function boot(){try{await refresh()}catch(e){const target=$("boot");target.replaceChildren(el("p","","Не вдалося відкрити проєкт. "+e.message),opButton("Спробувати ще","secondary",boot,"restore"))}}
if(projectPrefix)api("project").then(({project,unrealGameExport})=>{
  if(!unrealGameExport||project.kind!=="game"||projectPrefix!=="/p/"+project.id)return;
  const link=el("a","secondary","Unreal Engine 5.9");
  link.id="unreal-stage-link";link.href="./animations.html?tool=unreal";link.hidden=stageId!==8;
  $("effects-stage-link").after(link);
}).catch(()=>{});
boot();

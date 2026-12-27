/* Character-scoped preparation and binding. Capture itself runs in the external tool. */
export function compatibleMotionClips(clips, motion) {
 return clips.filter(c=>c.rigId===motion.targetRig.asset&&c.trackCount>0);
}

export function hasPinnedMotionRig(rigs,motion) {
 return rigs.some(r=>r.asset===motion.targetRig.asset&&r.revision===motion.targetRig.revision);
}

export function officialMotionUrl(value) {
 try {
  const u=new URL(value);
  return ["https://dev.epicgames.com","https://www.fab.com"].includes(u.origin)&&!u.username&&!u.password?u.href:null;
 }catch{return null;}
}

export function createCharacterMotionState({api,character,onCharacter}) {
 let data=null, generation=0, busy=false;
 const matches=(id,token)=>character()?.id===id&&generation===token;
 const route=id=>"stages/characters/"+id+"/motion";
 function accept(value,media,id,token,revision) {
  if(!matches(id,token)||value.character?.id!==id)return false;
  if(character().revision!==revision){data=null;return false;}
  data={...value,videos:media.filter(a=>a.mime==="video/mp4"||a.mime==="video/webm")};
  onCharacter(value.character);return true;
 }
 return {
  get data(){return data;},get busy(){return busy;},
  reset(){generation++;data=null;busy=false;},
  async load(){
   if(!character())return false;
   const {id,revision}=character();
   const token=++generation;busy=true;
   try {
    const [value,media]=await Promise.all([api(route(id)),api("project-assets")]);
    return accept(value,media.assets||[],id,token,revision);
   } catch(error) {
    if(matches(id,token)&&character().revision===revision)throw error;
    return false;
   } finally {if(matches(id,token))busy=false;}
  },
  async mutate(action,payload){
   if(busy||!character())return false;
   const {id,revision}=character(),token=++generation,media=data?.videos||[];busy=true;
   try {
    const value=await api(route(id)+"/"+action,{...payload,revision});
    return accept(value,media,id,token,revision);
   } catch(error) {
    if(matches(id,token)&&character().revision===revision)throw error;
    return false;
   } finally {if(matches(id,token))busy=false;}
  }
 };
}

export function mountCharacterMotion({host,api,character,tr,report,onCharacter}) {
 const state=createCharacterMotionState({api,character,onCharacter});
 let selectedSource="",selectedRig="",drafts=new Map();
 const make=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;};
 const field=(text,node)=>{const n=make("label");node.setAttribute("aria-label",text);n.append(make("span",text),node);return n;};
 const paragraph=(en,uk)=>make("p",tr(en,uk),"cw-note");
 const refKey=a=>a.asset+"/"+a.revision;
 const clipKey=a=>a.asset+"/"+a.version;
 const splitRef=value=>{const [asset,revision]=value.split("/");return {asset,revision};};
 const select=(rows,value)=>{const n=make("select");n.append(new Option(tr("Choose…","Вибрати…"),""));for(const [id,title] of rows)n.append(new Option(title,id));n.value=rows.some(([id])=>id===value)?value:"";n.disabled=state.busy;return n;};
 const link=(text,href)=>{const a=make("a",text,"action action-secondary");a.href=href;a.target="_blank";a.rel="noopener";return a;};
 function officialLink(text,value){
  const url=officialMotionUrl(value);return url?link(text,url):null;
 }
 function mediaLink(value){
  try {const u=new URL(value,location.origin),prefix=location.pathname.match(/^\/p\/[a-f0-9]{32}(?=\/)/)?.[0]||"";
   return u.origin===location.origin&&u.pathname.startsWith(prefix+"/media/")?u.href:null;
  }catch{return null;}
 }
 async function act(fn){
  if(state.busy)return;
  try {const pending=fn();render();await pending;}catch(e){report(e.message,true);}finally{render();}
 }
 const button=(text,fn,primary=false)=>{const b=make("button",text,"action "+(primary?"action-primary":"action-secondary"));b.type="button";b.disabled=state.busy;b.onclick=()=>act(fn);return b;};
 const libraryLink=text=>link(text,"./animations.html");
 const clipLink=(text,clip)=>link(text,"./animations.html?asset="+encodeURIComponent(clip.asset)+"&version="+encodeURIComponent(clip.version));
 function integrationBlock(integration){
  const box=make("section",null,"cw-section"),heading=make("h3",tr("Capture in Unreal Engine","Захоплення руху в Unreal Engine"));
  const status=integration.installed?
   tr("Unreal detected; automatic capture is not verified in Studio.","Unreal знайдено; автоматичне захоплення в Studio ще не перевірено."):
   tr("Unreal Engine is required and was not detected.","Потрібен Unreal Engine. Встановлену програму не знайдено.");
  box.append(heading,make("strong",status),paragraph("This workspace prepares the recording and links an imported result. It does not run video capture automatically.","Тут можна підготувати запис і прив’язати імпортований результат. Автоматичне захоплення руху з відео ще не запускається."));
  if(integration.version)box.append(paragraph("Detected version: "+integration.version,"Знайдена версія: "+integration.version));
  box.append(paragraph("Use the supported Windows workflow with one performer and a static camera. Process the recording in Unreal, export skeletal animation, then import it below.","Використовуй підтримуваний процес у Windows: один виконавець і нерухома камера. Оброби запис в Unreal, експортуй скелетну анімацію та імпортуй її нижче."),
   paragraph("Facial morph curves are not supported by this import. A skeletal clip must contain usable bone tracks. Saving it here does not animate a Director shot.","Цей імпорт не підтримує морф-криві обличчя. Скелетний кліп має містити придатні доріжки кісток. Збереження тут не анімує кадр режисера."));
  const links=make("div",null,"cw-actions");
  for(const a of [officialLink(tr("Official setup guide ↗","Офіційне налаштування ↗"),integration.setupUrl),officialLink(tr("MetaHuman plugin ↗","Плагін MetaHuman ↗"),integration.pluginUrl)])if(a)links.append(a);
  box.append(links);return box;
 }
 function prepareBlock(data){
  const box=make("section",null,"cw-section");box.append(make("h3",tr("1. Prepare this character’s motion","1. Підготуй рух цього персонажа")));
  const source=select(data.videos.map(a=>[a.id+"/"+a.revision,a.name]),selectedSource);
  const rig=select(data.rigs.map(r=>[refKey(r),r.name+" · "+r.bones+tr(" bones"," кісток")]),selectedRig);
  selectedSource=source.value;selectedRig=rig.value;
  const fields=make("div",null,"cw-fields");fields.append(field(tr("Source recording","Вихідний запис"),source),field(tr("Character’s target skeleton","Цільовий скелет персонажа"),rig));
  const prepare=button(tr("Prepare motion request","Підготувати запит на рух"),async()=>{
   if(await state.mutate("prepare",{asset:splitRef(selectedSource),targetRig:splitRef(selectedRig)}))report(tr("Prepared. Capture and import the result before binding it.","Підготовлено. Спершу захопи рух та імпортуй результат, потім прив’яжи його."));
  },true);
  const sync=()=>{selectedSource=source.value;selectedRig=rig.value;prepare.disabled=state.busy||!selectedSource||!selectedRig;};source.onchange=sync;rig.onchange=sync;sync();
  const actions=make("div",null,"cw-actions");actions.append(prepare,link(tr("Import recording in Media ↗","Імпортувати запис у Медіа ↗"),"./assets.html"),libraryLink(tr("Import a skeleton ↗","Імпортувати скелет ↗")),button(tr("Refresh library","Оновити бібліотеку"),()=>state.load()));
  box.append(fields,paragraph("Preparation pins the recording and skeleton versions for the selected character. Original files and other characters stay unchanged.","Підготовка фіксує версії запису й скелета для вибраного персонажа. Оригінали та інші персонажі зберігаються."),actions);
  if(!data.videos.length)box.append(paragraph("Import an MP4 or WebM recording into this project’s Media first.","Спершу імпортуй запис MP4 або WebM у Медіа цього проєкту."));
  if(!data.rigs.length)box.append(paragraph("Import the character’s rigged model through the animation library first.","Спершу імпортуй модель персонажа зі скелетом через бібліотеку анімацій."));
  return box;
 }
 function motionCard(motion,data){
  const card=make("article",null,"cw-section cw-motion-record"),bound=motion.state==="bound",rigCurrent=hasPinnedMotionRig(data.rigs,motion);
  const title=make("div",null,"cw-title");title.append(make("h3",motion.source.name),make("strong",bound?tr("Result linked","Результат прив’язано"):tr("Prepared · awaiting result","Підготовлено · очікує результату")));
  card.append(title,make("p",tr("Target skeleton: ","Цільовий скелет: ")+motion.targetRig.name,"cw-note"));
  const sourceUrl=mediaLink(motion.source.url);
  if(sourceUrl){const original=link(tr("Open source recording ↗","Відкрити вихідний запис ↗"),sourceUrl);card.append(original);}
  card.append(make("small",tr("Pinned recording revision: ","Зафіксована версія запису: ")+motion.source.revision.slice(0,8)));
  if(bound&&motion.binding){
   if(rigCurrent)card.append(clipLink(tr("Review the linked version ↗","Переглянути прив’язану версію ↗"),motion.binding.clip));
   else card.append(paragraph("This saved binding is retained. Its skeleton is missing or has changed. Preview is unavailable because it would use the current skeleton instead of the saved version.","Збережена прив’язка лишається. Її скелет відсутній або змінився. Перегляд недоступний, оскільки він використав би поточний скелет замість зафіксованої версії."));
   card.append(paragraph("Tool version (entered by user): "+motion.binding.toolVersion,"Версія інструмента (вказана користувачем): "+motion.binding.toolVersion));
   if(motion.binding.note)card.append(make("p",motion.binding.note,"cw-note"));
   return card;
  }
  if(!rigCurrent){
   card.append(paragraph("This prepared request is retained, but its skeleton is missing or has changed. Prepare a new request with the current skeleton before linking a result.","Підготовлений запит лишається, але його скелет відсутній або змінився. Підготуй новий запит із поточним скелетом, перш ніж прив’язувати результат."));
   return card;
  }
  let draft=drafts.get(motion.id);if(!draft){draft={clip:"",toolVersion:"",note:""};drafts.set(motion.id,draft);}
  const clips=compatibleMotionClips(data.clips,motion);
  const chosen=select(clips.map(c=>[clipKey(c),c.name+" · "+c.version.slice(0,8)]),draft.clip);draft.clip=chosen.value;
  const version=make("input");version.type="text";version.maxLength=80;version.value=draft.toolVersion;version.disabled=state.busy;
  const note=make("textarea");note.rows=2;note.maxLength=500;note.value=draft.note;note.disabled=state.busy;
  const fields=make("div",null,"cw-fields");fields.append(field(tr("Imported skeletal clip · exact version","Імпортований скелетний кліп · точна версія"),chosen),field(tr("Unreal / capture tool version","Версія Unreal / інструмента захоплення"),version));
  const bind=button(tr("Link this version to the character","Прив’язати цю версію до персонажа"),async()=>{
   const [asset,version]=draft.clip.split("/");
   if(await state.mutate("bind",{motionId:motion.id,clip:{asset,version},toolVersion:draft.toolVersion.trim(),note:draft.note.trim()}))report(tr("Linked the imported clip version. Review its motion in the animation library.","Імпортовану версію кліпу прив’язано. Перевір рух у бібліотеці анімацій."));
  },true);
  const sync=()=>{draft.clip=chosen.value;draft.toolVersion=version.value;draft.note=note.value;bind.disabled=state.busy||!draft.clip||!draft.toolVersion.trim();};chosen.onchange=sync;version.oninput=sync;note.oninput=sync;sync();
  const actions=make("div",null,"cw-actions");actions.append(libraryLink(tr("Import / retarget result ↗","Імпортувати / перенести рух ↗")),button(tr("Refresh results","Оновити результати"),()=>state.load()),bind);
  card.append(paragraph("2. In the animation library, import the exported FBX, BVH or GLB/glTF. Retarget to the pinned skeleton if needed, save a new clip, then refresh here.","2. У бібліотеці анімацій імпортуй експортований FBX, BVH або GLB/glTF. За потреби перенеси рух на зафіксований скелет, збережи новий кліп і онови цей список."),fields,field(tr("Review / source note","Примітка про перевірку / джерело"),note),actions);
  if(!clips.length)card.append(paragraph("No compatible skeletal result yet. A video reference alone is not a captured animation.","Сумісного скелетного результату ще немає. Сам відеореференс не є захопленою анімацією."));
  return card;
 }
 function render(){
  host.replaceChildren();if(!character())return;
  const data=state.data;
  if(!data||data.character.id!==character().id){
   host.append(paragraph(state.busy?"Loading motion workspace…":"Refresh to load this character’s current motion requests.",state.busy?"Відкриваємо майстерню руху…":"Онови, щоб завантажити актуальні запити на рух цього персонажа."));
   if(!state.busy)host.append(button(tr("Refresh motion workspace","Оновити майстерню руху"),()=>state.load()));
   return;
  }
  host.append(integrationBlock(data.integration||{}),prepareBlock(data));
  const heading=make("h3",tr("Prepared recordings and linked results","Підготовлені записи й прив’язані результати"));host.append(heading);
  const motions=data.character.motions||[];
  if(!motions.length)host.append(paragraph("No motion requests for this character yet.","Для цього персонажа ще немає запитів на рух."));
  for(const motion of [...motions].reverse())host.append(motionCard(motion,data));
 }
 return {async load(){const pending=state.load();render();try{return await pending;}finally{render();}},render,
  reset(){state.reset();selectedSource="";selectedRig="";drafts.clear();}};
}

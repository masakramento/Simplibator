export function mountTraining({host,api,character,tr,report,onModels}){
 let data={models:[],adapters:[],jobs:[],packages:[]},busy=false,timer=null,chosen=null,lastId="",prepared=null;
 let historyRows=[],frozen=null,historyKey="";
 const make=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;};
 const b=(name,fn)=>{const n=make("button",name,"action action-secondary");n.type="button";n.disabled=busy;n.onclick=()=>act(fn);return n;};
 const field=(txt,input)=>{const lab=make("label");input.setAttribute("aria-label",txt);lab.append(make("span",txt),input);return lab;};
 const input=(value,min,max,step=1)=>{const n=make("input");n.type="number";n.value=value;n.min=min;n.max=max;n.step=step;return n;};
 async function act(fn){if(busy)return;busy=true;try{await fn()}catch(e){report(e.message,true)}finally{busy=false;if(!host.hidden)render();}}
 async function load(){
  const live=character();
  const [inventory,revs]=await Promise.all([api("stages/training"),live?api("stages/characters/"+live.id+"/history"):Promise.resolve({revisions:[]})]);
  data=inventory;historyRows=revs.revisions;
  if(historyKey!==live?.id){frozen=null;historyKey=live?.id;}
  onModels(data.adapters||[]);schedule();
 }
 function schedule(){
  clearTimeout(timer);if(!(data.jobs||[]).some(j=>["queued","running","cancelling","stopping"].includes(j.state)))return;
  timer=setTimeout(async()=>{try{await load();if(!host.hidden)render();}catch(e){report(e.message,true)}},1900);
 }
 const stateName=k=>({queued:tr("Queued","У черзі"),running:tr("Training","Навчання"),completed:tr("Completed","Готово"),cancelled:tr("Cancelled","Скасовано"),failed:tr("Failed","Помилка"),interrupted:tr("Interrupted","Перервано"),stopping:tr("Stopping","Зупинка")})[k]||k;
 function render(){
  const live=character(),c=frozen||live;host.replaceChildren();if(!c)return;
  if(lastId!==c.id){lastId=c.id;prepared=null;}
  const block=make("div",null,"cw-section"),title=make("h3",tr("Train a character adapter","Навчання адаптера персонажа"));
  const n=c.items.filter(i=>i.state==="accepted"),hold=c.items.filter(i=>i.state==="validation").length;
  const which=make("select");which.add(new Option(tr("Current sheet","Поточна версія"),""));
  for(const row of historyRows){which.add(new Option(row.created+" · "+row.id.slice(0,8),row.id));}
  which.value=frozen?.revision||"";which.onchange=()=>act(async()=>{frozen=which.value?(await api("stages/characters/"+live.id+"/"+which.value)).character:null;prepared=null;});
  block.append(title,field(tr("Dataset revision","Версія датасету"),which),
   make("p",c.revision.slice(0,8)+" · "+n.length+tr(" training samples · "," навчальних зразків · ")+hold+tr(" held out"," для перевірки"),"cw-note"));
  const models=Array.isArray(data.models)?data.models:Object.values(data.models||{});
  const selector=make("select");
  const key=m=>m.id||m.model;
  const modelNames={
   sd15:tr("SD 1.5 · character images","SD 1.5 · зображення персонажа"),
   "ltx25-distilled-nf4":tr("LTX 2.5 Distilled · local video, NF4 + RAM","LTX 2.5 Distilled · локальне відео, NF4 і RAM"),
   "ltx25-nf4":tr("LTX 2.5 Dev · alternative NF4 training weights","LTX 2.5 Dev · додаткові навчальні ваги NF4"),
   ltx25:tr("LTX 2.5 · official training package","LTX 2.5 · пакет для офіційного тренера")
  };
  for(const m of models)selector.add(new Option((modelNames[key(m)]||m.name||key(m))+(m.available===false?tr(" · unavailable"," · недоступно"):""),key(m)));
  if(chosen===null)chosen=models.find(m=>key(m)==="ltx25-distilled-nf4"&&m.trainable)?.id||"sd15";
  if(models.some(m=>key(m)===chosen))selector.value=chosen;chosen=selector.value;
  selector.onchange=()=>{chosen=selector.value;prepared=null;render();};
  block.append(field(tr("Base model and trainer","Базова модель та тренер"),selector));
  const m=models.find(x=>key(x)===chosen)||{}, isSD=chosen==="sd15";
  const describe=make("p",isSD?tr("Trains a local image LoRA. Apply it to character references, then use a reference as an LTX video guide.","Навчає локальну LoRA зображень. Застосуй її до референсів персонажа, а потім вибери референс для відео LTX."):
    tr("LTX trains an adapter for video motion and appearance. Local execution depends on the training checkpoint, compatible runtime and available memory.","LTX навчає адаптер рухів і зовнішності. Локальний запуск залежить від навчальних ваг, сумісного тренера й доступної пам’яті."),"cw-note");
  block.append(describe);
  if(m.device?.name&&m.trainable)block.append(make("p",m.device.name+" · "+(m.device.vramMiB/1024).toFixed(1)+" GiB VRAM","cw-note"));
  let why=m.reason||m.message||m.requirement;
  if(chosen==="ltx25"&&m.prepare)why=tr("The official INT8 recipe targets Linux/CUDA with about 32 GB of VRAM. Download the package to train with the official tools.","Офіційний варіант INT8 розраховано на Linux/CUDA і близько 32 ГБ відеопам’яті. Пакет містить дані й налаштування для цього тренера.");
  if(!m.available&&chosen==="ltx25-nf4")why=tr("Optional Dev weights require a separate 26.34 GB download and a BF16-capable CUDA GPU.","Додаткові ваги Dev потребують окремого завантаження 26,34 ГБ та відеокарти CUDA з підтримкою BF16.");
  if(!m.available&&chosen==="ltx25-distilled-nf4")why=tr("Prepare the installed video model for NF4 training. A BF16-capable CUDA GPU is required.","Підготуй встановлену відеомодель до навчання в NF4. Потрібна відеокарта CUDA з підтримкою BF16.");
  if(typeof why==="string")block.append(make("p",why,"cw-note"));
  if(!m.available&&m.setupCommand)block.append(make("code",m.setupCommand));
  if(m.baseSha256)block.append(make("small",tr("Base SHA-256 · ","База SHA-256 · ")+m.baseSha256.slice(0,16)));
  const defaults=m.defaults||(chosen==="sd15"?data.defaults:{})||{};
  const controls=make("div",null,"cw-fields cw-extra"),steps=input(defaults.steps??80,1,1200),rank=make("select"),res=make("select"),lr=input(defaults.learningRate??.0001,.00001,.002,.00001),seed=input(defaults.seed??42,0,2147483647);
  [2,4,8,16].forEach(v=>rank.add(new Option(v,v)));rank.value=String(defaults.rank??8);
  [256,384,512].forEach(v=>res.add(new Option(v+" px",v)));res.value=String(defaults.resolution??384);
  controls.append(field(tr("Steps","Кроки"),steps),field(tr("LoRA rank","Ранг LoRA"),rank),field(tr("Resolution","Роздільність"),res),field(tr("Learning rate","Швидкість навчання"),lr),field(tr("Seed","Сід"),seed));
  if(isSD||m.trainable===true)block.append(controls);
  const actions=make("div",null,"cw-actions");
  const start=b(tr("Start local training","Почати локальне навчання"),async()=>{
   await api("stages/training/start",{characterId:c.id,revision:c.revision,model:chosen,steps:Number(steps.value),rank:Number(rank.value),resolution:Number(res.value),learningRate:Number(lr.value),seed:Number(seed.value)});await load();});
  start.className="action action-primary";
  const eligible=isSD||m.trainable===true||m.canTrain===true;
  if(eligible){start.disabled=busy||!n.length||m.ready===false||m.available===false||(data.jobs||[]).some(j=>["queued","running"].includes(j.state));actions.append(start);}
  if(m.prepare===true){const pack=b(tr("Prepare training package","Підготувати пакет навчання"),async()=>{
   const result=await api("stages/training/prepare",{characterId:c.id,revision:c.revision,model:chosen});prepared=result.package;await load();});pack.disabled=busy||!n.length;actions.append(pack);}
  block.append(actions);
  const kits=(data.packages||[]).filter(k=>k.characterId===c.id&&k.revision===c.revision);
  if(prepared?.url && !kits.some(k=>k.id===prepared.id))kits.unshift(prepared);
  for(const k of kits){const row=make("p"),a=make("a",tr("Download training package","Завантажити пакет навчання")+" · "+k.sha256.slice(0,8));a.href=k.url;a.download="";row.append(a);block.append(row);}
  host.append(block);
  const list=make("div",null,"cw-section");list.append(make("h3",tr("Training history","Історія навчання")));
  const jobs=(data.jobs||[]).filter(j=>j.characterId===c.id);
  if(!jobs.length)list.append(make("p",tr("Training runs for this character will appear here.","Тут з’являться запуски навчання цього персонажа."),"cw-note"));
  for(const j of jobs){
   const line=make("div",null,"cw-job");line.append(make("strong",stateName(j.state)+" · "+j.model+" · "+(j.step||0)+"/"+j.steps));
   if(["queued","running","stopping"].includes(j.state)){const p=make("progress");p.max=j.steps;p.value=j.step||0;line.append(p,b(tr("Cancel this job","Скасувати це завдання"),async()=>{await api("stages/training/cancel",{jobId:j.id});await load();}));}
   if(j.phase||j.error)line.append(make("p",[j.phase,j.error].filter(Boolean).join(" · ")));
   if(typeof j.loss==="number")line.append(make("small","Loss "+j.loss.toPrecision(4)));
   list.append(line);
  }
  host.append(list);
  const results=(data.adapters||[]).filter(a=>a.characterId===c.id);
  if(results.length){
   const box=make("div",null,"cw-section");box.append(make("h3",tr("Trained adapters","Навчені адаптери")));
   for(const row of results){const line=make("div",null,"cw-job");line.append(make("strong",row.name),make("p",row.trigger+" · "+(row.bytes/1048576).toFixed(1)+" MiB · SHA-256 "+row.sha256.slice(0,16)));
    if(row.url){const a=make("a",tr("Download adapter","Завантажити адаптер"));a.href=row.url;a.download="";line.append(a);}
    if(row.receiptUrl){const a=make("a",tr("Training receipt","Звіт навчання"));a.href=row.receiptUrl;a.download="";line.append(a);}
    if(row.model==="ltx25"){const a=make("a",tr("Choose a Film shot","Обрати фрагмент фільму"));a.href="./director.html#video-templates";line.append(a);}
    box.append(line);}host.append(box);
  }
 }
 return {load,render};
}

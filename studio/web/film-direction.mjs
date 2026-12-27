import { mountClipAudio } from "./film-clip-audio.mjs";

const $=id=>document.getElementById(id);
export function element(tag, value, cls) {
  const item=document.createElement(tag);
  if(value!=null)item.textContent=value;
  if(cls)item.className=cls;
  return item;
}
export function button(label, fn, id) {
  const node=element("button",label,"action action-secondary");
  node.type="button";node.onclick=fn;if(id)node.id=id;
  return node;
}
export function field(label, input) {
  const node=element("label");node.append(element("span",label),input);return node;
}
export function options(items, value, id) {
  const node=element("select");node.id=id;
  node.replaceChildren(...items.map(([key,label])=>new Option(label,key)));
  node.value=value;return node;
}
export function mountDirection({api,locale,notice,shot,plan,updateShot,stageDraft,refresh,mediaUrl,refreshMedia,locked,applyLyrics}) {
  const tr=(en,uk)=>locale()==="uk"?uk:en;
  const names=()=>({cartoon:tr("Cartoon","Мультфільм"),film:tr("Film","Фільм"),clip:tr("Music video","Кліп"),shorts:"Shorts"});
  const descriptions=()=>({
    cartoon:tr("Direct the anticipation, the burst of speed and the landing. Give hands and props precise contact frames.",
               "Постав замах, ривок і приземлення. Для рук та реквізиту можна задати точні кадри дотику."),
    film:tr("Direct the actors, camera and continuity. Motion uses natural weight and timing.",
            "Постав гру акторів, рух камери й монтажні стики. Рухи враховують вагу предметів і природний темп."),
    clip:tr("Use a recording to drive LTX 2.5. Review lyrics and match each shot to the same master audio.",
            "Додай запис для LTX 2.5. Перевір слова й синхронізуй кожен план з тією самою звуковою доріжкою."),
    shorts:tr("Open on the action in a vertical 9:16 frame. Try 30 seconds with 3-second shots. LTX renders 576 × 1024. Export up to three minutes at 720 × 1280 or 1080 × 1920.",
              "Почни з дії у вертикальному кадрі 9:16. Спробуй 30 секунд із планами по 3 секунди. LTX генерує 576 × 1024. Експорт — 720 × 1280 або 1080 × 1920. Максимум — 3 хвилини.")});
  let settings=null, pending=false, shown="", editKey="", approval=null, refreshPreview=()=>{};
  let timingMode=null;
  const lengths=new Map();
  const cfg=()=>settings?.profiles[settings.selected];
  const clip=mountClipAudio({api,tr,mediaUrl,notice,refreshMedia,locked,updated:refresh});
  const run=async fn=>{if(pending||locked())return;pending=true;try{await fn();}catch(e){notice(e.message,true);}
    finally{pending=false;shown="";refresh();}};
  function change(mode, profile={}) {
    return run(async()=>{
      settings=await api("stages/direction/settings",{expectedRevision:settings.revision,selected:mode,profile});
      if(mode==="clip")await clip.load();
    });
  }
  function render() {
    if(!settings)return;
    const mode=settings.selected, conf=cfg(), labels=names(), isClip=mode==="clip";
    if(timingMode!==mode){
      if(timingMode)lengths.set(timingMode,[$("duration").value,$("shot-seconds").value]);
      const values=lengths.get(mode)||(mode==="shorts"?[conf.seconds??30,conf.shotSeconds??3]:[60,5]);
      [$("duration").value,$("shot-seconds").value]=values;
      $("duration").max=mode==="shorts"?"180":"600";
      timingMode=mode;
    }
    const key=JSON.stringify([settings.revision,locale(),pending,locked()]);
    if(key!==shown){
      shown=key;
      $("direction-heading").textContent=tr("Production mode","Режим постановки");
      $("direction-modes").replaceChildren(...Object.entries(labels).map(([value,label])=>{
        const b=button(label,()=>change(value),"direction-"+value);b.disabled=pending||locked();
        b.setAttribute("aria-pressed",String(mode===value));return b;
      }));
      $("direction-description").textContent=descriptions()[mode];
      const providers=[["builtin",tr("Local directing presets","Локальні правила постановки")],
                       ["ollama",tr("Local language model · Ollama","Локальна мовна модель · Ollama")],
                       ["codex",tr("Codex · cloud","Codex · хмара")]];
      if(!isClip && mode!=="shorts")providers.push(["stage",tr("Selected script-stage template","Обраний шаблон етапу сценарію")]);
      const select=options(providers,conf.provider,"direction-provider");
      select.querySelector('[value="codex"]').disabled=!settings.codex;
      select.onchange=()=>change(mode,{provider:select.value});
      const nodes=[field(tr("Shot writer","Постановник планів"),select)];
      if(conf.provider==="ollama")nodes.push(button(tr("Choose local model","Вибрати локальну модель"),async e=>{
        const trigger=e.currentTarget;trigger.disabled=true;
        try{
          const models=await api("stages/story-models");
          const list=options(models.local.map(m=>[m.digest+" "+m.name,m.name+" · "+m.quantization]),
            "","direction-local-model");
          const saved=models.local.find(m=>models.selected?m.name===models.selected.name&&m.digest===models.selected.digest:m.name===models.default);
          if(saved)list.value=saved.digest+" "+saved.name;
          const choose=button(tr("Apply model","Застосувати модель"),async()=>{
            const selected=models.local.find(m=>m.digest+" "+m.name===list.value);if(!selected)return;
            try{await api("stages/story-models/select",{expectedRevision:models.revision,name:selected.name,digest:selected.digest});
              notice(tr("Selected local model: ","Обрана локальна модель: ")+selected.name);shown="";refresh();
            }catch(err){notice(err.message,true);}
          },"direction-use-model");
          choose.disabled=!models.local.length;
          trigger.replaceWith(field(tr("Installed local model","Встановлена локальна модель"),list),choose);list.focus();
        }catch(err){trigger.disabled=false;notice(err.message,true);}
      },"direction-model"));
      nodes.push(button(tr("Use example story","Вставити приклад сценарію"),async()=>{
        if($("script").value.trim() && !confirm(tr("Replace the screenplay input?","Замінити текст у полі сценарію?")))return;
        try {
          const data=await api("stages/direction/examples");
          $("script").value=data.examples[mode][locale()]||data.examples[mode].en;
          $("mode").value="story";$("duration").value=mode==="shorts"||mode==="cartoon"?4:3;
          $("shot-seconds").value=mode==="shorts"?2:mode==="cartoon"?4:3;
          $("script-panel").open=true;refresh();$("script").focus();
        } catch(e){notice(e.message,true);}
      },"direction-example"));
      if(mode==="cartoon"){
        const range=element("input");range.type="range";range.id="cartoon-intensity";range.min="0";range.max="100";range.step="1";
        range.value=conf.intensity;
        const level=element("output",String(conf.intensity));level.htmlFor=range.id;
        range.oninput=()=>{level.value=range.value;};range.onchange=()=>change(mode,{intensity:Number(range.value)});
        const wrap=field(tr("Physical comedy","Ексцентрика рухів"),range);wrap.append(level);nodes.push(wrap);
      }
      if(isClip){
        const preset=options([["performance",tr("Vocal performance · visible lips","Вокал · артикуляція в кадрі")],
                              ["instrumental",tr("Instrumental · movement to the recording","Інструментал · рух під запис")]],conf.clipPreset,"clip-preset");
        preset.onchange=()=>change(mode,{clipPreset:preset.value});nodes.push(field(tr("Performance","Постановка кліпу"),preset));
      }
      $("direction-options").replaceChildren(...nodes);
      $("direction-options").querySelectorAll("input,select").forEach(i=>i.disabled=pending||locked());
      $("clip-audio-panel").hidden=!isClip;
      if(isClip)clip.render();
    }
    const existing=plan();
    $("direction-current").hidden=!existing || existing.treatment===mode;
    $("direction-current").textContent=existing ? tr("Current shot list: ","Поточний список планів: ")+(labels[existing.treatment]||tr("previous Director version","попередня версія редактора"))+
      tr(". Build a new shot list to apply the selected mode.",". Щоб застосувати обраний режим, створи новий список планів.") : "";
    if(isClip && existing?.treatment==="clip" && clip.revision()!==existing.audioRevision){
      const master=clip.selected(), first=existing.shots[0].clipAudio, last=existing.shots.at(-1).clipAudio;
      const same=master?.sha256===first.sha256 && master.asset.asset===first.asset.asset &&
        master.asset.revision===first.asset.revision && master.startMs===first.startMs && master.endMs===last.endMs;
      const el=$("direction-current");el.hidden=false;
      el.textContent=same?tr("The selected recording has a new text edition. ","Для цього запису збережено нову версію тексту. "):
        tr("This plan uses its saved recording. Build a new shot list for the newly selected range.","У плані збережено попередній запис. Для нового запису чи діапазону створи новий список планів.");
      if(same){const b=button(tr("Apply lyrics to this cut","Застосувати текст до монтажу"),()=>run(()=>applyLyrics(clip.revision())),"clip-apply-edition"); b.disabled=locked()||pending;el.append(b);}
    }
    $("duration").disabled=isClip||locked();
    $("soundtrack-fields").hidden=isClip || existing?.treatment==="clip";
    if(isClip && clip.duration())$("duration").value=Math.ceil(clip.duration()/1000);
    drawShot();
  }
  function drawShot(force=false) {
    const s=shot(), key=JSON.stringify([s?.id,locale(),locked()]);
    $("shot-direction-panel").hidden=!s?.treatment;
    $("shot-direction-label").textContent=tr("Camera, movement and contact frames","Камера, рух і кадри дотику");
    if(!s?.treatment || (!force && editKey===key))return;
    editKey=key;
    const notes=structuredClone(s.direction||{camera:"",performance:"",contact:"",beats:[],continuity:""});
    const fields={camera:tr("Camera and framing","Камера і композиція"),performance:tr("Acting and motion","Гра та рух"),
      contact:tr("Hands, fingers and contact","Руки, пальці й контакт"),continuity:tr("Pose at the cut","Поза на стику")};
    const preview=element("pre");preview.id="shot-direction-preview";
    const show=()=>{preview.textContent=[s.prompt,...Object.values(notes).filter(x=>typeof x==="string"&&x),
      ...notes.beats.map(b=>(b.frame/24).toFixed(2)+" s · "+b.action)].join("\n");};
    const changeNote=()=>{updateShot({direction:structuredClone(notes)});show();};
    const limits={camera:400,performance:720,contact:520,continuity:520};
    const items=Object.entries(fields).map(([name,label])=>{const input=element("textarea");input.rows=2;input.maxLength=limits[name];
      input.disabled=locked();input.id="note-"+name;input.value=notes[name]||"";input.oninput=()=>{notes[name]=input.value;changeNote();};return field(label,input);});
    const beats=element("div");
    const list=()=>{
      const max=(s.clipAudio?Math.ceil((s.clipAudio.endMs-s.clipAudio.startMs)*24/1000):s.seconds*24)-1;
      const add=button(tr("Add action beat","Додати момент руху"),()=>{
        const frame=notes.beats.length?Math.min(max,notes.beats.at(-1).frame+1):0;
        notes.beats.push({frame,action:""});changeNote();list();},"add-direction-beat");
      add.disabled=locked()||notes.beats.length>=12||notes.beats.at(-1)?.frame>=max;
      beats.replaceChildren(...notes.beats.map((b,i)=>{
        const row=element("div",null,"beat-row"), n=element("input");n.type="number";n.min="0";n.max=max;n.value=b.frame;n.disabled=locked();
        const a=element("textarea");a.rows=2;a.maxLength=320;a.value=b.action;a.disabled=locked();
        n.oninput=()=>{b.frame=n.valueAsNumber;changeNote();};a.oninput=()=>{b.action=a.value;changeNote();};
        const remove=button(tr("Remove","Прибрати"),()=>{notes.beats.splice(i,1);changeNote();list();});remove.disabled=locked();
        row.append(field(tr("Frame at 24 fps","Кадр · 24 кадр/с"),n),field(tr("Action","Дія"),a),remove);return row;}),add);
    };
    list();show();refreshPreview=show;
    const details=element("details");details.append(element("summary",tr("Read shot instructions","Прочитати постановку плану")),preview);
    const source=s.directionProvenance;
    const info=source?element("small",
      ({builtin:tr("Authored local preset","Авторський локальний шаблон"),ollama:"Ollama",codex:"Codex"}[source.provider])+
      (source.timing.startsWith("distributed")?tr(" · frames distributed from the model’s directions"," · кадри розставлено за діями, написаними моделлю"):"")+
      (source.edited?tr(" · edited"," · відредаговано"):""),"field-help"):null;
    $("shot-direction-fields").replaceChildren(...(info?[info]:[]),...items,beats,details);
  }
  function approve(preview) {
    const d=$("direction-consent");$("direction-consent-title").textContent=tr("Review the Codex request","Перевір запит до Codex");
    const box=$("direction-consent-body");box.replaceChildren(element("p",tr("OpenAI receives the text shown below. Your account terms and usage limits apply.",
        "OpenAI отримає наведений нижче текст. Діють умови й ліміти твого облікового запису.")));
    for(const part of preview.parts){const details=element("details");details.open=preview.parts.length===1;
      details.append(element("summary",tr("Shots ","Плани ")+part.firstShot+"–"+part.lastShot),element("pre",
        [part.system,typeof part.input==="string"?part.input:JSON.stringify(part.input,null,2)].join("\n\n")));box.append(details);}
    return new Promise(resolve=>{
      approval=resolve;
      const actions=element("div",null,"direction-approval");
      actions.append(button(tr("Cancel","Скасувати"),()=>d.close()),button(tr("Allow this transfer and account usage","Дозволити цю передачу й витрати за моїм тарифом"),()=>{
        approval=null;d.close();resolve({token:preview.token,transfer:true,costs:true});},"direction-approve"));box.append(actions);d.showModal();});
  }
  $("direction-consent").addEventListener("close",()=>{if(approval){approval(null);approval=null;}});
  async function draft(body) {
    const mode=settings.selected;
    if(mode==="shorts" && body.mode==="story" && (body.seconds!==cfg().seconds || body.shotSeconds!==cfg().shotSeconds)){
      settings=await api("stages/direction/settings",{expectedRevision:settings.revision,selected:mode,
        profile:{seconds:body.seconds,shotSeconds:body.shotSeconds}});
    }
    if(cfg().provider==="stage"){
      const result=await stageDraft(body);
      return {...result,treatment:mode,shots:result.shots.map(s=>({...s,treatment:mode}))};
    }
    const request={...body,expectedRevision:settings.revision};
    if(mode==="clip"){if(!clip.revision())throw Error(tr("Select a recording first.","Спершу обери запис."));request.audioRevision=clip.revision();}
    if(cfg().provider==="codex"){
      const review=await api("stages/direction/preview",request);
      request.consent=await approve(review);if(!request.consent)throw Error(tr("Request canceled.","Запит скасовано."));
    }
    return api("stages/direction/draft",request);
  }
  async function load(){settings=await api("stages/direction");if(settings.selected==="clip")await clip.load();}
  return {load,render,draft,select:change,mode:()=>settings?.selected,provider:()=>cfg()?.provider,
    shotChanged:()=>{editKey="";},promptChanged:()=>refreshPreview(),audio:clip};
}

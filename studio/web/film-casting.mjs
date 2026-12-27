const make = (tag, content, className) => {
  const node = document.createElement(tag);
  if (content !== undefined) node.textContent = content;
  if (className) node.className = className;
  return node;
};
const option = (value, label) => new Option(label, value);
const samples = {
  uk:"Дивись, наша зірка сяє!", en:"Look, our little star is shining!", de:"Schau, unser kleiner Stern leuchtet!",
  fr:"Regarde, notre petite étoile brille !", pl:"Patrz, nasza mała gwiazda świeci!",
  bg:"Виж, звездата свети!", hr:"Gledaj, zvijezda sjaji!", cs:"Podívej, hvězda září!", da:"Se, stjernen skinner!",
  nl:"Kijk, onze ster schijnt!", et:"Vaata, täht särab!", fi:"Katso, tähti loistaa!", el:"Κοίτα, το αστέρι λάμπει!",
  hu:"Nézd, csillog a csillag!", ga:"Féach, tá an réalta ag lonrú!", it:"Guarda, la stella brilla!",
  lv:"Skaties, zvaigzne spīd!", lt:"Žiūrėk, žvaigždė šviečia!", mt:"Ara, l-istilla tiddi!",
  pt:"Olha, a estrela brilha!", ro:"Uite, steaua strălucește!", sk:"Pozri, hviezda svieti!",
  sl:"Poglej, zvezda sije!", es:"¡Mira, la estrella brilla!", sv:"Titta, stjärnan lyser!"
};

export function mountCasting({host, api, locale, status, onSaved}) {
  if (!host) return {load:async()=>{},refresh:()=>{}};
  if (!document.querySelector('link[rel="stylesheet"][href$="film-casting.css"]')) {
    const link=make("link"); link.id="film-casting-styles"; link.rel="stylesheet";
    link.href=new URL("./film-casting.css",import.meta.url).href; document.head.append(link);
  }
  let data, actor="", shot="", edition="", choice="", pace=100, expression="natural", providerVoice="", request=0, message="", bad=false;
  let currentLocale="", lastPlan, open=true, sound=null, audition="", history=[], busy=false, reading=null;
  const lang=()=>(typeof locale==="function"?locale():locale)==="uk"?"uk":"en";
  const t=(en,uk)=>lang()==="uk"?uk:en;
  const button=(en,uk,click)=>{const b=make("button",t(en,uk),"action action-compact action-secondary");b.type="button";b.addEventListener("click",click);return b;};
  const field=(en,uk,control)=>{const l=make("label",undefined,"cast-field");const label=t(en,uk);
    control.setAttribute("aria-label",label);l.append(make("span",label),control);return l;};
  const select=()=>make("select");
  const revisions=()=>({expectedRevision:data.revision,stageRevision:data.stageRevision,planRevision:data.planRevision,language:data.language});
  const actorOptions=(node,blank,all=true)=>{node.add(option("",blank));if(all)for(const c of data.characters)node.add(option(c.id,c.name));};
  function clearAudio() {
    const player=host.querySelector("audio");
    if(player){player.pause();player.removeAttribute("src");player.load();player.remove();}
    if(sound){URL.revokeObjectURL(sound);sound=null;}
  }
  const resetProfile=()=>{const p=data?.profiles[actor];choice=p?.voice||"stage";pace=p?.pace||100;expression=p?.expression||"natural";providerVoice=p?.providerVoice||"";};
  const announce=(value,error=false)=>{message=value;bad=error;const n=host.querySelector(".cast-notice");if(n){n.textContent=value;n.classList.toggle("is-error",error);}};
  const guard=async fn=>{if(busy)return;busy=true;host.inert=true;host.setAttribute("aria-busy","true");
    try{await fn();}catch(e){announce(e.message,true);}finally{busy=false;host.inert=false;host.removeAttribute("aria-busy");}};
  async function save(action,extra) {
    const prevChoice=actor;
    await api("stages/casting/"+action,{...revisions(),...extra});await load();
    if(prevChoice===actor)resetProfile();await onSaved?.();announce(t("Casting saved.","Кастинг збережено."));paint();
  }
  const draftProfile=()=>({voice:choice,pace,expression,...(choice==="stage"&&["azure-api","eleven-voice-api"].includes(data.stage.template)&&providerVoice?{providerVoice,providerTemplate:data.stage.template}:{})});
  const section=(heading)=>{const part=make("section");part.append(make("h4",heading));return part;};
  function paint(){
    if(!data)return;
    currentLocale=lang();
    const embedded=Boolean(host.closest("#cast-panel"));
    const outer=make(embedded?"div":"details",undefined,embedded?"film-cast-panel is-embedded":"film-cast-panel");
    if(!embedded){outer.open=open;outer.ontoggle=()=>{open=outer.open;};
      outer.append(make("summary",t("Character voices","Голоси персонажів")));}
    const body=make("div",undefined,"film-cast-body");
    const controls=make("div",undefined,"cast-top");
    const enable=make("input");enable.type="checkbox";enable.checked=data.enabled;
    const label=make("label",undefined,"cast-toggle");label.append(enable,document.createTextNode(t("Use character casting","Озвучувати за персонажами")));
    enable.onchange=()=>guard(()=>save("enable",{enabled:enable.checked})).then(()=>{enable.checked=data.enabled;});
    controls.append(label,make("span",(data.automatic?t("Auto · ","Авто · "):"")+data.languageName[currentLocale]),button("Reload","Оновити",()=>guard(load)));body.append(controls);
    const notice=make("p",message,"cast-notice");notice.setAttribute("role","status");notice.classList.toggle("is-error",bad);body.append(notice);
    if(!data.characters.length){
      body.append(make("p",t("Create a character to choose their voice.","Створіть персонажа, щоб вибрати йому голос.")));
    }
    const roles=section(t("Cast and voices","Склад і голоси"));
    const actorChoice=select();actorOptions(actorChoice,t("Select a character","Оберіть персонажа"));actorChoice.value=actor;
    actorChoice.onchange=()=>{clearAudio();actor=actorChoice.value;resetProfile();paint();};
    const creator=make("details");creator.append(make("summary",t("New character","Новий персонаж")));
    const name=make("input");name.type="text";name.maxLength=80;
    const add=button("Create","Створити",()=>guard(async()=>{if(!name.value.trim())throw Error(t("Enter a character name.","Введіть ім’я персонажа."));
      const result=await api("stages/characters/create",{name:name.value.trim()});actor=result.id||result.character?.id||"";
      await load();await onSaved?.();announce(t("Character created.","Персонажа створено."));}));
    creator.append(field("Name","Ім’я",name),add);roles.append(field("Character","Персонаж",actorChoice),creator);
    if(actor) {
      const voices=select(),groups=[["child",t("Fictional child voices","Вигадані дитячі голоси")],["cloud-child",t("Child voices · Azure Speech API","Дитячі голоси · Azure Speech API")],["youth",t("Published teen voices","Підліткові голоси з каталогу")],
        ["standard",t("Other local voices","Інші локальні голоси")],["stage",t("Voice stage","Голос етапу")]];
      for(const [family,title] of groups){const g=make("optgroup");g.label=title;
        for(const row of data.choices.filter(v=>v.group===family)){
          const ready=row.mode==="api"?row.provider===data.stage.template:row.installed;
          const item=option(row.id,row.name[currentLocale]+(ready?"":row.mode==="api"?t(" · select Azure in Voice"," · оберіть Azure на етапі озвучення"):t(" · install required"," · потрібне встановлення")));
          item.disabled=row.mode==="api"&&!ready;g.append(item);}
        if(g.children.length)voices.append(g);}
      voices.value=choice;const picked=data.choices.find(v=>v.id===choice)||data.choices.find(v=>v.id==="stage");
      voices.onchange=()=>{clearAudio();choice=voices.value;if(data.choices.find(v=>v.id===choice)?.engine==="stage")pace=100;
        if(data.choices.find(v=>v.id===choice)?.engine!=="supertonic")expression="natural";paint();};
      roles.append(field("Voice preset","Голос",voices));
      if(picked.group==="stage"&&["azure-api","eleven-voice-api"].includes(data.stage.template)){
        const azure=data.stage.template==="azure-api";const provider=azure?select():make("input");
        if(azure){provider.add(option("",t("Use stage voice","Як у налаштуваннях етапу")));for(const v of data.stage.azureVoices)provider.add(option(v,v));}
        else{provider.maxLength=32;provider.placeholder=t("Optional ElevenLabs voice ID","Необов’язковий ідентифікатор голосу ElevenLabs");}
        provider.value=providerVoice;provider.oninput=()=>{providerVoice=provider.value.trim();};
        roles.append(field("Provider voice for this character","Голос цього персонажа в API",provider));
      }
      if(picked.group==="child")roles.append(make("p",t("Studio shapes a licensed preset locally into a fictional child’s voice.","Студія локально змінює тембр ліцензованого голосу для вигаданого дитячого персонажа.")));
      if(picked.sourceName)roles.append(make("small",t("Source preset · ","Базовий голос · ")+picked.sourceName[currentLocale]));
      if(picked.group==="youth")roles.append(make("p",t("The voice pack identifies this performer as a teenager.","В описі набору цей голос визначено як підлітковий.")));
      if(picked.mode==="api")roles.append(make("p",t("Microsoft lists this regional voice as Child. Generation requires the selected Azure connection and approval of transfer and charges.","Microsoft позначає цей регіональний голос як дитячий. Для синтезу потрібне обране підключення Azure та згода на передачу й витрати.")));
      if(picked.group==="stage")roles.append(make("p",t("This character uses the selected Voice stage. API dialogue appears in the transfer review.","Цей персонаж використовує обраний етап озвучення. Репліки для API потрапляють у перегляд перед передачею.")));
      if(picked.notice){const link=make("a",picked.rights);link.href=picked.notice;link.target="_blank";link.rel="noreferrer";roles.append(link);}
      const row=make("div",undefined,"cast-row");
      if(picked.engine!=="stage"){const rate=make("input");rate.type="number";rate.min=80;rate.max=130;rate.value=pace;rate.oninput=()=>{clearAudio();pace=Number(rate.value);};row.append(field("Pace (%)","Темп (%)",rate));}
      if(picked.engine==="supertonic"){const expr=select();for(const [v,en,uk] of [["natural","Natural","Природно"],["laugh","Laugh","Сміх"],["breath","Breath","Вдих"],["sigh","Sigh","Зітхання"]])expr.add(option(v,t(en,uk)));
        expr.value=expression;expr.onchange=()=>{clearAudio();expression=expr.value;};row.append(field("Delivery","Подача",expr));}
      row.append(button("Save voice","Зберегти голос",()=>guard(()=>save("profile",{actor,profile:draftProfile()}))));roles.append(row);
      const example=make("input");example.type="text";example.maxLength=160;example.value=audition||samples[data.language]||"";example.oninput=()=>{clearAudio();audition=example.value;};
      const listen=button("Audition locally","Прослухати локально",()=>guard(async()=>{
        const result=await api("stages/casting/preview",{stageRevision:data.stageRevision,language:data.language,profile:draftProfile(),text:example.value});
        if(result.mime!=="audio/wav"||typeof result.audio!=="string"||result.audio.length>1500000)throw Error(t("Invalid audition.","Некоректна проба голосу."));
        const raw=Uint8Array.from(atob(result.audio),c=>c.charCodeAt(0));clearAudio();
        sound=URL.createObjectURL(new Blob([raw],{type:result.mime}));paint();const player=host.querySelector("audio");if(player)player.play().catch(()=>{});}));
      const localAudition=picked.mode!=="api" && !(picked.group==="stage"&&(data.stage.mode!=="local"||data.stage.template==="import-voice"));
      if(localAudition)roles.append(field("Audition line","Пробна репліка",example),listen);
      if(sound){const player=make("audio");player.src=sound;player.controls=true;roles.append(player);}
    }
    body.append(roles);
    const dialogue=section(t("Who speaks each line","Хто промовляє репліку"));
    if(!data.shots.length){dialogue.append(make("p",t("Save a film plan to assign its dialogue.","Збережіть сценарний план, щоб призначити його репліки.")));}
    else{
      const shots=select();data.shots.forEach((s,i)=>shots.add(option(s.id,t("Shot ","Шот ")+(i+1)+" · "+s.seconds+" s")));
      if(!data.shots.some(s=>s.id===shot))shot=data.shots[0].id;
      shots.value=shot;shots.onchange=()=>{shot=shots.value;paint();};dialogue.append(field("Shot","Шот",shots));
      const current=data.shots.find(s=>s.id===shot);
      const speaker=select();actorOptions(speaker,t("Selected Voice stage","Обраний етап озвучення"));speaker.value=current.actor||"";
      speaker.onchange=()=>guard(()=>save("assign",{shot,actor:speaker.value||null}));dialogue.append(field("Default speaker for this shot","Основний голос цього шота",speaker));
      if(current.error)dialogue.append(make("p",t("Extend the shot or combine lines to give each one a frame.","Подовжте шот або об’єднайте репліки, щоб кожній вистачило кадру.")));
      else if(!current.lines.length)dialogue.append(make("p",t("This shot has no dialogue.","У цьому шоті немає реплік.")));
      for(const [i,line] of current.lines.entries()){
        const item=make("div",undefined,"cast-line");item.append(make("p",line.text));const who=select();who.add(option("@shot",t("Use shot speaker","Як у шоті")));
        actorOptions(who,t("Use selected Voice stage","Голос обраного етапу"));who.value=Object.hasOwn(line,"actor")?(line.actor||""):"@shot";
        who.onchange=()=>guard(()=>save("assign",{shot,line:line.line,actor:who.value==="@shot"?null:who.value||null,inherit:who.value==="@shot"}));
        item.append(field(t("Line ","Репліка ")+(i+1),t("Line ","Репліка ")+(i+1),who));
        const details=make("details");details.append(make("summary",line.recording?t("Assigned project recording","Призначено запис із проєкту"):t("Use a recorded performance","Використати власний запис")));
        const existing=select();existing.add(option("",t("Choose a project recording","Оберіть запис проєкту")));
        for(const a of data.assets)existing.add(option(a.id+"/"+a.revision,a.name));
        if(line.recording){existing.value=line.recording.asset.asset+"/"+line.recording.asset.revision;}
        const verified=make("input");verified.type="checkbox";
        const grant=make("label");grant.append(verified,document.createTextNode(t("I have permission to use this recording for this line.","Я маю дозвіл використати цей запис для цієї репліки.")));
        const attach=button("Assign recording","Прив’язати запис",()=>guard(async()=>{if(!verified.checked||!existing.value)throw Error(t("Choose a recording and confirm permission.","Оберіть запис і підтвердьте дозвіл."));
          const [asset,revision]=existing.value.split("/");await save("recording",{shot,line:line.line,asset:{asset,revision},authorized:true});}));
        const file=make("input");file.type="file";file.accept=".wav,.mp3,audio/wav,audio/mpeg";
        const upload=button("Import into this project","Імпортувати в цей проєкт",()=>guard(async()=>{
          const audio=file.files[0];if(!audio||audio.size>64*1024**2||!/[.](wav|mp3)$/i.test(audio.name))
            throw Error(t("Choose a WAV or MP3 up to 64 MiB.","Виберіть WAV або MP3 до 64 МіБ."));
          const scope=location.pathname.match(/^\/p\/[a-f0-9]{32}(?=\/|$)/)?.[0]||"";
          const response=await fetch(scope+"/api/project-assets?name="+encodeURIComponent(audio.name),{
            method:"POST",headers:{"Content-Type":"application/octet-stream"},body:audio});
          if(!response.ok){const info=await response.json();throw Error(info.error||t("Import failed.","Не вдалося імпортувати."));}
          await load();announce(t("Recording imported. Select it and confirm permission for this line.","Запис імпортовано. Оберіть його й підтвердьте дозвіл для цієї репліки."));
        }));
        if(line.needsPermission)details.append(make("p",t("The speaker changed. Confirm this recording for the new role.","Мовець змінився. Підтвердьте запис для нової ролі.")));
        details.append(existing,grant,attach,field("New WAV or MP3","Новий WAV або MP3",file),upload);
        if(line.recording)details.append(button("Use cast voice again","Повернути голос персонажа",()=>guard(()=>save("recording",{shot,line:line.line,asset:null}))));
        item.append(details);dialogue.append(item);
      }
      if(current.lines.length)dialogue.append(make("small",t("Use separate lines in the shot caption for different speakers.","Для різних мовців розділяйте репліки новим рядком у тексті шота.")));
    }
    body.append(dialogue);
    const revisionsPanel=make("details");revisionsPanel.append(make("summary",t("Cast history","Історія кастингу")));
    const entries=make("div");for(const h of history){const b=button("Restore","Відновити",()=>guard(()=>save("restore",{targetRevision:h.revision})));
      b.disabled=h.revision===data.revision;const record=make("div",undefined,"cast-row");record.append(make("span",(h.created||"")+" · "+h.revision.slice(0,8)),b);entries.append(record);}
    const getHistory=button("Show revisions","Показати версії",()=>guard(async()=>{history=(await api("stages/casting/history")).revisions;paint();host.querySelector(".cast-history").open=true;}));
    revisionsPanel.className="cast-history";revisionsPanel.append(getHistory,entries);body.append(revisionsPanel);outer.append(body);host.replaceChildren(outer);
  }
  async function load(){
    const version=++request;
    try{const value=await api("stages/casting");if(version!==request)return;
      const previous=data?.revision, previousEdition=edition;data=value;edition=data.language;lastPlan=data.planRevision;
      if(!data.characters.some(c=>c.id===actor))actor=data.characters[0]?.id||"";
      if(previous!==data.revision||previousEdition!==edition){resetProfile();audition="";history=[];clearAudio();}
      paint();
    }catch(e){if(!data)host.textContent=e.message;else announce(e.message,true);}
  }
  function refresh(){if(!data)return;if(currentLocale!==lang())paint();
    if(status()?.revision!==undefined&&status().revision!==lastPlan&&!reading)reading=load().finally(()=>{reading=null;});}
  return {load,refresh};
}

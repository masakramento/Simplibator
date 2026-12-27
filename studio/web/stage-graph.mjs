const words = {
  en:{title:"ComfyUI workflow", source:"Graph to open", next:"Next generation", take:"Exact selected take",
    open:"Open in ComfyUI", opening:"Opening local ComfyUI…", applied:"Workflow saved for this shot.",
    dirty:"Edited in ComfyUI · changes await saving", linked:"Connected to the local ComfyUI graph",
    save:"Save", copy:"Save as new workflow", name:"New workflow name", library:"Saved workflow", stock:"Studio default · LTX 2.5",
    apply:"Use for this shot", help:"Edit conditioning, sampler, sigma schedules, guidance or add image filters before CreateVideo. Studio binds the input frames, duration and output file.",
    wait:"Save the shot plan before opening a graph.", popup:"Allow a popup for this Studio site.",
    offline:"ComfyUI did not connect. Check the local service and reopen the editor.",
    changed:"The selected shot or plan changed. Reopen ComfyUI for the new selection.", pending:"The first frame will be supplied when the preceding stage finishes.",
    close:"Finish or discard your edits before switching graphs.", discard:"Discard pending graph edits?",
    planning:"Open the native graph for the selected shot.", queued:"Using this workflow for the selected shot.", confirmName:"Enter a name for the new workflow."},
  uk:{title:"Воркфлоу ComfyUI", source:"Який граф відкрити", next:"Наступна генерація", take:"Точний граф обраного дубля",
    open:"Відкрити в ComfyUI", opening:"Відкриваю локальний ComfyUI…", applied:"Воркфлоу збережено для цього шматка.",
    dirty:"Відредаговано в ComfyUI · очікує на збереження", linked:"Підключено до графа локального ComfyUI",
    save:"Зберегти", copy:"Додати як новий воркфлоу", name:"Назва нового воркфлоу", library:"Збережений воркфлоу", stock:"Стандартний Studio · LTX 2.5",
    apply:"Застосувати до шматка", help:"Редагуй промпти, семплер, сигми та силу прив’язки або встав фільтр зображення перед CreateVideo. Studio підставляє вхідні кадри, тривалість та вихідний файл.",
    wait:"Спочатку збережи сценарій із цим шматком.", popup:"Дозволь відкрити нове вікно для цієї Studio.",
    offline:"ComfyUI не відповів. Перевір локальний сервіс і знову відкрий редактор.",
    changed:"Шматок або версія сценарію змінилися. Відкрий граф заново для обраного шматка.",
    pending:"Перший кадр буде підставлено після завершення попереднього етапу.",
    close:"Збережи або відкинь зміни перед перемиканням графа.", discard:"Відкинути незбережені зміни графа?",
    planning:"Відкрий граф для обраного шматка.", queued:"Воркфлоу застосовано до вибраного шматка.", confirmName:"Введи назву нового воркфлоу."}
};
const BRIDGE = "simplibator-ltx-v1", COMFY = "http://127.0.0.1:8188";
const musicWords = {
  en:{title:"ACE-Step music workflow", next:"Next score", take:"Recorded score", section:"section",
    applied:"Music workflow saved for this Film.", planning:"Open the native workflow for this soundtrack.",
    stock:"Studio default · ACE-Step 1.5", apply:"Use for this soundtrack",
    help:"Edit the key, audio-code sampling, model shift and sampler in ComfyUI. Studio supplies the score direction, tempo, each section’s duration, seed and output.",
    changed:"The Film plan or music settings changed. Reopen the music workflow.",
    wait:"Save the Film plan and ACE-Step stage settings before opening the graph.",queued:"Using this workflow for the Film soundtrack."},
  uk:{title:"Музичний воркфлоу ACE-Step",next:"Наступна партитура",take:"Збережена партитура",section:"частина",
    applied:"Музичний воркфлоу збережено для фільму.",planning:"Відкрий воркфлоу цього саундтреку.",
    stock:"Стандартний · ACE-Step 1.5",apply:"Застосувати до саундтреку",
    help:"У ComfyUI можна змінити тональність, семплювання аудіокодів, зсув моделі та семплер. Studio підставляє опис музики, темп, тривалість і seed кожної частини та вихідний файл.",
    changed:"Сценарій або музичні налаштування змінилися. Відкрий граф повторно.",
    wait:"Спочатку збережи сценарій фільму та налаштування етапу ACE-Step.",queued:"Цей воркфлоу застосовано до саундтреку фільму."}
};

export function mountStageGraph({host,api,context,updated,locale,kind="video"}) {
  const music=kind==="music", path=music?"stages/music-graph":"stages/graph";
  const scope=c=>music?{planRevision:c.shot,expectedRevision:c.revision}:{shot:c.shot,expectedRevision:c.revision};
  const el=(tag, role) => {const n = document.createElement(tag); n.dataset.graph=role; return n;};
  const labels={}, elements={};
  function label(key, child) {
    const outer = document.createElement("label"), span = el("span",key+"-label");
    labels[key]=span; outer.append(span, child); return outer;
  }
  function button(key) {
    const b = el("button", key); b.type="button"; elements[key]=b; return b;
  }
  const title=el("h4","title"), help=el("p","help"), status=el("p","status");
  status.setAttribute("role","status"); status.setAttribute("aria-live","polite");
  const source=el("select","source"), library=el("select","library"), name=el("input","name");
  name.type="text"; name.maxLength=80;
  const wrap=el("div","controls"), row1=el("div","open-row"),row2=el("div","save-row"),row3=el("div","library-row");
  for(const row of [row1,row2,row3]) row.className="director-actions";
  row1.append(label("source",source),button("open"));
  row2.append(button("save"),label("name",name),button("copy"));
  row3.append(label("library",library),button("apply"));
  wrap.append(title,help,row1,status,row2,row3);
  host.append(wrap);
  const tr=k=>{
    const lang=locale?.()?.startsWith("uk") ? "uk" : "en";
    return (music && musicWords[lang][k]) || words[lang][k];
  };
  let active=null, records=[], libraryReady=false, statusKey="planning", detail="", previous=null,
      selectedSource="", busy=false, pending=null, libraryLoading=null, nextSections=1, sectionsRequested="";
  const sectionScope=c=>(c.shot||"")+"/"+(c.revision||"");
  function sources(c) {
    if (!music) return [...(c.take?["take"]:[]),"next"];
    const recorded=c.take && Array.isArray(c.sections) ? c.sections.length : 0;
    return [...Array.from({length:recorded},(_,i)=>"take:"+i), ...Array.from({length:nextSections},(_,i)=>"next:"+i)];
  }
  function sourceLabel(value) {
    const [type,index]=value.split(":");
    return tr(type)+(index!==undefined?" · "+tr("section")+" "+(Number(index)+1):"");
  }
  function message(key, str="") {statusKey=key;detail=str;status.textContent=key?tr(key):str;}
  function release(){if(active){clearTimeout(active.timer);active=null;} if(pending){pending.reject(Error(tr("changed")));pending=null;}}
  function render() {
    const c=context()||{};
    if(music && libraryReady && !libraryLoading && sectionScope(c)!==sectionsRequested)
      void readLibrary().catch(e=>message("",e.message));
    title.textContent=tr("title");help.textContent=tr("help");status.textContent=statusKey?tr(statusKey):detail;
    for(const [k,n] of Object.entries({...labels,...elements}))n.textContent=tr(k);
    const identity=(c.shot||"")+"/"+(c.revision||"")+"/"+(c.take||"")+(music?"/"+nextSections:"");
    if(previous !== identity) {
      const obsolete = active && (active.shot!==c.shot || active.revision!==c.revision);
      previous=identity;
      if(obsolete){message("changed");}
      else if(active?.snapshot)message(active.snapshot.dirty?"dirty":"linked");
      const choices=sources(c), preferred=c.take&&!c.workflow?"take":"next";
      selectedSource=choices.find(s=>s.split(":")[0]===preferred)||choices[0];
      source.replaceChildren(...choices.map(v=>new Option(sourceLabel(v),v)));
      if (libraryReady) library.value=c.workflow||"";
    } else {
      for(const option of source.options)option.textContent=sourceLabel(option.value);
    }
    source.value=selectedSource;
    const same=Boolean(active&&active.shot===c.shot&&active.revision===c.revision);
    elements.open.disabled=!c.shot||!c.revision||Boolean(c.dirty)||busy;
    elements.copy.disabled=!same||!active.snapshot||Boolean(c.dirty)||busy;
    elements.save.disabled=elements.copy.disabled||!active?.snapshot?.dirty;
    elements.apply.disabled=!c.shot||!c.revision||Boolean(c.dirty)||!libraryReady||busy;
    library.disabled=elements.apply.disabled;
    name.disabled=!same;
    if (library.options.length)library.options[0].textContent=tr("stock");
  }
  function showLibrary(values, sections) {
    if(music && Number.isInteger(sections) && sections>=1 && sections<=100) nextSections=sections;
    const prior=library.value;
    records=values;libraryReady=true;
    library.replaceChildren(new Option(tr("stock"),""),...records.map(item=>
      new Option(item.name+" · "+item.id.slice(0,8),item.id)));
    const bound=context()?.workflow;
    library.value=records.some(v=>v.id===bound)?bound:records.some(v=>v.id===prior)?prior:"";
  }
  async function readLibrary() {
    if(!libraryLoading) {
      sectionsRequested=sectionScope(context()||{});
      libraryLoading=api(path).then(data=>showLibrary(data.workflows,data.nextSections))
        .finally(()=>{libraryLoading=null;render();});
    }
    return libraryLoading;
  }
  source.onchange=()=>{selectedSource=source.value;};
  function allowedToLeave(){return !active?.snapshot?.dirty||window.confirm(tr("discard"));}
  elements.open.onclick=async()=>{
    const c=context()||{};
    if(c.dirty||!c.shot||!c.revision){message("wait");return;}
    if(!allowedToLeave())return;
    release();
    const win=window.open("about:blank","_blank");
    if(!win){message("popup");return;}
    const token=crypto.randomUUID().replaceAll("-","");
    const s={win,token,revision:c.revision,shot:c.shot,opened:null,snapshot:null,timer:null};
    active=s;message("opening");render();
    try {
      const [source,section]=selectedSource.split(":");
      const options=music?{section:Number(section||0),...(source==="take"?{export:c.take}:{})}:
                          source==="take"&&c.take?{take:c.take}:{keepEnd:Boolean(c.keepEnd)};
      s.opened=await api(path+"/open",{...scope(c),...options});
      if(active!==s){win.close();return;}
      if(s.opened.comfy!==COMFY)throw Error(tr("offline"));
      const url=new URL(COMFY);
      url.searchParams.set("studioOrigin",location.origin);url.searchParams.set("studioBridge",token);
      s.timer=setTimeout(()=>{if(active===s&&!s.snapshot){message("offline");render();}},45000);
      win.location.replace(url.href);
    }catch(e){if(active===s){message("",e.message);release();render();}win.close();}
  };
  const post=(s,event, fields={})=>s.win.postMessage({bridge:BRIDGE,token:s.token,event,...fields},COMFY);
  window.addEventListener("message",({origin,source:from,data})=>{
    const s=active;
    if(!s?.opened||from!==s.win||origin!==COMFY||data?.bridge!==BRIDGE||data.token!==s.token)return;
    if(data.event==="ready")post(s,"load",{graph:s.opened.graph,layout:s.opened.layout,locale:locale?.(),stage:kind});
    if(data.event==="snapshot") {
      s.snapshot={graph:data.graph,layout:data.layout,dirty:data.dirty===true};
      clearTimeout(s.timer);
      const c=context()||{};
      message(s.shot!==c.shot||s.revision!==c.revision?"changed":
        s.snapshot.dirty?"dirty":s.opened.deferredFirst?"pending":"linked");
      if(pending&&pending.request===data.request){pending.resolve();pending=null;}
      render();
    }
    if(data.event==="error"){message("",data.message);if(pending){pending.reject(Error(data.message));pending=null;}render();}
  });
  async function sync(s){
    if(s.win.closed)return;
    const request=crypto.randomUUID();
    await new Promise((resolve,reject)=>{
      const timer=setTimeout(()=>{if(pending?.request===request)pending=null;reject(Error(tr("offline")));},4500);
      pending={request,resolve:()=>{clearTimeout(timer);resolve();},reject:e=>{clearTimeout(timer);reject(e);}};
      post(s,"snapshot",{request});
    });
  }
  async function store(mode) {
    const s=active,c=context()||{};if(!s||!s.snapshot||busy)return;
    if(mode==="copy"&&!name.value.trim()){message("confirmName");name.focus();return;}
    busy=true;render();
    try {
      await sync(s);
      const data=await api(path+"/save",{mode,name:name.value.trim(),session:s.opened.session,
        ...scope(c),graph:s.snapshot.graph,layout:s.snapshot.layout});
      release();name.value="";await updated(data.state);
      showLibrary(data.workflows,data.nextSections);library.value=data.workflow;message("applied");
    }catch(e){message("",e.message);}finally{busy=false;render();}
  }
  elements.save.onclick=()=>void store("save");elements.copy.onclick=()=>void store("copy");
  elements.apply.onclick=async()=>{
    if(busy||!allowedToLeave())return;
    const c=context()||{};busy=true;render();
    try{const data=await api(path+"/select",{...scope(c),workflow:library.value||null});
      release();await updated(data.state);showLibrary(data.workflows,data.nextSections);library.value=data.workflow||"";message("queued");
    }catch(e){message("",e.message);}finally{busy=false;render();}
  };
  render();
  void readLibrary().catch(e=>message("",e.message));
  return {refresh:render, reload:readLibrary};
}

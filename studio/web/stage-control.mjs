import {mountStageGraph} from "./stage-graph.mjs";
import {mountProfiles} from "./film-profiles.mjs";
import {mountPlannerPicker} from "./film-planner-picker.mjs";

const $ = id => document.getElementById(id);
const node = (tag, text, cls) => {
  const el=document.createElement(tag);
  if (text !== undefined) el.textContent=text;
  if (cls) el.className=cls;
  return el;
};
const button = (text, work, cls="action action-secondary") => {
  const el=node("button",text,cls); el.type="button"; el.onclick=work; return el;
};
const check = (text, checked=false) => {
  const label=node("label",undefined,"stage-check"), input=node("input");
  input.type="checkbox"; input.checked=checked; label.append(input,node("span",text)); return [label,input];
};
const link = (label, url) => {
  const a=node("a",label); a.href=url; a.target="_blank"; a.rel="noopener noreferrer"; return a;
};
const pricing={
  "ltx-api":"https://docs.ltx.io/pricing","image-api":"https://developers.openai.com/api/docs/pricing",
  "claude-api":"https://platform.claude.com/docs/en/about-claude/pricing",
  "azure-api":"https://azure.microsoft.com/en-us/pricing/details/cognitive-services/speech-services/",
  "eleven":"https://elevenlabs.io/pricing/api"
};
export function mountStages({api,locale,graphContext,onGraph,onSaved,assets,status,mediaUrl,saveDraft,translate,treatment=()=>null,writer=()=>null}) {
  let data=null, stage=null, draft=null, tab="templates", writing=false, graph=null, graphEdited=false;
  let prevLocale="", lastState=null, pendingConsent=null, proposal=null;
  let lastTreatment="",lastWriter="";
  let preview=null;
  let musicGraph=null, musicEdited=false;
  let hardware=null, planner=null;
  const tr=(en,uk)=>locale()==="uk"?uk:en;
  const loc=field=>field?.[locale()] ?? field?.en ?? "";
  const meta=id=>data?.stages.find(row=>row.id===id);
  const chosen=()=>stage.templates.find(row=>row.id===draft.template);
  const stageMessage=(msg="",err=false)=>{ $("stage-message").textContent=msg; $("stage-message").classList.toggle("error",err); };
  const modeLabel=mode=>mode==="local"?tr("Local","Локально"):mode==="commercial"?tr("Paid API","Платний API"):tr("Own API","Власний API");
  function ensureGraph() {
    if (graph) return;
    graph=mountStageGraph({host:$("stage-graph"),api,locale,context:graphContext,updated:onGraph});
    const target=$("stage-graph").querySelector('[data-graph="status"]');
    if(target)new MutationObserver(()=>{
      const changed=/Edited in ComfyUI|Відредаговано в ComfyUI/.test(target.textContent);
      if(changed!==graphEdited){graphEdited=changed; overview();}
    }).observe(target,{childList:true,subtree:true,characterData:true});
  }
  function ensureMusicGraph(){
    if(musicGraph)return;
    const host=$("stage-music-graph");
    musicGraph=mountStageGraph({kind:"music",host,api,locale,context:()=>{
      const cfg=meta("music")?.selected, receipt=status()?.export,record=receipt?.stageReceipts?.music;
      return {shot:status()?.revision,revision:data?.revision,workflow:cfg?.workflow,
        take:record?.template==="ace-step"?receipt?.id:null,sections:record?.sections||[],
        dirty:graphContext().dirty || cfg?.template!=="ace-step" || (stage?.id==="music" && JSON.stringify(draft?.options)!==JSON.stringify(cfg?.options))};
    },updated:async()=>{await load();await onSaved("music","ace-step");stage=meta("music");draft=structuredClone(stage.selected);renderDialog();}});
    const n=host.querySelector('[data-graph="status"]');
    if(n)new MutationObserver(()=>{const edited=/Edited in ComfyUI|Відредаговано в ComfyUI/.test(n.textContent);if(edited!==musicEdited){musicEdited=edited;overview();}}).observe(n,{childList:true,subtree:true,characterData:true});
  }
  async function load() { data=await api("stages"); overview(); }
  function overview() {
    if (!data) return;
    $("stages-title").textContent=tr("Production stages","Етапи виробництва");
    languageControls();
    const clip=treatment()==="clip";
    const fixed=clip?{
      voice:tr("Voice in the master recording","Голос з основного запису"),
      music:tr("Original recording","Оригінальний запис"),effects:tr("Effects in the recording","Ефекти з запису"),
      mix:tr("Original recording · FFmpeg","Оригінальний запис · FFmpeg"),
      captions:tr("Timed lyrics · SRT","Текст із таймкодами · SRT"),
      export:"FFmpeg · AAC / H.264",qc:"FFprobe · 24 fps"}:{};
    const writerName={builtin:tr("Local directing presets","Локальні правила постановки"),ollama:"Ollama",codex:"OpenAI · Codex"};
    const remote=data.stages.filter(s=>!fixed[s.id] && !(s.id==="script" && writerName[writer()]) && s.selected.enabled && s.templates.find(t=>t.id===s.selected.template).mode!=="local").length;
    $("stage-overview").textContent=remote?tr("Next run · stages using API: ","Наступний запуск · етапів через API: ")+remote:tr("Next run · local processing","Наступний запуск · локальна обробка");
    const fragment=document.createDocumentFragment();
    for(const row of data.stages){
      const sel=row.templates.find(t=>t.id===row.selected.template), wrap=node("div",undefined,"stage-line");
      const main=button("",()=>open(row.id,"instruction"),"stage-row");
      main.dataset.stage=row.id; main.dataset.off=String(!row.selected.enabled);
      const engine=fixed[row.id]?(row.id==="captions"&&!row.selected.enabled?tr("Off","Вимкнено"):tr("Local","Локально")+" · "+fixed[row.id]):
        row.id==="script" && writerName[writer()]?writerName[writer()]:
        row.id==="video" && clip && sel.mode==="local"?"ComfyUI · LTX 2.5 Audio-to-Video":
        row.id==="video" && treatment()==="shorts" && sel.mode==="local"?"ComfyUI · LTX 2.5 · 576 × 1024":
        row.selected.enabled?modeLabel(sel.mode)+" · "+sel.engine:tr("Off","Вимкнено");
      main.append(node("strong",loc(row.name)),node("small",engine,"stage-tool"),
                  node("small",fixed[row.id]?tr("Uses the selected recording and its time range.","Використовує вибраний запис і його часові межі."):loc(row.description)));
      wrap.append(main);
      const shortcuts=node("div",undefined,"stage-shortcuts");
      const templates=button(tr("Templates","Шаблони"),()=>open(row.id,"templates"),"stage-text-button");
      templates.dataset.templates=row.id; shortcuts.append(templates);
      if(fixed[row.id]){
        main.dataset.off=String(row.id==="captions"&&!row.selected.enabled);
        const audio=()=>document.getElementById("clip-audio-panel").scrollIntoView({block:"center"});
        main.onclick=audio;
        if(row.id!=="captions"){
          templates.textContent=tr("Recording","Запис");templates.onclick=audio;
        }
      }
      if(row.id==="video" && sel.mode==="local"){
        const native=button(graphEdited?tr("Edited · ComfyUI ↗","Відредаговано · ComfyUI ↗"):"ComfyUI ↗",()=>{
          open("video","templates"); ensureGraph(); graph.refresh();
          const launch=$("stage-graph").querySelector('[data-graph="open"]');
          if(launch && !launch.disabled) launch.click(); else $("stage-graph").scrollIntoView({block:"center"});
        },"stage-text-button");
        native.dataset.native="comfy"; shortcuts.append(native);
      }
      if(!clip && row.id==="music" && sel.id==="ace-step"){
        const native=button(musicEdited?tr("Edited · ComfyUI ↗","Відредаговано · ComfyUI ↗"):"ComfyUI ↗",()=>{
          open("music","templates");ensureMusicGraph();musicGraph.refresh();
          const launch=$("stage-music-graph").querySelector('[data-graph="open"]');if(launch && !launch.disabled)launch.click();
        },"stage-text-button");native.dataset.native="music";shortcuts.append(native);
      }
      wrap.append(shortcuts); fragment.append(wrap);
    }
    const focused=document.activeElement?.dataset||{};
    $("stage-list").replaceChildren(fragment);
    if(focused.stage || focused.templates){
      const key=focused.stage?"stage":"templates";
      $("stage-list").querySelector("[data-"+key+"='"+focused[key]+"']")?.focus({preventScroll:true});
    }
    showEvidence();
  }
  function languageControls(){
    const select=$("film-language");
    $("film-language-label").textContent=tr("Film language · dialogue & subtitles","Мова фільму · озвучка й субтитри");
    const prime=["en","uk","de","fr","pl"];
    const order=x=>prime.includes(x.id)?prime.indexOf(x.id):20;
    const list=[...(data.languages||[])].sort((a,b)=>order(a)-order(b)||loc(a.name).localeCompare(loc(b.name),locale()));
    select.replaceChildren(new Option(tr("Follow the script","За мовою сценарію"),"auto"),
      ...list.map(l=>new Option(loc(l.name)+(l.native && l.native!==loc(l.name)?" · "+l.native:""),l.id)));
    select.value=data.language||"auto";
    $("film-voice-choices").textContent=tr("Choose a voice","Вибрати голос");
    $("translate-dialogue").textContent=tr("Translate existing lines · local","Перекласти готові репліки · локально");
    $("translate-dialogue").disabled=select.value==="auto" || !status()?.plan || graphContext().running;
    select.disabled=Boolean(graphContext().running);
    if(data.language && data.language!=="auto"){
      const options=meta("voice").templates.filter(t=>t.mode==="local" && t.compatible && t.id!=="import-voice");
      const supported=options.map(t=>t.id==="piper"?(data.voices?.[0]?.engine==="espeak-ng"?"eSpeak NG":"Piper"):t.engine);
      let guidance=tr("Local speech choices: ","Локальна озвучка: ")+supported.join(" · ");
      if(options.length===1 && data.voices?.[0]?.quality==="formant"){
        guidance=tr("eSpeak NG gives a synthetic timing voice. For a natural performance choose a recording or Azure Speech.",
          "eSpeak NG дає синтетичний голос для перевірки таймінгу. Для природної озвучки вибери власний запис або Azure Speech.");
      }
      $("film-language-status").textContent=guidance;
    }else $("film-language-status").textContent="";
  }
  $("film-voice-choices").onclick=()=>open("voice","templates");
  $("film-language").onchange=async e=>{
    e.target.disabled=true;
    try{
      await api("stages/language",{expectedRevision:data.revision,language:e.target.value});
      await load();await onSaved("language",null);
    }catch(error){e.target.value=data.language||"auto";$("film-language-status").textContent=error.message;}
    finally{e.target.disabled=false;}
  };
  $("translate-dialogue").onclick=async()=>{
    const b=$("translate-dialogue");b.disabled=true;
    const message=$("film-language-status");message.textContent=tr("Translating with local Ollama…","Локальна Ollama перекладає репліки…");
    try{
      await saveDraft();
      preview=await api("stages/translate",{expectedRevision:status().revision,stageRevision:data.revision});
      const root=$("dialogue-lines");root.replaceChildren();
      for(const [i,line] of preview.lines.entries()){
        const label=node("label",String(i+1)+". "+line.source,"stage-area"),field=node("textarea");
        field.rows=2;field.maxLength=280;field.value=line.text;field.dataset.line=line.shot;label.append(field);root.append(label);
      }
      $("dialogue-title").textContent=tr("Review the translated dialogue","Перевір переклад реплік");
      $("dialogue-save").textContent=tr("Save as a new script revision","Зберегти нову версію сценарію");
      $("dialogue-cancel").textContent=tr("Cancel","Скасувати");$("dialogue-message").textContent="";
      $("dialogue-preview").showModal();languageControls();
    }catch(error){message.textContent=error.message;}finally{b.disabled=false;}
  };
  $("dialogue-cancel").onclick=()=>$("dialogue-preview").close();
  $("dialogue-save").onclick=async()=>{
    const b=$("dialogue-save");b.disabled=true;
    try{
      const lines=new Map(Array.from($("dialogue-lines").querySelectorAll("textarea"),el=>[el.dataset.line,el.value]));
      await translate(preview,lines);$("dialogue-preview").close();
    }catch(error){$("dialogue-message").textContent=error.message;}finally{b.disabled=false;}
  };
  function showEvidence(){
    const receipt=status()?.export;
    $("stage-evidence").hidden=!receipt;
    if(!receipt)return;
    $("stage-evidence-title").textContent=tr("Last export · execution record","Останній експорт · фактично виконані етапи");
    const target=$("stage-evidence-body");target.replaceChildren();
    if(!receipt.stageReceipts){
      target.append(node("p",tr("This film predates stage receipts. Its original shot workflows remain available in each take.",
        "Цей фільм створено до появи журналу етапів. Оригінальні графи збереглися в кожному дублі.")));
    } else {
      for(const s of data.stages){
        const r=receipt.stageReceipts[s.id];if(!r)continue;
        const name=r.template==="saved-plan"?tr("Saved script","Збережений сценарій"):r.template==="mixed"?tr("Mixed workflows","Кілька графів"):loc(s.templates.find(t=>t.id===r.template)?.name)||r.template;
        let value=r.state==="skipped"?tr("Skipped","Пропущено"):name;
        if(r.artifactSource==="cached")value+=" · "+tr("saved result","збережений результат");
        target.append(node("span",loc(s.name)+" · "+value));
      }
    }
    for(const file of [...(receipt.audioExports||[]),...(receipt.stageArtifacts||[])]){
      const url=mediaUrl(file.url);if(url){const a=node("a",file.file);a.href=url;a.download=file.file;target.append(a);}
    }
  }
  function open(id,which){
    stage=meta(id); if(!stage)return;
    draft=structuredClone(stage.selected); tab=which; proposal=null; stageMessage();
    if(!$("stage-dialog").open)$("stage-dialog").showModal();
    renderDialog();
  }
  function renderDialog(){
    if(!stage)return;
    $("stage-dialog-title").textContent=loc(stage.name);
    $("stage-description").textContent=loc(stage.description);
    $("stage-close").ariaLabel=tr("Close","Закрити");
    $("tab-templates").textContent=tr("Templates","Шаблони");
    $("tab-instruction").textContent=tr("Stage prompt","Промпт етапу");
    $("tab-templates").setAttribute("aria-pressed",String(tab==="templates"));
    $("tab-instruction").setAttribute("aria-pressed",String(tab==="instruction"));
    $("stage-templates").hidden=tab!=="templates"; $("stage-instruction").hidden=tab!=="instruction";
    $("stage-switch").hidden=!stage.optional;
    $("stage-switch").querySelector("span").textContent=tr("Include this stage","Увімкнути цей етап");
    $("stage-enabled").checked=draft.enabled;
    $("stage-apply").textContent=tr("Save stage","Зберегти етап");
    $("stage-apply").hidden=tab==="instruction";
    $("stage-apply").disabled=writing || Boolean(graphContext().running);
    if(tab==="templates")renderCards(); else renderInstruction();
  }
  function showTemplate(t){
    draft.template=t.id;draft.options= t.id===stage.selected.template?structuredClone(stage.selected.options):{};
    draft.enabled=true;proposal=null;stageMessage();renderDialog();
  }
  function renderCards(){
    const cards=$("stage-cards");cards.replaceChildren();
    for(const mode of ["local","api"]){
      cards.append(node("h3",mode==="local"?tr("On this computer","На цьому комп’ютері"):tr("API with a key","API з ключем"),"stage-group-title"));
      const group=node("div",undefined,"stage-choices");
      for(const t of stage.templates.filter(t=>(t.mode==="local")===(mode==="local"))){
        const card=button("",()=>showTemplate(t),"stage-card");card.dataset.template=t.id;
        card.setAttribute("aria-pressed",String(draft.template===t.id));
        const landscapeOnly=stage.id==="video" && treatment()==="shorts" && t.id==="ltx-api";
        card.disabled=t.compatible===false || landscapeOnly;
        card.append(node("strong",loc(t.name)),node("small",loc(t.description)));
        if(t.mode!=="local")card.append(node("small",modeLabel(t.mode)));
        if(t.compatible===false)card.append(node("small",tr("Unavailable for this Film language","Недоступно для цієї мови фільму")));
        if(landscapeOnly)card.append(node("small",tr("Landscape only in this Studio template","Цей шаблон студії підтримує лише горизонтальне відео")));
        group.append(card);
      }
      cards.append(group);
    }
    const current=chosen();
    renderOptions(current);renderConnection(current);renderTools(current);
    hardware?.destroy();planner?.destroy();hardware=null;planner=null;
    const hw=$("stage-hardware"),lm=$("stage-planner");
    hw.hidden=stage.id!=="video"||current.mode!=="local";
    lm.hidden=stage.id!=="script"&&stage.id!=="video";
    if(!hw.hidden)hardware=mountProfiles({host:hw,api,locale,status,graphContext,stage:stage.id,template:current.id,onSaved:async()=>{
      await load();await onSaved("video",meta("video").selected.template);stage=meta("video");graph?.refresh();
    }});
    if(!lm.hidden)planner=mountPlannerPicker({host:lm,api,locale,saved:async()=>{await load();await onSaved("script","ollama");
      if(stage.id==="script"){stage=meta("script");draft=structuredClone(stage.selected);renderDialog();}},
      openCloud:id=>{open("script","templates");showTemplate(stage.templates.find(t=>t.id===id));}});
    $("stage-graph").hidden=stage.id!=="video" || current.mode!=="local";
    if(!$("stage-graph").hidden){ensureGraph();graph.refresh();}
    $("stage-music-graph").hidden=stage.id!=="music" || current.id!=="ace-step" || stage.selected.template!=="ace-step";
    if(!$("stage-music-graph").hidden){ensureMusicGraph();musicGraph.refresh();}
  }
  const fields={asset:["Project media","Ресурс проєкту"],index:["Frame (from 0)","Кадр (від 0)"],speaker:["Speaker","Голос"],pace:["Speech rate (%)","Темп мовлення (%)"],tempo:["Tempo (BPM)","Темп (BPM)"],mood:["Mood","Настрій"],cue:["Sound cue","Звукова подія"],audioFormat:["Audio download","Формат звуку"],region:["Azure resource region","Регіон ресурсу Azure"],voiceId:["ElevenLabs voice ID","ID голосу ElevenLabs"],sourceGain:["Take audio (%)","Звук дублів (%)"],voiceGain:["Voice (%)","Голос (%)"],musicGain:["Music (%)","Музика (%)"],effectsGain:["Effects (%)","Шуми (%)"]};
  const optionUk={tetiana:"Тетяна",lada:"Лада",mykyta:"Микита",serhiy:"Сергій",upbeat:"Бадьорий",curious:"Допитливий",gentle:"Лагідний",auto:"Автоматично",steps:"Кроки",wind:"Вітер",water:"Вода",chime:"Дзвін",knock:"Стук",splash:"Сплеск",both:"WAV та MP3"};
  Object.assign(fields,{expression:["Performance","Манера мовлення"],musicPrompt:["Music brief","Промпт музики"],seed:["Seed","Сід"]});
  Object.assign(optionUk,{natural:"Звичайна",laugh:"Зі сміхом",breath:"З подихом",sigh:"Із зітханням",
    "female-mezzo-adult-bright":"Світлий жіночий мецо-сопрано","male-baritone-mature-warm":"Теплий чоловічий баритон","child-boy-mid-warm":"Теплий дитячий голос"});
  function renderOptions(t){
    const parent=$("stage-options");parent.replaceChildren();
    if(stage.id==="voice"){
      const casting=button(tr("Child voices and character casting…","Дитячі голоси та озвучення персонажів…"),()=>{
        $("stage-dialog").close();$("cast-panel").open=true;$("cast-panel").scrollIntoView({block:"start"});
      });
      parent.append(casting);
    }
    const wrap=node("div",undefined,"stage-fields");
    for(const [key,field] of Object.entries(t.fields)){
      const label=node("label",tr(...(fields[key]||[key,key])));
      let input;
      if(field.type==="asset"){
        input=node("select"); const val=draft.options[key]; input.add(new Option(tr("Select project media","Вибери з медіатеки"),""));
        for(const a of assets().filter(a=>field.kind==="video"?["video/mp4","video/webm"].includes(a.mime):["audio/wav","audio/mpeg"].includes(a.mime))){
          input.add(new Option(a.name,a.id+"/"+a.revision));
        }
        input.value=val?val.asset+"/"+val.revision:"";
        input.onchange=()=>{const [asset,revision]=input.value.split("/");if(asset)draft.options[key]={asset,revision};else delete draft.options[key];};
      }else if(field.type==="enum"){
        input=node("select"); for(const val of field.values){
          const voice=t.id==="piper"&&key==="speaker"?data.voices?.find(v=>v.id===val):null;
          input.add(new Option(voice?voice.name+" · "+voice.engine:locale()==="uk"?optionUk[val]||val:val,val));
        }
        input.value=draft.options[key]??field.default;
        input.onchange=()=>{draft.options[key]=input.value;if(key==="speaker")renderTools(t);};
      }else{
        input=node("input"); input.type=field.type==="int"?"number":"text";
        if(field.type==="int"){input.min=field.min;input.max=field.max;input.step=1;}
        if(field.type==="text")input.maxLength=field.max;
        input.value=draft.options[key]??field.default;
        input.oninput=()=>{draft.options[key]=field.type==="int"?input.valueAsNumber:input.value;};
      }
      input.dataset.option=key;label.append(input);wrap.append(label);
    }
    parent.append(wrap);
    if(t.license){const p=node("p",undefined,"stage-note");p.append(node("span",t.license+" "));if(t.source)p.append(link(tr("Source","Джерело"),t.source));parent.append(p);}
    if(stage.optional)parent.append(node("p",tr("Enabling a stem also selects stem mixing.","Увімкнення окремої доріжки також увімкне зведення доріжок."),"stage-note"));
    if(["voice","music","effects","captions","mix","qc","export"].includes(stage.id) && t.id===stage.selected.template){
      const [label,tick]=check(tr("Produce a new version of this stage on the next run.","Створити нову версію цього етапу під час наступного запуску."),draft.newVariant===true);
      tick.onchange=()=>{draft.newVariant=tick.checked;};parent.append(label);
    }
  }
  async function attempt(fn){
    if(writing)return;
    writing=true;$("stage-apply").disabled=true;stageMessage();
    try{await fn();}catch(e){stageMessage(e.message,true);}finally{writing=false;$("stage-apply").disabled=Boolean(graphContext().running);}
  }
  function renderConnection(t){
    const parent=$("stage-connection");parent.replaceChildren();if(t.mode==="local")return;
    const panel=node("div",undefined,"stage-area");
    if(t.connection?.bound){
      panel.append(node("p",(t.mode==="commercial"?tr("Session key saved · ","Ключ у пам’яті поточного сеансу · "):tr("Worker connected · ","Сервер під’єднано · "))+t.connection.endpoint));
      panel.append(button(tr("Forget key","Забути ключ"),()=>attempt(async()=>{
        await api("stages/forget",{stage:stage.id,template:t.id});t.connection={bound:false};renderConnection(t);
      })));parent.append(panel);return;
    }
    let endpoint;
    if(t.mode==="selfhost"){
      const label=node("label",tr("Worker URL on loopback or through your tunnel","URL сервера на цьому ПК або через твій тунель"));endpoint=node("input");endpoint.type="url";endpoint.placeholder="http://127.0.0.1:8271";label.append(endpoint);panel.append(label);
    }
    const label=node("label",tr("API key · kept until Studio exits","API-ключ · зберігається в пам’яті до закриття Studio"));
    const key=node("input");key.type="password";key.autocomplete="off";key.spellcheck=false;label.append(key);panel.append(label);
    const msg=t.mode==="commercial"?tr("Store this key for this Film and stage. Generation is approved separately.","Зберегти ключ для цього фільму та етапу. Генерація потребує окремого підтвердження."):tr("Send the key to this worker to verify its identity and supported stage.","Надіслати ключ цьому серверу для перевірки його ідентичності та доступності етапу.");
    const [ack,approval]=check(msg);panel.append(ack);
    const connect=button(tr("Connect key","Під’єднати ключ"),()=>attempt(async()=>{
      if(!approval.checked || !key.value)throw Error(tr("Enter a key and confirm the connection.","Введи ключ і підтвердь підключення."));
      const secret=key.value;key.value="";
      t.connection=await api("stages/connect",{stage:stage.id,template:t.id,key:secret,endpoint:endpoint?.value,consent:true});
      renderConnection(t);
    }));panel.append(connect);parent.append(panel);
  }
  function renderTools(t){
    const parent=$("stage-tools");parent.replaceChildren();
    const voice=data.voices?.find(v=>v.id===draft.options.speaker) || data.voices?.[0];
    const toolId=({holos:"holos-uk-int8",supertonic:"supertonic-3","ace-step":"ace-step-15-turbo"})[t.id] ||
      (t.id==="piper"?(draft.options.speaker==="serhiy"?"piper-serhiy":voice?.tool):null);
    const tool=data.tools.find(x=>x.id===toolId);if(!tool)return;
    const wrap=node("div",undefined,"stage-area");
    if(tool.installed){wrap.append(node("p",tool.name+" · "+tr("installed","встановлено")));}
    else {
      wrap.append(node("p",tool.name+" · "+(tool.bytes/1e6).toFixed(1)+" MB · "+tool.license));
      wrap.append(node("small",tool.destination,"stage-note"));
      if(tool.source)wrap.append(link(tr("Model and license","Модель і ліцензія"),tool.source));
      const [ack,ok]=check(tr("Download the listed files and install this tool locally.","Завантажити вказані файли та встановити цей інструмент локально."));wrap.append(ack);
      wrap.append(button(tr("Download & verify","Завантажити й перевірити"),()=>attempt(async()=>{
        if(!ok.checked)throw Error(tr("Confirm this download first.","Спочатку підтвердь завантаження."));
        await api("stages/install",{tool:tool.id,manifestSha256:tool.manifestSha256,consent:true});tool.installed=true;renderTools(t);
      })));
    }parent.append(wrap);
  }
  function renderInstruction(){
    const parent=$("stage-instruction");parent.replaceChildren();
    const panel=node("div",undefined,"stage-area");
    panel.append(node("p",tr("Describe what should change. Review the proposed template and settings before applying them.","Опиши потрібну зміну. Перед збереженням ти побачиш запропонований шаблон і його параметри.")));
    const input=node("textarea");input.rows=3;input.maxLength=2000;input.value=draft.instruction??"";
    input.oninput=()=>{draft.instruction=input.value;};
    input.placeholder=stage.id==="voice"?tr("Use a local Ukrainian voice, a lively delivery and 110% speed.","Хочу жвавий український голос, повністю локально, темп 110%."):"";
    const label=node("label",tr("Instructions for this stage","Що змінити в цьому етапі"));label.append(input);panel.append(label);
    const select=node("select");select.add(new Option(tr("Local template matcher","Локальний підбір шаблону"),"local"));
    select.add(new Option("Codex · "+tr("official client","офіційний клієнт"),"codex")); select.options[1].disabled=!data.advisor.codex;
    const l=node("label",tr("Prepare a proposal with","Хто підготує пропозицію"));l.append(select);panel.append(l);
    const [ack,ok]=check(tr("Send this instruction and the template descriptions to my signed-in Codex client.","Передати цей промпт та опис шаблонів моєму авторизованому клієнту Codex."));ack.hidden=true;select.onchange=()=>{ack.hidden=select.value!=="codex";ok.checked=false;};panel.append(ack);
    const result=node("div");panel.append(button(tr("Prepare proposal","Підготувати пропозицію"),()=>attempt(async()=>{
      if(select.value==="codex" && !ok.checked)throw Error(tr("Confirm the transfer to Codex first.","Спочатку підтвердь передачу в Codex."));
      const p=await api("stages/propose",{stage:stage.id,prompt:input.value,provider:select.value,locale:locale(),consent:ok.checked});
      const target=stage.templates.find(t=>t.id===p.templateId);
      proposal=p; result.replaceChildren();result.className="stage-review";
      result.append(node("strong",loc(target.name)),node("p",p.reason),node("p",Object.entries(p.options||{}).map(([k,v])=>tr(...(fields[k]||[k,k]))+" = "+(locale()==="uk"?optionUk[v]||v:v)).join(" · ")));
      result.append(button(tr("Review proposed settings","Переглянути запропоновані зміни"),()=>{
        draft={template:p.templateId,options:{...(p.templateId===stage.selected.template?stage.selected.options:{}),...p.options},instruction:p.instruction,enabled:true};tab="templates";renderDialog();
      }));
    })),result); parent.append(panel);
  }
  function prepareApproval(rows,token){
    return new Promise(resolve=>{
      const d=$("stage-consent"), target=$("consent-body");
      pendingConsent=resolve; target.replaceChildren();
      $("consent-title").textContent=tr("Approve this run","Підтвердження цього запуску");
      const paid=rows.some(r=>r.mode==="commercial");
      for(const r of rows){
        const s=meta(r.stage), box=node("div",undefined,"stage-review");
        const tpl=s.templates.find(t=>t.id===r.template);
        box.append(node("strong",loc(s.name)+" · "+loc(tpl.name)),node("p",r.destination),node("p",loc(s.sends)),
                   node("p",tr("Up to ","До ")+r.calls+tr(" generation requests"," запитів обробки")));
        const units={videoSeconds:["seconds of video","с відео"],musicSeconds:["seconds of music","с музики"],effectSeconds:["seconds of effects","с ефектів"],characters:["characters","символів"],storyCharacters:["story characters","символів сценарію"],maxOutputTokens:["max. output tokens","макс. вихідних токенів"],images:["images","зображень"]};
        if(r.units)box.append(node("p",Object.entries(r.units).map(([k,v])=>v+" "+tr(...units[k])).join(" · ")));
        if(r.mode==="commercial"){
          box.append(node("p",r.estimateUSD!=null?tr("Published estimate · US$","Орієнтир за опублікованим тарифом · $")+r.estimateUSD.toFixed(2):tr("Charges follow the provider’s account rate.","Вартість залежить від тарифу твого акаунта.")));
          box.append(link(tr("Provider pricing","Тариф провайдера"),pricing[r.template]||pricing.eleven));
        }target.append(box);
      }
      const [send,sendOk]=check(tr("Allow transfer of the listed materials for this run.","Дозволяю передачу перелічених матеріалів для цього запуску."));target.append(send);
      const [cost,costOk]=check(tr("I approve provider charges for the listed scope.","Підтверджую витрати провайдерів в указаному обсязі."));if(paid)target.append(cost);
      const finish=value=>{pendingConsent=null;d.close();resolve(value);};
      const buttons=node("div",undefined,"stage-buttons");
      const go=button(tr("Approve and run","Підтвердити й запустити"),()=>finish({token,transfer:true,costs:paid && costOk.checked}),"action action-primary");
      go.disabled=true;sendOk.onchange=costOk.onchange=()=>{go.disabled=!sendOk.checked||(paid&&!costOk.checked);};
      buttons.append(button(tr("Cancel","Скасувати"),()=>finish(null)),go);target.append(buttons);d.showModal();
    });
  }
  async function request(operation,path,body){
    const review=await api("stages/preflight",{operation,request:body});
    if(!review.stages.length)return api(path,body);
    const consent=await prepareApproval(review.stages,review.token);
    if(!consent)throw Error(tr("Run canceled.","Запуск скасовано."));
    return api(path,{...body,consent});
  }
  $("stage-consent").addEventListener("close",()=>{if(pendingConsent){const res=pendingConsent;pendingConsent=null;res(null);}});
  $("stage-close").onclick=()=>$("stage-dialog").close();
  $("stage-dialog").addEventListener("close",()=>{$("stage-connection").replaceChildren();hardware?.destroy();planner?.destroy();hardware=null;planner=null;});
  $("tab-templates").onclick=()=>{tab="templates";renderDialog();};
  $("tab-instruction").onclick=()=>{tab="instruction";renderDialog();};
  $("stage-enabled").onchange=e=>{draft.enabled=e.target.checked;};
  $("stage-apply").onclick=()=>attempt(async()=>{
    if(tab==="instruction"){tab="templates";renderDialog();return;}
    await api("stages/save",{expectedRevision:data.revision,stage:stage.id,...draft});
    const id=stage.id;await load();await onSaved(id,meta(id).selected.template);
    $("stage-dialog").close();
  });
  function refresh(){
    if(!data)return;
    if(lastTreatment!==treatment()||lastWriter!==writer()){lastTreatment=treatment();lastWriter=writer();overview();}
    if(prevLocale!==locale()){prevLocale=locale();overview();if($("stage-dialog").open)renderDialog();}
    if(lastState!==status()){lastState=status();showEvidence();languageControls();}
    graph?.refresh();
    musicGraph?.refresh();
  }
  return {load,refresh,request,script:()=>meta("script")?.selected.template,name:id=>loc(meta(id)?.name),open};
}

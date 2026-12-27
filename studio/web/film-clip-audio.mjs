import { element, button, field, options } from "./film-direction.mjs";

export function mountClipAudio({api,tr,mediaUrl,notice,refreshMedia,locked,updated}) {
  const host=document.getElementById("clip-audio-panel"), endpoint="stages/clip-audio";
  let state=null, job=null, poll=0, writing=false, language="auto", selectedEngine="", edited=false, editor=null, lastKey="";
  const call=(tail,payload)=>api(endpoint+tail,payload);
  const sec=v=>(v/1000).toFixed(3);
  async function load(){const first=!state;state=await call("");job=state.job;
    if(first)language=state.transcript?.language||document.getElementById("film-language").value||"auto";
    lastKey="";render();schedule();updated();}
  async function act(fn) {
    if(writing||locked()||job?.state==="running")return;
    writing=true;notice();
    try{await fn();await load();}catch(e){notice(e.message,true);}finally{writing=false;lastKey="";render();}
  }
  const mutate=(tail,body)=>call(tail,{expectedRevision:state.revision,...body});
  function schedule(){
    clearTimeout(poll);if(job?.state!=="running")return;
    poll=setTimeout(async()=>{try{
      job=(await call("/job")).job;
      if(job?.state==="running"){schedule();return;}
      edited=false;await load();if(job?.error)notice(job.error,true);
    }catch(e){notice(e.message,true);}},1000);
  }
  function number(id, val, max) {
    const n=element("input");if(id)n.id=id;n.type="number";n.min="0";n.step=".001";n.max=sec(max);n.value=sec(val);return n;
  }
  function filePicker(){
    const input=element("input");input.type="file";input.id="clip-upload";input.accept=".wav,.mp3,audio/wav,audio/mpeg";
    input.onchange=()=>{const file=input.files?.[0];if(!file)return;void act(async()=>{
      const res=await fetch("./api/project-assets?name="+encodeURIComponent(file.name),{method:"POST",headers:{"Content-Type":"application/octet-stream"},body:file});
      const r=await res.json();if(!res.ok)throw Error(r.error||tr("Import failed.","Імпорт не вдався."));
      await mutate("/select",{asset:{asset:r.asset.id,revision:r.asset.revision}});edited=false;await refreshMedia();
    });};return input;
  }
  function render() {
    if(!state)return;
    const key=JSON.stringify([state.revision,state.job?.id,job?.state,language,selectedEngine,writing,locked(),tr("en","uk")]);
    if(key===lastKey)return;lastKey=key;
    const current=state.selected, transcript=state.transcript, busy=writing||locked()||job?.state==="running";
    const assets=options([["",tr("Choose a project recording","Обери запис із проєкту")],...state.assets.map(a=>[a.id,a.name])],
      current?.asset.asset||"","clip-asset");
    const select=button(tr("Use recording","Використати запис"),()=>act(async()=>{
      const a=state.assets.find(v=>v.id===assets.value);if(!a)return;await mutate("/select",{asset:{asset:a.id,revision:a.revision}});edited=false;
    }),"clip-select");
    const inputs=element("div",null,"clip-tools");inputs.append(field(tr("Import WAV or MP3","Імпорт WAV або MP3"),filePicker()),
      field(tr("Project audio","Аудіо проєкту"),assets),select);
    host.replaceChildren(element("h3",tr("Master recording","Основний аудіозапис")),inputs);
    const status=element("p",job?.state==="running"?tr("Local recognition or installation is running…","Триває локальне розпізнавання або встановлення…"):job?.error||"");
    status.id="clip-status";status.setAttribute("role","status");
    if(!current){host.append(status);return;}
    const player=element("audio");player.id="clip-recording";player.controls=true;player.preload="metadata";
    const url=mediaUrl(current.url||state.assets.find(a=>a.id===current.asset.asset)?.url);
    if(url)player.src=url;
    const start=number("clip-start",current.startMs,current.durationMs), end=number("clip-end",current.endMs,current.durationMs);
    const range=element("div",null,"clip-tools"), play=button(tr("Play selection","Прослухати уривок"),async()=>{
      player.currentTime=Number(start.value);try{await player.play();}catch(e){notice(e.message,true);}
    },"clip-play");player.ontimeupdate=()=>{if(!player.paused && player.currentTime>=Number(end.value))player.pause();};
    range.append(field(tr("From (s)","Від (с)"),start),field(tr("To (s)","До (с)"),end),play,
      button(tr("Set range","Зберегти межі"),()=>act(async()=>{await mutate("/range",{startMs:Math.round(+start.value*1000),endMs:Math.round(+end.value*1000)});}),"clip-range"));
    const languageSource=document.getElementById("film-language");
    const languages=Array.from(languageSource?.options||[]).filter(o=>o.value!=="auto").map(o=>[o.value,o.text]);
    if(!languages.length)for(const code of [...(state.engine?.languages||[]),"ga"].filter(c=>c!=="auto")){
      const names=new Intl.DisplayNames([tr("en","uk")],{type:"language"});languages.push([code,names.of(code)]);
    }
    const lang=options([["auto",tr("Detect language","Визначити мову")],...languages],language,"clip-language");
    lang.onchange=()=>{language=lang.value;selectedEngine="";render();};
    const engines=(state.engines||[state.engine,state.malteseEngine,state.irishEngine]).filter(e=>e &&
      (e.languages?.includes(language)||e.defaultFor?.includes(language)||(language==="auto"&&e===state.engine)));
    const recommended=engines.find(e=>e.defaultFor?.includes(language))||engines[0]||state.engine;
    const engine=engines.find(e=>e.id===selectedEngine)||recommended;
    const picker=options(engines.map(e=>[e.id,e.name+(e.id===recommended.id?tr(" · recommended"," · рекомендовано"):"")]),
                         engine.id,"clip-asr-engine");
    picker.onchange=()=>{selectedEngine=picker.value;render();};
    const transcribe=button(tr("Transcribe locally","Розпізнати локально"),()=>act(async()=>{
      const result=await mutate("/transcribe",{language,engine:engine.id});job=result.job;edited=false;
    }),"clip-transcribe");transcribe.disabled=!engine?.installed||busy;
    const tools=element("div",null,"clip-tools");tools.append(field(tr("Recording language","Мова запису"),lang),
      field(tr("Recognition engine","Рушій розпізнавання"),picker),transcribe);
    if(!engine?.installed && engine)tools.append(button(tr("Install ","Встановити ")+engine.name+" · "+Math.ceil(engine.downloadBytes/1000000)+" MB",()=>act(async()=>{
      job=(await call("/install",{engine:engine.id,consent:true,manifestSha256:engine.manifestSha256})).job;
    }),"clip-install"));
    host.append(player,range,element("p",sec(current.endMs-current.startMs)+" s · "+(engine?.name||"")+" · CPU","field-help"),tools,status);
    if(!edited||!editor)editor={segments:structuredClone(transcript?.segments||[]),outcome:transcript?.outcome||"speech"};
    const details=element("details");details.id="clip-lyrics";details.open=true;
    details.append(element("summary",tr("Timed lyrics and dialogue","Текст і таймкоди запису")),
      element("p",tr("Times are measured from the start of the original recording.","Час відраховується від початку оригінального запису."),"field-help"));
    const outcome=options([["speech",tr("Vocals or dialogue","Вокал або репліки")],["instrumental",tr("Instrumental","Інструментал")],
      ["no-speech",tr("No speech detected","Мовлення не виявлено")]],editor.outcome,"clip-outcome");
    outcome.onchange=()=>{edited=true;editor.outcome=outcome.value;list();};details.append(field(tr("Content","Вміст"),outcome));
    const rows=element("div");details.append(rows);
    function list(){rows.replaceChildren();if(editor.outcome!=="speech")return;
      editor.segments.forEach((cue,index)=>{
        const row=element("div",null,"beat-row"), a=number("",cue.startMs,current.durationMs),b=number("",cue.endMs,current.durationMs),line=element("textarea");
        line.rows=2;line.value=cue.text;line.maxLength=500;
        a.oninput=()=>{edited=true;cue.startMs=Math.round(+a.value*1000);};b.oninput=()=>{edited=true;cue.endMs=Math.round(+b.value*1000);};
        line.oninput=()=>{edited=true;cue.text=line.value;};
        row.append(field(tr("Start (s)","Початок (с)"),a),field(tr("End (s)","Кінець (с)"),b),field(tr("Line","Рядок"),line),
          button(tr("Remove","Прибрати"),()=>{edited=true;editor.segments.splice(index,1);list();}));rows.append(row);
      });
      rows.append(button(tr("Add line","Додати рядок"),()=>{edited=true;const at=editor.segments.at(-1)?.endMs??current.startMs;
        editor.segments.push({startMs:at,endMs:Math.min(current.endMs,at+1000),text:""});list();},"clip-add-line"));
    }
    list();details.append(button(tr("Save timed text","Зберегти текст і таймкоди"),()=>act(async()=>{
      await mutate("/lyrics",{outcome:editor.outcome,language:language==="auto"?(transcript?.language||"auto"):language,
                              segments:editor.outcome==="speech"?editor.segments:[]});edited=false;
    }),"clip-save-lyrics"));host.append(details);
    if(busy)host.querySelectorAll("select,input,button,textarea").forEach(e=>e.disabled=true);
  }
  return {load,render,selected:()=>state?.selected,revision:()=>state?.selected?state.revision:null,duration:()=>state?.selected?state.selected.endMs-state.selected.startMs:0};
}

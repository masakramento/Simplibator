import {createLocalizer,initializeLanguage} from "./projects-i18n.mjs";
import {node,api,labelled} from "./workflow-controls.mjs";
import {tools,channel,blank,events,clamp,endOf,lastBeat,validate,changeTempo,removeRange,replace,portion,clip} from "./sequence-edit.mjs";
import {encodeWav,readMidi,writeMidi,render,mixWav} from "./sequence-engine.mjs";
import {grid,moveHead} from "./sequence-grid.mjs";

const locale=createLocalizer(),t=(en,uk)=>locale.locale==="uk"?uk:en;
const $=id=>document.getElementById(id);
const projectId=location.pathname.match(/^\/p\/([a-f0-9]{32})\//)?.[1]||"legacy";
const call=(action,args={})=>api("./api/sequence",{projectId,action,...args});
const instruments=()=>[t("Piano","Фортепіано"),t("Bass","Бас"),t("Lead","Соло"),t("Pad","Пед"),t("Drums","Ударні"),t("Audio","Аудіо")];
const nameOf=id=>instruments()[tools.indexOf(id)];
const state={song:null,index:0,selected:-1,cursor:0,left:0,right:16,scale:36,step:.25,buffers:new Map()};
let revision=0,dirty=false,history=[],future=[],versions=[],busy=false,player,ctx,loop=false;
let keyName="C major",prompt="",engine="codex",mode="track",focus="piano",cap={},projectName="",duration=1;
const track=()=>state.song.tracks[state.index],items=()=>events(track());
const context=()=>ctx??=new AudioContext({sampleRate:44100});
const clock=()=>Math.floor(state.cursor/4+1)+"."+((state.cursor%4)+1).toFixed(2);
const status=(text="",error=false)=>{$("status").classList.toggle("error",error);$("status").textContent=text;};
const unsaved=()=>t("Unsaved changes","Є незбережені зміни");
function fail(e){
  const messages={
    capacity:t("Limit of 32 tracks, 1,024 beats or 20,000 notes. Check the end of the song.","До 32 доріжок, 1024 долей і 20 000 нот. Перевір кінець треку."),
    long:t("WAV and loop playback support up to 10 minutes.","WAV і циклічне відтворення підтримують до 10 хвилин."),
    source:t("The cut exceeds the source audio.","Фрагмент виходить за межі запису."),
    revision_conflict:t("Another tab saved a version. Export your work before reloading.","Інша вкладка зберегла версію. Експортуй свою роботу перед оновленням."),
    sequence_invalid:t("Check the track names and timings.","Перевір назви й таймінги доріжок."),
    generation:t("No confirmed result. No automatic retry. Check the engine before a new request.","Результат не підтверджено. Автоповтору немає. Перевір рушій перед новим запитом."),
    file:t("Check the MIDI or audio format, length and size.","Перевір формат MIDI чи аудіо, довжину й розмір файлу."),
    empty:t("Add notes or clips first.","Спочатку додай ноти або аудіо."),
  };
  status(messages[e.message]||t("Action failed. Check project, file and local tools.","Дія не вдалася. Перевір проєкт, файл і локальні програми."),true);
}
function btn(label,fn,active=false){
  const b=node("button",label,active?"on":"");
  b.onclick=e=>{if(!busy)fn(e);};return b;
}
function options(pairs,value,fn){
  const select=node("select");
  for(const [id,title] of pairs)select.add(new Option(title,String(id)));
  select.value=String(value);select.onchange=()=>fn(select.value);return select;
}
function number(label,value,min,max,fn,step=1){
  const field=node("input");
  Object.assign(field,{type:"number",min,max,step,value:+value.toFixed(5)});
  field.onchange=()=>{
    if(!field.checkValidity()||field.value===""){field.value=value;return;}
    fn(field.valueAsNumber);
  };
  return labelled(label,field);
}
function row(...children){const d=node("div","","group");d.append(...children);return d;}
function stop(){
  if(player){player.stop();cancelAnimationFrame(player.frame);player=null;}
  if($("play"))$("play").textContent=t("▶ Play","▶ Пуск");
}
function tick(){
  moveHead(state.cursor,state.scale);
  if($("clock"))$("clock").textContent=clock();
}
async function play(){
  if(busy)return;
  if(player){stop();return;}
  try{
    await context().resume();
    if(player||busy)return;
    const {song,buffers,left,right}=state;
    const start=loop?left:state.cursor>=song.beats?0:state.cursor,end=loop?right:song.beats;
    let origin;
    if(loop){
      const samples=Math.round((end-start)*60/song.bpm*44100);
      if(samples>600*44100)throw Error("long");
      const offline=new OfflineAudioContext(2,Math.max(1,samples),44100);
      render(offline,song,buffers,start,end);
      const pending={stop:()=>{}};
      player=pending;
      const buffer=await offline.startRendering();
      if(player!==pending)return;
      const source=ctx.createBufferSource();
      source.buffer=buffer;source.loop=true;source.connect(ctx.destination);
      origin=ctx.currentTime;source.start(origin);
      player={stop:()=>{source.stop();source.disconnect();}};
    }else{
      player={stop:render(ctx,song,buffers,start,end)};
      origin=player.stop.origin;
    }
    $("play").textContent=t("Ⅱ Pause","Ⅱ Пауза");
    function step(){
      const elapsed=(ctx.currentTime-origin)*song.bpm/60;
      state.cursor=loop?start+(elapsed%(end-start)):Math.min(end,start+elapsed);tick();
      if(state.cursor>=end){
        stop();state.cursor=0;tick();return;
      }
      player.frame=requestAnimationFrame(step);
    }
    step();
  }catch(e){stop();fail(e);}
}
function seek(beat){stop();state.cursor=beat;tick();}
function range(a,b){if(b<=a)return draw();state.left=a;state.right=b;seek(a);draw();}
function trigger(pitch){
  const tr=channel(track().instrument,"Preview");
  tr.notes=[{at:0,pitch,duration:.6,velocity:85}];
  void context().resume().then(()=>render(ctx,{bpm:120,beats:4,tracks:[tr]},new Map(),0,1));
}
function snapshot(){return {song:structuredClone(state.song),index:state.index,selected:state.selected};}
function trim(stack){if(stack.length>40)stack.shift();}
function edit(fn,center=false){
  stop();
  const before=snapshot();
  try{
    fn();
    validate(state.song,state.buffers);
    history.push(before);trim(history);future=[];dirty=true;status(unsaved());draw(center);return true;
  }catch(e){Object.assign(state,before);fail(e);draw();return false;}
}
function undo(redo=false){
  const src=redo?future:history,dest=redo?history:future;
  if(!src.length)return;
  stop();dest.push(snapshot());trim(dest);Object.assign(state,src.pop());dirty=true;status(unsaved());draw(true);
}
function select(i){
  stop();state.index=i;state.selected=-1;
  focus=track().instrument==="audio"?"piano":track().instrument;
  if(mode==="part")engine=track().instrument==="audio"?"ace":"codex";
  draw(true);
}
function addNote(pitch,at){
  edit(()=>{items().push({pitch,at,duration:Math.min(duration,state.song.beats-at),velocity:96});state.selected=items().length-1;});
  trigger(pitch);
}
function drag(i,value){
  state.selected=i;
  if(JSON.stringify(value)===JSON.stringify(items()[i]))draw();
  else edit(()=>{items()[i]=value;});
  if(!value.file)trigger(value.pitch);
}
function remove(i=state.selected){
  if(i>=0)edit(()=>{items().splice(i,1);state.selected=-1;});
}
function duplicate(){
  const ev=items()[state.selected];
  if(!ev)return;
  edit(()=>{
    const next={...ev,at:endOf(ev)};
    items().push(next);state.selected=items().length-1;
    state.song.beats=Math.max(state.song.beats,4*Math.ceil(endOf(next)/4));
  });
}
function split(){
  const i=state.selected,event=items()[i],at=state.cursor;
  if(!event||at<=event.at||at>=endOf(event))return status(t("Place the playhead inside the selection.","Постав курсор усередині фрагмента."),true);
  edit(()=>{items().splice(i,1,portion(event,0,at,state.song.bpm),portion(event,at,Infinity,state.song.bpm));state.selected++;});
}
async function run(fn){
  if(busy)return;
  stop();busy=true;
  const containers=[document.querySelector("header"),$("workspace"),$("transport")];
  containers.forEach(c=>c.inert=true);
  try{await fn();}catch(e){fail(e);}finally{busy=false;containers.forEach(c=>c.inert=false);}
}
async function loadFiles(song){
  for(const tr of song.tracks)for(const ev of tr.clips){
    if(state.buffers.has(ev.file))continue;
    const res=await fetch("./api/sequence/audio/"+encodeURIComponent(ev.file),{mode:"same-origin",redirect:"error"});
    if(!res.ok)throw Error("file");
    const buffer=await context().decodeAudioData(await res.arrayBuffer());
    state.buffers.set(ev.file,buffer);
  }
}
async function save(){
  validate(state.song,state.buffers);
  const out=await call("save",{song:state.song,expectedRevision:revision});
  revision=out.revision;dirty=false;
  versions.unshift({revision,created:new Date().toISOString()});
  status(t("Saved locally","Збережено на ПК")+" · v"+revision);draw();
}
async function restore(id){
  if(!id)return;
  const {song}=await call("load",{revision:Number(id)});
  await loadFiles(song);
  if(!state.song){
    state.song=song;dirty=true;draw(true);status(unsaved());cap=await call("capabilities");compose();
  }else edit(()=>{state.song=song;state.index=0;state.selected=-1;},true);
}
function download(file,ext){
  const url=URL.createObjectURL(file);
  const link=node("a");link.download=state.song.name.replace(/[^\p{L}\p{N} -]/gu,"_")+ext;
  link.href=url;link.click();setTimeout(()=>URL.revokeObjectURL(url),60000);
}
async function bounce(midi,solo=false){
  const song=structuredClone(state.song);
  if(solo){song.tracks=[{...song.tracks[state.index],mute:false,solo:false}];song.name=track().name;}
  if(!song.tracks.some(tr=>tr.notes.length||(!midi&&tr.clips.length)))throw Error("empty");
  if(!midi&&song.beats*60/song.bpm>600)throw Error("long");
  status(t("Exporting…","Експорт…"));
  const file=midi?new Blob([writeMidi(song)],{type:"audio/midi"}):await mixWav(song,state.buffers,0,song.beats);
  download(file,(solo?"-"+song.name.replace(/[^\p{L}\p{N} -]/gu,"_"):"")+(midi?".mid":".wav"));
  status(t("Export ready","Експорт готовий"));
}
function append(tracks){
  const all=state.song.tracks;
  if(all.length===1 && !events(all[0]).length)all.pop();
  state.index=all.length;state.selected=-1;all.push(...tracks);
}
async function ingest(file){
  if(!file || file.size>128*1024*1024)throw Error("file");
  const content=await file.arrayBuffer();
  if(/\.midi?$/i.test(file.name)){
    const midi=readMidi(content);
    edit(()=>{
      if(!state.song.tracks.some(tr=>events(tr).length)){
        state.song.bpm=midi.bpm;state.song.beats=midi.beats;
      }
      append(midi.tracks);
      state.song.beats=Math.max(state.song.beats,midi.beats);
    },true);return;
  }
  const audio=await context().decodeAudioData(content);
  const length=audio.duration*state.song.bpm/60;
  if(state.cursor+length>1024 || state.song.tracks.length>=32)throw Error("capacity");
  const result=await fetch("./api/sequence/import",{method:"POST",body:encodeWav(audio),mode:"same-origin",referrerPolicy:"same-origin",
    headers:{"Content-Type":"audio/wav","X-Project-Id":projectId},redirect:"error"});
  if(!result.ok)throw Error("file");
  const {file:key}=await result.json();
  state.buffers.set(key,audio);
  edit(()=>{
    const tr=channel("audio",file.name.slice(0,80).trim()||nameOf("audio"));
    tr.clips.push(clip(key,state.cursor,length));append([tr]);
    state.song.beats=Math.max(state.song.beats,4*Math.ceil((state.cursor+length)/4));
  },true);
}
function compose(){
  const whole=mode==="track",midi=engine==="codex";
  const {song,left,right}=state;
  const beats=whole?song.beats:+(right-left).toFixed(6);
  const target=whole||track().instrument==="audio"?focus:track().instrument;
  const box=$("compose"),desc=node("textarea");
  desc.rows=4;desc.maxLength=760;desc.value=prompt;
  desc.placeholder=t("Broken piano chords, warm bass, sparse drums…","Перебір на піаніно, теплий бас, рідкі ударні…");
  const source=options([["codex","ChatGPT · MIDI"],["ace","ACE-Step · "+t("Audio","Аудіо")]],engine,value=>{engine=value;compose();});
  const scope=options([["track",t("Entire arrangement","Увесь трек")],["part",t("Selected beats on this track","Вибрані долі доріжки")]],mode,value=>{
    mode=value;
    if(mode==="part")engine=track().instrument==="audio"?"ace":"codex";
    compose();
  });
  const patch=options(tools.slice(0,5).map(id=>[id,nameOf(id)]),target,id=>{focus=id;compose();});
  patch.disabled=!whole&&track().instrument!=="audio";
  const summary=beats+" "+t("beats","долей")+" · "+song.bpm+" BPM · "+(beats*60/song.bpm).toFixed(1)+" "+t("sec","с");
  let reason="";
  if(!cap[engine])reason=midi?t("Install Codex and sign in to ChatGPT.","Встанови Codex і ввійди в ChatGPT."):
    t("Start local ComfyUI with ACE-Step and FFmpeg.","Запусти локальний ComfyUI з ACE-Step та FFmpeg.");
  else if(!whole&&(midi===(track().instrument==="audio")))reason=t("Select the matching MIDI or audio track.","Вибери відповідну MIDI- або аудіодоріжку.");
  else if(beats>256||!Number.isInteger(beats)||beats<1)reason=t("Choose 1–256 whole beats.","Вибери від 1 до 256 цілих долей.");
  else if(!Number.isInteger(song.bpm)||(!midi&&(song.bpm<80||song.bpm>168)))reason=midi?t("Choose an integer BPM.","Вкажи цілий темп."):t("ACE-Step needs 80–168 BPM.","ACE-Step потребує 80–168 BPM.");
  const disclosure=midi?t("Send the prompt, tempo, length, mode and instrument to ChatGPT via Codex. No media or project files.",
    "У ChatGPT через Codex підуть опис, темп, довжина, режим та інструмент. Файли проєкту залишаться на ПК."):
    t("Local synthesis from text. The new take is not conditioned on the old audio.",
      "Локальний синтез за описом. Попередній звук не подається в модель.");
  const go=btn(whole?t("Compose a track","Створити трек"):t("Replace selection","Замінити фрагмент"),()=>{
    const action=whole?t("Save a version and replace all tracks?","Зберегти версію та замінити всі доріжки?"):
      t("Replace selected beats on","Замінити вибрані долі на доріжці")+" «"+track().name+"» ["+left+" – "+right+")?";
    if(!confirm([action,disclosure,summary+" · "+keyName+" · "+nameOf(target),prompt].join("\n\n")))return;
    void run(async()=>{
      if(dirty||!revision)await save();
      status(t("Composing one take. Keep Studio open…","Створюю один дубль. Залиш Studio відкритою…"));
      let output;
      try{
        output=await call("generate",{mode,engine,approved:true,requestId:crypto.randomUUID(),beats,bpm:song.bpm,prompt:"Key "+keyName+". "+prompt.trim(),instrument:target});
        if(output.file)await loadFiles({tracks:[{clips:[output]}]});
      }catch{throw Error("generation");}
      const applied=edit(()=>{
        replace(song,state.index,whole?0:left,whole?song.beats:right,output,whole,state.buffers.get(output.file)?.duration);
        if(whole)state.index=0;
        state.selected=-1;state.cursor=whole?0:left;
      },true);
      if(applied)await save();
    });
  },true);
  desc.oninput=()=>{prompt=desc.value;go.disabled=!!reason||!prompt.trim();};
  desc.oninput();
  box.replaceChildren(node("h2",t("Composer","Композитор")),source,scope,
    labelled(t("Main instrument","Основний інструмент"),patch),
    labelled(t("Key","Тональність"),options(["C","C#","D","Eb","E","F","F#","G","Ab","A","Bb","B"].flatMap(n=>
      [[n+" major",n+t(" major"," мажор")],[n+" minor",n+t(" minor"," мінор")]]),keyName,v=>{keyName=v;compose();})),
    desc,node("small",summary+" · "+keyName),
    node("small",reason||disclosure),go);
  if(!cap[engine])box.append(btn(t("Check again","Перевірити ще раз"),()=>run(async()=>{cap=await call("capabilities");compose();})));
}
function mixer(){
  const tr=track(),label=node("input");
  label.value=tr.name;label.maxLength=80;
  label.onchange=()=>edit(()=>{tr.name=label.value.trim()||tr.name;});
  const instrument=options(tools.slice(0,5).map(id=>[id,nameOf(id)]),tr.instrument,id=>edit(()=>{tr.instrument=id;focus=id;},true));
  const patch=tr.instrument==="audio"?node("small",nameOf("audio")):instrument;
  function slider(key,text,min){
    const f=node("input"),out=node("span");
    Object.assign(f,{type:"range",min,max:min===0?2:1,step:.01,value:tr[key]});
    f.oninput=()=>out.textContent=text+" · "+Math.round(f.value*100)+"%";f.oninput();
    f.onchange=()=>edit(()=>{tr[key]=f.valueAsNumber;});
    const line=node("label");line.append(out,f);return line;
  }
  const del=btn(t("Delete track","Видалити доріжку"),()=>{
    if(!confirm(t("Remove this track?","Видалити доріжку?")))return;
    edit(()=>{state.song.tracks.splice(state.index,1);state.index=0;state.selected=-1;},true);
  });
  del.disabled=state.song.tracks.length===1;
  $("mix").replaceChildren(node("h2",t("Channel","Канал")+" "+(state.index+1)),label,patch,
    slider("volume",t("Volume","Гучність"),0),slider("pan",t("Pan","Панорама"),-1),
    btn(t("Export this track · WAV","Ця доріжка · WAV"),()=>run(()=>bounce(false,true))),del);
}
function inspector(){
  const el=$("inspector"),ev=items()[state.selected];
  el.replaceChildren();
  if(!ev){
    el.append(node("small",track().instrument==="audio"?
      t("Select a waveform to trim, split, move or adjust fades.","Вибери хвилю, щоб обрізати, розрізати, перемістити чи змінити згасання."):
      t("Click to draw. Drag notes or their right edges. Right-click removes a note.","Натисни, щоб додати ноту. Тягни її або правий край. Права кнопка видаляє ноту.")));return;
  }
  function prop(title,id,a,b,quant="any"){
    el.append(number(title,ev[id],a,b,v=>edit(()=>{
      ev[id]=v;
      if(id==="duration"&&ev.file){ev.fadeIn=Math.min(v,ev.fadeIn);ev.fadeOut=Math.min(v,ev.fadeOut);}
    }),quant));
  }
  prop(t("Start","Старт"),"at",0,state.song.beats);
  prop(t("Length","Довжина"),"duration",.00001,state.song.beats);
  if(ev.file){
    prop(t("Trim in, s","Відступ, с"),"offset",0,state.buffers.get(ev.file).duration);
    prop(t("Gain","Рівень"),"gain",0,2);
    prop(t("Fade in","Наростання"),"fadeIn",0,ev.duration);
    prop(t("Fade out","Згасання"),"fadeOut",0,ev.duration);
  }else{
    prop(t("Pitch","Нота"),"pitch",0,127,1);
    prop(t("Velocity","Атака"),"velocity",1,127,1);
  }
  el.append(btn(t("Split","Розрізати"),split),btn(t("Duplicate","Копія"),duplicate),btn(t("Delete","Видалити"),()=>remove()));
}
function draw(center=false){
  if(!state.song)return;
  const {song}=state;
  state.left=Math.min(state.left,song.beats-1);
  state.right=clamp(state.right,state.left+.001,song.beats);
  state.cursor=Math.min(state.cursor,song.beats);
  $("library").href="/workflows.html?project="+projectId;
  $("library").textContent="‹ "+projectName;
  $("title").value=song.name;$("title").title=t("Song name","Назва композиції");
  $("save").textContent=(dirty?"● ":"")+t("Save version","Зберегти версію");
  $("versions").replaceChildren(new Option(t("History","Версії")+" · "+revision,""));
  for(const entry of versions)$("versions").add(new Option("v"+entry.revision+" · "+new Date(entry.created).toLocaleString(locale.locale),String(entry.revision)));
  const playBtn=btn(player?t("Ⅱ Pause","Ⅱ Пауза"):t("▶ Play","▶ Пуск"),play,true);
  playBtn.id="play";const pos=node("span",clock());pos.id="clock";
  const back=btn("↶",()=>undo()),forward=btn("↷",()=>undo(true));
  back.title=t("Undo","Скасувати");forward.title=t("Redo","Повторити");
  back.disabled=!history.length;forward.disabled=!future.length;
  $("transport").replaceChildren(btn("■",()=>seek(0)),playBtn,btn(t("↻ Loop","↻ Цикл"),()=>{stop();loop=!loop;draw();},loop),pos,
    number("BPM",song.bpm,40,240,v=>edit(()=>changeTempo(song,v))),
    number(t("Beats · 4/4","Долі · 4/4"),song.beats,4,1024,v=>edit(()=>{if(v<lastBeat(song))throw Error("capacity");song.beats=v;})),
    back,forward,btn(t("Import MIDI / audio","Імпорт MIDI / аудіо"),()=>$("upload").click()),
    btn("↓ MIDI",()=>run(()=>bounce(true))),btn("↓ WAV",()=>run(()=>bounce(false))));
  const picker=options(tools.map(id=>[id,nameOf(id)]),"piano",()=>{});
  $("tools").replaceChildren(node("h2",t("Arrangement","Аранжування")+" · "+song.tracks.length),picker,
    btn(t("+ Track","+ Доріжка"),()=>edit(()=>{
      const tr=channel(picker.value,nameOf(picker.value));song.tracks.push(tr);state.index=song.tracks.length-1;state.selected=-1;
    },true)),
    number(t("From","Від"),state.left,0,song.beats,a=>range(a,state.right),"any"),
    number(t("To","До"),state.right,0,song.beats,b=>range(state.left,b),"any"),
    btn("−",()=>{state.scale=Math.max(8,state.scale-8);draw();}),btn("+",()=>{state.scale=Math.min(96,state.scale+8);draw();}));
  const units=[[.125,"1/32"],[.25,"1/16"],[.5,"1/8"],[1,"1/4"],[2,"1/2"],[4,"1"]];
  $("editing").replaceChildren(node("h2",track().name+" · "+(track().instrument==="audio"?t("Waveform","Хвиля"):t("Piano roll","Ноти"))),
    labelled(t("Snap","Сітка"),options(units,state.step,v=>{state.step=+v;draw();})));
  if(track().instrument!=="audio")$("editing").append(labelled(t("Note","Нота"),options(units,duration,v=>{duration=+v;})));
  $("editing").append(btn(t("Clear range","Очистити діапазон"),()=>edit(()=>{removeRange(track(),state.left,state.right,song.bpm);state.selected=-1;})));
  grid(state,{t,select,trigger,addNote,drag,edit,remove,btn,seek,range},center);inspector();compose();mixer();
  $("hint").textContent=t("Space · play / pause    |    Drag on the ruler to select beats. Positions start at 0.","Пробіл · пуск / пауза    |    Проведи по шкалі, щоб вибрати долі. Позиції від 0.");
}
$("save").onclick=()=>run(save);
$("versions").onchange=e=>run(()=>restore(e.target.value));
$("title").onchange=e=>edit(()=>{state.song.name=e.target.value.trim()||state.song.name;});
$("upload").onchange=e=>{
  const file=e.target.files[0];e.target.value="";
  if(file)void run(()=>ingest(file));
};
document.addEventListener("keydown",e=>{
  if(busy||!state.song||/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)||e.repeat)return;
  if(e.code==="Space"){e.preventDefault();void play();}
  if(e.key==="Delete")remove();
  if(e.ctrlKey||e.metaKey){
    const fn={KeyZ:()=>undo(e.shiftKey),KeyY:()=>undo(true),KeyS:()=>run(save),KeyD:duplicate}[e.code];
    if(fn){e.preventDefault();fn();}
  }
});
window.addEventListener("beforeunload",e=>{if(dirty||busy){e.preventDefault();e.returnValue="";}});
initializeLanguage(locale,()=>draw());
void run(async()=>{
  const [meta,labels]=await Promise.all([call("history"),api("/api/projects")]);
  projectName=projectId==="legacy"?t("Music","Музика"):labels.projects.find(p=>p.id===projectId)?.name||"Studio";
  versions=meta.revisions;revision=versions[0]?.revision||0;
  let song;
  try{
    const data=await call("load",{revision});
    song=data.song||blank(t("Untitled","Без назви"));
    if(!song.tracks.length)song.tracks.push(channel("piano",nameOf("piano")));
    await loadFiles(song);
  }catch{
    $("versions").replaceChildren(new Option(t("Recover version","Відновити версію"),""));
    for(const entry of versions)$("versions").add(new Option("v"+entry.revision,String(entry.revision)));
    status(t("Cannot load this version. Choose a previous version.","Не вдалося завантажити цю версію. Вибери попередню."),true);
    return;
  }
  state.song=song;state.right=Math.min(16,song.beats);
  draw(true);status(t("Local project","Локальний проєкт"));
  cap=await call("capabilities");compose();
});

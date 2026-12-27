import {clamp,events,endOf} from "./sequence-edit.mjs";

const palette=["#84dfca","#c1a6ff","#8ebdff","#f2aa80","#f4cd76","#f59fbc"];
const key=17;
const pitchName=n=>["C","C♯","D","D♯","E","F","F♯","G","G♯","A","A♯","B"][n%12]+(Math.floor(n/12)-1);
const $=id=>document.getElementById(id);
function add(host,css,text=""){
  const node=document.createElement("div");
  node.className=css;node.textContent=text;host.append(node);return node;
}
function position(node,at,duration,scale) {
  node.style.left=at*scale+"px";node.style.width=Math.max(2,duration*scale-1)+"px";
}
const caches=new WeakMap();
function wave(node,buffer,item,bpm,scale){
  if(!buffer)return;
  const canvas=document.createElement("canvas");
  const w=canvas.width=clamp(Math.round(item.duration*scale),8,4096);
  canvas.height=104;
  const ctx=canvas.getContext("2d");
  let cache=caches.get(buffer);
  if(!cache){cache=new Map();caches.set(buffer,cache);}
  const id=[w,item.offset,item.duration,bpm,item.gain,item.fadeIn,item.fadeOut].join("/");
  if(!cache.has(id)){
    const source=buffer.getChannelData(0),start=Math.floor(item.offset*buffer.sampleRate);
    const stride=item.duration*60/bpm*buffer.sampleRate/w,peaks=new Float32Array(w);
    for(let i=0;i<w;i++){
      const lo=start+Math.floor(stride*i),hi=Math.min(source.length,start+Math.ceil(stride*(i+1)));
      let peak=0;
      for(let j=lo;j<hi;j+=Math.max(1,Math.floor(stride/150)))peak=Math.max(peak,Math.abs(source[j]));
      const at=item.duration*i/w;
      peaks[i]=peak*item.gain*Math.min(1,item.fadeIn?at/item.fadeIn:1,item.fadeOut?(item.duration-at)/item.fadeOut:1);
    }
    if(cache.size>=64)cache.clear();
    cache.set(id,peaks);
  }
  ctx.fillStyle=getComputedStyle(node).getPropertyValue("--tone").trim()||"#8dedd4";
  cache.get(id).forEach((value,i)=>ctx.fillRect(i,52-50*value,1,1+100*value));
  node.append(canvas);
}
function scrollPair(){
  for(const [a,b] of [["overview","detail"],["detail","overview"]]){
    $(a).onscroll=()=>{if($(b).scrollLeft!==$(a).scrollLeft)$(b).scrollLeft=$(a).scrollLeft;};
  }
}
scrollPair();
export function moveHead(beat,scale){
  for(const node of document.querySelectorAll(".needle"))node.style.left=beat*scale+"px";
}
export function grid(state,actions,center=false){
  const {song,index,selected,scale,step,cursor,left,right,buffers}=state;
  const {t,select,trigger,addNote,drag,edit,remove,btn,seek,range}=actions;
  const total=song.beats,track=song.tracks[index],audio=track.instrument==="audio";
  const x=$("overview").scrollLeft,y=$("detail").scrollTop,v=$("overview").scrollTop;
  const laneWidth=scale*total;
  document.documentElement.style.setProperty("--beat",scale+"px");
  document.documentElement.style.setProperty("--width",laneWidth+"px");
  const snap=n=>Math.round(n/step)*step;
  const where=(el,e)=>clamp(snap((e.clientX-el.getBoundingClientRect().left)/scale),0,total);
  function time(host){
    host.replaceChildren();
    const row=add(host,"row time");
    add(row,"head",t("BAR  /  BEAT","ТАКТ  /  ДОЛЯ"));
    const ruler=add(row,"ruler");
    for(let i=0;i<total;i+=4){
      const label=document.createElement("span");label.style.left=i*scale+"px";label.textContent=i/4+1;ruler.append(label);
    }
    ruler.onpointerdown=e=>{
      if(e.button)return;
      const start=where(ruler,e);
      ruler.setPointerCapture(e.pointerId);
      ruler.onpointerup=ev=>{
        ruler.onpointerup=null;
        const end=where(ruler,ev);
        if(start===end)seek(start);else range(Math.min(start,end),Math.max(start,end));
      };
    };
    return ruler;
  }
  function mark(lane){
    position(add(lane,"band"),left,right-left,scale);
    add(lane,"needle").style.left=cursor*scale+"px";
  }
  const rows=$("rows"),roll=$("roll");
  mark(time(rows));
  for(const [i,tr] of song.tracks.entries()){
    const row=add(rows,"row"+(index===i?" active":""));row.style.setProperty("--tone",palette[i%6]);
    const head=add(row,"head"),title=document.createElement("strong");
    title.textContent=tr.name;title.title=tr.name;head.append(title);head.onclick=()=>select(i);
    for(const [name,field,desc] of [["M","mute",t("Mute","Вимкнути звук")],["S","solo",t("Solo","Соло")]]){
      const b=btn(name,ev=>{ev.stopPropagation();edit(()=>{tr[field]=!tr[field];});},tr[field]);
      b.title=desc;b.setAttribute("aria-label",desc+" · "+tr.name);head.append(b);
    }
    const lane=add(row,"lane");mark(lane);
    lane.onclick=e=>{const at=where(lane,e);select(i);seek(at);};
    for(const event of events(tr)){
      const note=add(lane,event.file?"wave":"tone");
      position(note,event.at,event.duration,scale);
      if(event.file)wave(note,buffers.get(event.file),event,song.bpm,scale);
      else {note.style.top=clamp(50-(event.pitch-24)*.46,2,55)+"px";note.style.height="3px";}
    }
  }
  mark(time(roll));
  const editor=add(roll,"row edit");editor.style.setProperty("--tone",palette[index%6]);
  const names=add(editor,audio?"head":"head keynames"),lane=add(editor,audio?"audio":"keys");
  if(audio)names.textContent=t("Source audio","Вихідний звук");
  else for(let i=127;i>=0;i--){
    const dark=[1,3,6,8,10].includes(i%12),drum={36:"Kick",38:"Snare",42:"HH",46:"Open",49:"Crash"};
    const label=add(names,dark?"dark":"",((track.instrument==="drums"&&drum[i])||"")+"  "+pitchName(i));
    label.onclick=()=>trigger(i);
    if(dark)add(lane,"black").style.top=(127-i)*key+"px";
  }
  mark(lane);
  lane.onpointerdown=e=>{
    if(e.button || e.target.closest(".tone,.wave"))return;
    const at=where(lane,e);
    if(audio||e.shiftKey){seek(at);return;}
    addNote(clamp(127-Math.floor((e.clientY-lane.getBoundingClientRect().top)/key),0,127),Math.min(total-step,at));
  };
  for(const [i,item] of events(track).entries()){
    const box=add(lane,(audio?"wave":"tone")+(selected===i?" selected":""));
    position(box,item.at,item.duration,scale);
    if(audio)wave(box,buffers.get(item.file),item,song.bpm,scale);
    else {box.style.top=(127-item.pitch)*key+1+"px";box.style.opacity=.52+.48*item.velocity/127;}
    add(box,"handle");
    box.oncontextmenu=e=>{e.preventDefault();remove(i);};
    box.onpointerdown=e=>{
      if(e.button)return;
      e.stopPropagation();box.setPointerCapture(e.pointerId);
      const resize=e.target.classList.contains("handle"),p={...item};
      box.onpointermove=ev=>{
        const diff=snap((ev.clientX-e.clientX)/scale);
        if(resize){
          const limit=audio?(buffers.get(item.file).duration-item.offset)*song.bpm/60:total;
          p.duration=Math.min(limit,clamp(item.duration+diff,step,total-item.at));
          if(audio){p.fadeIn=Math.min(item.fadeIn,p.duration/2);p.fadeOut=Math.min(item.fadeOut,p.duration/2);}
        }else{
          p.at=clamp(item.at+diff,0,total-item.duration);
          if(!audio)p.pitch=clamp(item.pitch-Math.round((ev.clientY-e.clientY)/key),0,127);
        }
        position(box,p.at,p.duration,scale);
        if(!audio)box.style.top=(127-p.pitch)*key+1+"px";
      };
      box.onpointercancel=()=>{box.onpointermove=null;drag(i,item);};
      box.onpointerup=()=>{box.onpointermove=null;drag(i,p);};
    };
  }
  $("overview").scrollLeft=$("detail").scrollLeft=x;
  $("overview").scrollTop=v;
  $("detail").scrollTop=center?(audio?0:(127-(track.notes[0]?.pitch??(track.instrument==="drums"?39:60)))*key-$("detail").clientHeight/2+32):y;
}

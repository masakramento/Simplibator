// A single project arrangement. All positions are beats except source offsets (seconds).
export const tools=["piano","bass","lead","pad","drums","audio"];
export const clamp=(n,min,max)=>Math.max(min,Math.min(max,n));
export const endOf=item=>item.at+item.duration;
export const events=track=>track.instrument==="audio"?track.clips:track.notes;
export function channel(instrument,name) {
  return {id:crypto.randomUUID(),instrument,name,volume:1,pan:0,mute:false,solo:false,notes:[],clips:[]};
}
export function blank(name) {
  return {name,bpm:120,beats:32,tracks:[]};
}
export const lastBeat=song=>Math.max(4,...song.tracks.map(t=>events(t).reduce((max,n)=>Math.max(max,endOf(n)),0)));
export function validate(song,buffers) {
  if(!song.tracks.length || song.tracks.length>32 || song.beats>1024 || lastBeat(song)>song.beats+1e-8 ||
     song.tracks.reduce((c,t)=>c+t.notes.length,0)>20000) throw Error("capacity");
  for(const t of song.tracks) for(const c of t.clips) {
    // Playback ends at the last available sample. Match the server's 5 ms tolerance.
    const available=buffers.get(c.file)?.duration;
    if(!Number.isFinite(available) || c.offset<0 || c.offset>=available || c.duration<=0 ||
       c.offset+c.duration*60/song.bpm>available+.005+1e-12)
      throw Error("source");
  }
}
// Slice a crossing note or clip instead of losing either side of the selection.
export function portion(item,left,right,bpm){
  const at=Math.max(item.at,left),end=Math.min(endOf(item),right);
  if(end-at<1e-8)return null;
  const piece={...item,at,duration:end-at};
  if(item.file){
    piece.offset+=(at-item.at)*60/bpm;
    piece.fadeIn=Math.min(piece.duration,Math.max(0,item.fadeIn-(at-item.at)));
    piece.fadeOut=Math.min(piece.duration,Math.max(0,item.fadeOut-(endOf(item)-end)));
  }
  return piece;
}
export function removeRange(track,a,b,bpm) {
  const prop=track.instrument==="audio"?"clips":"notes";
  track[prop]=track[prop].flatMap(item=>item.at>=b || endOf(item)<=a ? [item] :
    [portion(item,0,a,bpm),portion(item,b,Infinity,bpm)].filter(Boolean));
}
export function clip(file,at,duration){
  const fade=Math.min(.01,duration/2);
  return {file,at,duration,offset:0,gain:1,fadeIn:fade,fadeOut:fade};
}
export function changeTempo(song,bpm){
  // Audio plays at its native rate. Anchor starts to the grid and keep source duration.
  for(const t of song.tracks)for(const c of t.clips)
    for(const k of ["duration","fadeIn","fadeOut"])c[k]*=bpm/song.bpm;
  song.bpm=bpm;
  song.beats=Math.max(song.beats,Math.ceil(lastBeat(song)));
}
export function replace(song,index,start,finish,result,whole,seconds){
  const audio=Boolean(result.file),current=song.tracks[index],span=finish-start;
  if(!whole && audio!==(current.instrument==="audio"))throw Error("instrument");
  const parts=audio?[{instrument:"audio",name:"ACE-Step",clips:[clip(result.file,start,Math.min(seconds*song.bpm/60,span))]}]:
    result.tracks.map(row=>({...row,notes:row.notes.map(n=>portion(n,0,span,song.bpm))
      .filter(Boolean).map(n=>({...n,at:start+n.at}))}));
  if(!parts.length || (!whole && parts.length!==1))throw Error("instrument");
  if(whole)song.tracks=[];
  for(const part of parts) {
    const target=whole?channel(part.instrument,part.name.slice(0,80)):current;
    if(whole)song.tracks.push(target);
    else removeRange(target,start,finish,song.bpm);
    events(target).push(...(audio?part.clips:part.notes));
  }
}

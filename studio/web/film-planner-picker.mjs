export function mountPlannerPicker({host,api,locale,saved,openCloud}){
 let epoch=0;
 const tr=(en,uk)=>locale()==="uk"?uk:en;
 const node=(tag,txt)=>{const n=document.createElement(tag);if(txt!=null)n.textContent=txt;return n};
 async function refresh(){
  const id=++epoch;
  try{
   const data=await api("stages/story-models");if(id!==epoch)return;
   const el=node("div");el.className="stage-area";
   el.append(node("h3",tr("Language model for the script","Мовна модель для сценарію")));
   const active=data.script==="claude-api"?"Claude · API":data.script==="cog-api"?tr("Own API","Власний API"):data.script==="timed"?tr("Timed script","Готовий сценарій із таймкодами"):(data.selected?.name||data.default);
   el.append(node("p",tr("Current planner · ","Зараз вибрано · ")+active));
   const mode=node("select");mode.setAttribute("aria-label",tr("Where to run the language model","Де працює мовна модель"));
   mode.add(new Option(tr("Local · Ollama","Локальна · Ollama"),"local"));mode.add(new Option(tr("Cloud · commercial API","Хмара · комерційний API"),"cloud"));
   mode.add(new Option(tr("My worker · keyed API","Мій сервер · API із ключем"),"worker"));
   mode.value=data.script==="claude-api"?"cloud":data.script==="cog-api"?"worker":"local";
   const models=node("select");models.setAttribute("aria-label",tr("Installed local model","Встановлена локальна модель"));
   for(const row of data.local)models.add(new Option(row.name+" · "+row.quantization+" · "+(row.bytes/1073741824).toFixed(1)+" GiB",row.digest+"|"+row.name));
   const selected=data.local.find(r=>r.name===(data.selected?.name||data.default));if(selected)models.value=selected.digest+"|"+selected.name;
   const use=node("button");use.type="button";use.className="action action-secondary";
   const change=()=>{models.hidden=mode.value!=="local";use.disabled=mode.value==="local"&&!data.local.length;
    use.textContent=mode.value==="local"?tr("Use this local model","Використати цю локальну модель"):tr("Configure API and key…","Налаштувати API та ключ…");};
   mode.onchange=change;change();
   const msg=node("p","");msg.setAttribute("role","status");
   use.onclick=async()=>{if(mode.value!=="local"){openCloud(mode.value==="cloud"?"claude-api":"cog-api");return;}
    use.disabled=true;try{const row=data.local.find(v=>v.digest+"|"+v.name===models.value);
      await api("stages/story-models/select",{expectedRevision:data.revision,name:row.name,digest:row.digest});await saved();await refresh();}
    catch(e){msg.textContent=e.message;}finally{use.disabled=false;}};
   el.append(mode,models,use,msg);host.replaceChildren(el);
  }catch(e){if(id===epoch)host.replaceChildren(node("p",e.message))}
 }
 refresh();return{refresh,destroy(){epoch++;host.replaceChildren();}};
}

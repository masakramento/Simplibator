import { shotList, projectPath } from "./workflow-catalog.mjs";
export function node(tag, value="", cls="") {
  const x = document.createElement(tag);
  x.className = cls;
  x.textContent = value;
  return x;
}
export function group(...elements) {
  const row = node("div","","wf-row");
  row.append(...elements);
  return row;
}
export function button(text, fn, primary=false) {
  const b = node("button",text,"action " + (primary?"action-primary":"action-secondary"));
  b.type="button"; b.onclick=fn;
  return b;
}
export function link(text, href, primary=false) {
  const a = node("a",text,"action " + (primary?"action-primary":"action-secondary"));
  a.href=href;
  return a;
}
export function labelled(text, field) {
  const label = node("label",text); label.append(field); return label;
}
export async function api(url, data) {
  const options = {mode:"same-origin",redirect:"error",cache:"no-store",referrerPolicy:"same-origin"};
  if (data) Object.assign(options,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
  const res = await fetch(url,options), result=await res.json();
  if (!res.ok) throw Error(result.code || "request");
  return result;
}
function numeric(value,min,max,step=1) {
  const input=node("input");
  Object.assign(input,{type:"number",value,min,max,step});
  return input;
}
export function timeline(panel, project, t) {
  const script=node("textarea"), seconds=numeric(5,1,8), error=node("p","","wf-warning");
  script.rows=7; script.maxLength=200000;
  const preview=node("pre"); preview.hidden=true;
  const send=button(t("Open draft in Director","Відкрити чернетку в режисера"),()=>{
    try {
      sessionStorage.setItem("workflow.timeline."+project.id,shotList(script.value,seconds.valueAsNumber));
      location.assign(projectPath(project)+"director.html#timeline");
    } catch {error.textContent=t("Could not save this draft locally.","Не вдалося зберегти локальну чернетку.");}
  },true);
  send.disabled=true;
  script.oninput=seconds.oninput=()=>{preview.hidden=true;send.disabled=true;error.textContent="";};
  const build=button(t("Calculate timings","Розрахувати таймінги"),()=>{
    try {
      preview.textContent=shotList(script.value,seconds.valueAsNumber);
      send.disabled=false; preview.hidden=false;
    } catch { error.textContent=t("Enter 1–144 lines, up to 2,200 characters each and 600 seconds total.",
      "Введи 1–144 рядки до 2 200 символів кожен. Загальна тривалість до 600 секунд."); }
  });
  panel.append(labelled(t("Shot descriptions","Описи сцен"),script),
    labelled(t("Seconds per shot · 1–8","Секунд на сцену · 1–8"),seconds),error,group(build,send),preview);
}
export function download(row, prefix) {
  const url = new URL(row.url,location.origin);
  if (url.origin !== location.origin || !url.pathname.startsWith(prefix+"media/") ||
      !/^media\/[a-f0-9]{32}\/original\.(mp4|wav|mp3|png)$/.test(url.pathname.slice(prefix.length))) throw Error("source");
  const a=link(row.name,url.href);
  a.download=row.name; return a;
}
export async function mediaWorkflow(panel, item, project, t) {
  const prefix=projectPath(project), url=prefix+"api/workflows";
  const {sources}=await api(url);
  const fields=node("div","","wf-stack"), feedback=node("div","","wf-stack");
  const start=numeric(0,0,3599.99,0.01), length=numeric(5,.1,600,.01);
  const ending=item.id==="replace-ending", cut=numeric("",1,14399);
  const preview=item.id==="publisher-preview";
  const withSound=item.id==="publisher-preview-audio";
  const clipLimit=(preview||withSound)?6:item.id==="assemble"?12:0;
  const roles=[t("Original master with sound","Оригінал зі звуком"),t("New ending · video only","Новий фінал · лише відеоряд")];
  const add=button(t("Add a clip","Додати шматок"),()=>slot("video"));
  const selects=()=>[...fields.querySelectorAll("select")];
  const submit=button(t("Run locally","Запустити на ПК"),async()=>{
    const body={recipe:item.id,projectId:project.id,inputs:selects().map(el=>el.value)};
    if(item.id==="excerpt"){
      body.startMs=Math.round(start.valueAsNumber*1000); body.lengthMs=Math.round(length.valueAsNumber*1000);
    }
    if(ending)body.cutFrame=cut.valueAsNumber;
    const controls=panel.querySelectorAll("input,select,button");
    controls.forEach(x=>x.disabled=true);
    feedback.replaceChildren(node("p",t("Processing on this computer…","Виконую на цьому ПК…"),"wf-label"));
    try {
      const result=await api(url,body);
      if (result.verified) {
        const {width,height,seconds,bytes,sha256,audio}=result;
        feedback.replaceChildren(node("strong",t("Hash and decode passed","Контрольна сума й декодування в нормі")),
          node("p",[width?width+" × "+height:null,seconds?seconds+" s":null, audio,bytes+" B"].filter(Boolean).join(" · ")),
          node("code","SHA-256 "+sha256));
      }else{
        feedback.replaceChildren(node("strong",t("Saved in local results","Збережено в локальних результатах")),
          download(result.result,prefix),node("code","SHA-256 "+result.result.sha256));
      }
    }catch(error){
      const messages={
        workflow_busy:t("Another workflow is running.","Інший процес ще триває."),
        workflow_source:t("Reopen the workflow and select current versions.","Відкрий воркфлоу ще раз і вибери актуальні версії."),
        workflow_range:t("Check the start and duration.","Перевір початок і тривалість."),
        workflow_preview_audio:t("Use MP4 clips with audio that starts and ends with the video.",
          "Вибери кліпи MP4, у яких звук починається й закінчується разом із відео."),
        workflow_preview_total:t("Choose up to 10 minutes of gameplay in total.",
          "Вибери записи загальною тривалістю до 10 хвилин."),
        workflow_preview_length:t("Choose at least 8 seconds for the first clip and 6 for each later clip. Each recording can be up to 10 minutes.",
          "Перший запис має тривати щонайменше 8 секунд, наступні — від 6 секунд. Кожен запис може тривати до 10 хвилин."),
        workflow_cut:t("Enter 1–14,399 whole frames.","Введи ціле число від 1 до 14 399 кадрів."),
        workflow_format:t("Match the master resolution and H.264 settings. Use a single 48 kHz AAC track in the master.",
          "Роздільність і параметри H.264 мають збігатися. В оригіналі потрібна одна доріжка AAC 48 кГц."),
        workflow_length:t("The new ending must exactly fill the remaining frames.",
          "Кількість кадрів фіналу має точно відповідати залишку оригіналу."),
        workflow_boundary:t("This cut cannot preserve the packets and timing. Choose a different boundary and a matching ending.",
          "На цій межі неможливо зберегти пакети й таймінг. Обери іншу межу та фінал відповідної довжини."),
        film_encoder_missing:t("FFmpeg and FFprobe are required.","Потрібні FFmpeg і FFprobe."),
      };
      feedback.replaceChildren(node("p", messages[error.message] || t(
        "Check the media, required tracks, length and free storage. No source was changed.",
        "Перевір файли, наявність доріжок, тривалість і місце на диску. Оригінал не змінено."),"wf-warning"));
    } finally {controls.forEach(x=>x.disabled=false); update();}
  },true);
  function update() {
    add.disabled=selects().length>=clipLimit;
    const sources=selects();
    submit.disabled=sources.some(s=>!s.value) || (ending &&
      (!cut.value || !cut.validity.valid || sources[0]?.value===sources[1]?.value));
    sources.forEach((s,i)=>s.setAttribute("aria-label",ending?roles[i]:t("Source ","Джерело ")+(i+1)));
  }
  function slot(kinds) {
    const select=node("select");
    const names={video:t("Video","Відео"),audio:t("Audio","Аудіо"),image:t("Image","Зображення")};
    const prompt=kinds.split(" ").map(k=>names[k]).join(" / ");
    select.add(new Option(prompt,""));
    for (const row of sources.filter(x=>kinds.split(" ").includes(x.type) && (!withSound||/\.mp4$/i.test(x.url)))) {
      select.add(new Option(row.name+" · "+row.key.slice(-7),row.key));
    }
    select.onchange=update;
    const role=preview?(selects().length?t("Next clip · 6 s","Наступний запис · 6 с"):t("Opening · 8 s","Початок · 8 с"))
      :ending?roles[selects().length]:null;
    const line=group(role?labelled(role,select):select);
    if (clipLimit && selects().length>=2) line.append(button(t("Remove","Прибрати"),()=>{line.remove();update();}));
    fields.append(line);update();
  }
  for(const kind of item.slots) slot(kind);
  panel.append(link(t("Import media","Імпортувати медіа"),prefix+"assets.html"),fields);
  if(clipLimit)panel.append(add);
  if(withSound)panel.append(node("p",t("Trim each clip and sync game sound before importing. Choose up to 10 minutes in total. Requires FFmpeg and FFprobe.",
    "Перед імпортом обріж кожен запис і синхронізуй звук гри. Загальна тривалість до 10 хвилин. Потрібні FFmpeg і FFprobe."),"wf-note"));
  if(preview)panel.append(node("p",t("Use recordings up to 10 minutes each. Record gameplay and add any custom titles separately. Requires FFmpeg and FFprobe.",
    "Обери записи тривалістю до 10 хвилин кожен. Запиши гру та додай власні титри окремо. Потрібні FFmpeg і FFprobe."),"wf-note"));
  if(ending){
    cut.oninput=update;
    panel.append(labelled(t("Opening frames to keep at 24 fps","Скільки початкових кадрів залишити при 24 кадрах/с"),cut),
      node("p",t("24 frames keep the first second. Use two 24 fps MP4 files with matching resolution and H.264 settings. The master needs one 48 kHz AAC track. Supply exactly the remaining frames. Unsafe cuts are rejected.",
        "24 кадри зберігають першу секунду. Обери два MP4 з однаковою роздільністю, частотою 24 кадри/с і параметрами H.264. Потрібна одна доріжка AAC 48 кГц в оригіналі. Фінал має точно заповнити решту кадрів. Якщо межа розрізає залежні кадри, монтаж зупиниться."),"wf-note"));
  }
  if(item.id==="excerpt")panel.append(group(labelled(t("Start, s","Початок, с"),start),labelled(t("Length, s","Тривалість, с"),length)));
  panel.append(node("p",t("Choose saved versions in order. New results stay in this project, outside the mobile library. Up to 512 MiB per output.",
    "Вибери збережені версії по черзі. Нові результати залишаться в проєкті без доступу з телефона. До 512 МіБ на результат."),"wf-note"),submit,feedback);
}

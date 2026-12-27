import {createLocalizer, initializeLanguage} from "./projects-i18n.mjs";
import {node, group, link, button, labelled, api, timeline, mediaWorkflow, download} from "./workflow-controls.mjs";
import {forMachine, projectPath, fits} from "./workflow-catalog.mjs";
import {mount as telegram} from "./telegram-setup.mjs";
import {newsPanel} from "./workflow-news.mjs";
import {mount as gamePackage} from "./workflow-package.mjs";

const locale=createLocalizer();
const $=id=>document.getElementById(id);
const t=(en,uk)=>locale.locale==="uk"?uk:en;
const local=pair=>t(...pair);
const root=$("wf-content"), status=$("wf-status"), modal=$("wf-dialog");
const setup=(action,body={})=>api("/api/studio-setup",{projectId:"legacy",action,...body});
const stack=()=>node("div","","wf-stack");
const note=message=>node("p",message,"wf-note");
const heading=(label,action)=>{const box=group(node("h1",label),action);box.classList.add("wf-between","wf-top");return box;};
const groups=()=>({all:t("All","Усі"),film:t("Film","Кіно"),audio:t("Audio","Аудіо"),game:t("Game","Ігри"),edit:t("Media tools","Обробка медіа")});
let step=location.hash==="#setup"?1:0, profile, projects=[], picks=[], advice="", epoch=0, cleanup, closeTool;
let selected=new URLSearchParams(location.search).get("project")||"", category="all", query="", compatible=false;
const here=()=>projects.find(p=>p.id===selected);
const display=p=>p.kind==="legacy"?locale.text("project.legacyName"):p.name;
const recipes=()=>forMachine(profile,profile.extras,picks);
const toolName=id=>[...profile.tools,...profile.models].find(row=>row.id===id)?.name||id;
const fallback=()=>t("This step failed. Reopen setup or continue with local tools.","Крок не вдався. Відкрий налаштування ще раз або працюй локально.");
const fail=()=>{status.textContent=fallback();};
function navigate(n) {
  step=n;
  history.replaceState(null,"",location.pathname+(selected?"?project="+encodeURIComponent(selected):"")+(step?"#setup":""));
  void render();
}
async function finish(){
  try {await setup("complete");navigate(0);}catch{fail();}
}
function guide() {
  const panel=node("section","","wf-guide wf-stack");
  const meter=node("div","","wf-meter");
  for(let i=1;i<=3;i++)meter.append(node("i","",i<=step?"on":""));
  panel.append(group(node("span",t("Set up Studio","Налаштування Studio")+"  "+step+" / 3","wf-label")),meter);
  root.append(panel);
  return panel;
}
function machine() {
  const h=profile.hardware;
  const gib=n=>n?(n/2**30).toLocaleString(locale.locale,{maximumFractionDigits:1})+" GiB":"—";
  const stats=node("div","","wf-stats");
  for(const [name,value] of [[t("CPU threads","Потоки CPU"),h.cpuThreads||"—"],["RAM",gib(h.ramBytes)],
    [(h.gpu||"GPU")+" · VRAM",gib(h.vramBytes)],[t("Free disk","Вільно"),gib(h.freeDiskBytes)]]){
    const block=node("div","","wf-stat");block.append(node("strong",value),node("span",name));stats.append(block);
  }
  const tools=group();
  for(const item of [...profile.tools,...profile.models]) {
    tools.append(node("span",(item.present?"✓ ":"− ")+item.name,"wf-badge"+(item.present?"":" wf-missing")));
  }
  const opts=stack();
  opts.append(stats,tools,note(t("Checks known Studio locations only. Found files still need runtime, license and model checks.",
    "Перевіряю лише відомі папки Studio. Для знайдених файлів ще потрібні перевірки рушія, ліцензії та моделі.")));
  const light=profile.settings.game==="light", hybrid=profile.settings.video==="hybrid";
  opts.append(node("strong",profile.mode==="auto"?t("Automatic settings","Автоналаштування"):t("Standard settings","Стандартні налаштування")),
    note([light?t("Godot preview at 768 × 512, up to 30 fps.","Перегляд Godot у 768 × 512, до 30 кадрів/с."):t("Standard game preview.","Стандартний перегляд гри."),
    hybrid?t("Use RAM for LTX text encoding in new default graphs.","Для нових типових графів LTX текстовий енкодер працює в оперативній пам’яті."):t("Standard LTX allocation.","Стандартне розміщення LTX."),
    t("Existing custom settings stay intact.","Власні налаштування збережено.")].join(" ")));
  const toggle=button(profile.mode==="auto"?t("Use standard settings","Повернути стандартні"):t("Optimize automatically","Оптимізувати автоматично"),async()=>{
    toggle.disabled=true;
    try{await setup("configure",{mode:profile.mode==="auto"?"off":"auto"}); await render();}catch{toggle.disabled=false;fail();}
  });
  const refresh=button(t("Scan again","Перевірити ще раз"),async()=>{
    refresh.disabled=true;
    try{await setup("refresh");picks=[];advice="";await render();}catch{refresh.disabled=false;fail();}
  });
  opts.append(group(toggle,refresh,link(t("Engines","Рушії"),"/engines.html")));
  return opts;
}
function suggestion() {
  const text={
    light:t("Start with game prototypes, editing and sound. Try a short shot before planning a longer video.",
      "Почни з прототипів ігор, монтажу й звуку. Для відео спочатку перевір один короткий кадр."),
    unknown:t("Video memory is unknown. Start with editing, shot timing and lightweight game scenes.",
      "Обсяг відеопам’яті невідомий. Почни з монтажу, таймінгів і легких ігрових сцен."),
    balanced:t("Try a playable game scene or a music video. Test one take before running a full sequence.",
      "Спробуй ігрову сцену або музичний кліп. Перед роботою над усією послідовністю перевір один дубль."),
    high:t("Start with local video and 3D scenes. Check the memory budget of each model before training.",
      "Спробуй локальне відео й 3D-сцени. Перед навчанням перевір вимоги моделі до пам’яті.")
  };
  return note((text[profile.tier]||text.unknown)+" "+t("For hybrid video, edit locally and import licensed footage. Hub purchases are unavailable.",
    "Для гібридного відео монтуй локально й імпортуй матеріали з дозволом. Купівля через Hub поки недоступна."));
}
function recommendations() {
  const row=group();
  for(const item of recipes().filter(x=>!x.missing.length).slice(0,3))
    row.append(button(local(item.title),()=>openRecipe(item)));
  const box=stack();
  box.append(node("h2",t("For your PC","Для твого ПК")),suggestion());
  if(advice)box.append(node("p","ChatGPT · "+advice));
  box.append(row);return box;
}
async function assistant(panel, serial){
  const area=stack();
  panel.append(node("h1",t("Your workflow shortlist","Добірка воркфлоу")),suggestion(),area);
  panel.append(group(button(t("Back","Назад"),()=>navigate(2)),button(t("Open library","Відкрити бібліотеку"),finish,true),
    link(t("Connect your phone · Simplibator HUB","Підключити телефон · Simplibator HUB"),"/hub-videos.html",true)));
  const showError=()=>area.replaceChildren(note(fallback()),button(t("Check again","Перевірити знову"),()=>navigate(3)));
  async function check(signIn=false) {
    area.replaceChildren(note(signIn?t("Complete sign-in in your browser.","Заверши вхід у браузері."):t("Checking Codex sign-in…","Перевіряю вхід у Codex…")));
    try{
      const info=await setup(signIn?"login":"account",signIn?{approved:true}:{});
      if(serial!==epoch)return;
      if(!info.available){
        area.replaceChildren(note(t("You can use all local recommendations without a ChatGPT account.","Локальні рекомендації доступні без акаунта ChatGPT.")),
          link(t("Install Codex to use ChatGPT","Встановити Codex для ChatGPT"),"https://developers.openai.com/codex/cli/"),
          button(t("Check again","Перевірити знову"),()=>check()));return;
      }
      if(!info.signedIn){
        area.replaceChildren(note(t("Sign in once through the official Codex client. Studio does not collect your OpenAI password.",
          "Увійди один раз через офіційний клієнт Codex. Studio не отримує твій пароль OpenAI.")),button(t("Sign in with ChatGPT","Увійти через ChatGPT"),()=>check(true)));return;
      }
      const preview=await setup("preview",{locale:locale.locale});
      if(serial!==epoch)return;
      if(!preview.available)throw Error();
      const details=node("details");
      details.append(node("summary",t("Exact request","Точний текст запиту")),node("pre",preview.message));
      const ask=button(t("Send summary once to ChatGPT","Один раз надіслати зведення в ChatGPT"),async()=>{
        ask.disabled=true; ask.textContent=t("Waiting for ChatGPT…","Чекаю на ChatGPT…");
        try{
          const answer=await setup("recommend",{approved:true,ticket:preview.ticket});
          if(serial!==epoch)return;
          picks=answer.choices;advice=answer.note;
          area.replaceChildren(node("strong","ChatGPT"),node("p",advice),note(recipes().filter(x=>picks.includes(x.id)).map(x=>local(x.title)).join(" · ")));
        }catch{showError();}
      });
      area.replaceChildren(node("strong",t("Signed in through Codex","Вхід через Codex виконано")),
        note(t("Optional. Send CPU, RAM, GPU vendor and memory, free space and detected workflow IDs to OpenAI. Uses your account allowance. No project data or credentials in the summary.",
          "За бажанням надішли в OpenAI дані про процесор, пам’ять, виробника GPU, вільне місце й доступні інструменти. Це використає ліміт акаунта. Зведення не містить проєктів і ключів.")),details,ask);
    }catch{showError();}
  }
  await check();
}

function chooseProject(list, empty) {
  const selector=node("select");
  selector.add(new Option(empty,""));
  for (const p of list) selector.add(new Option(display(p),p.id));
  selector.value=list.some(p=>p.id===selected)?selected:"";
  selector.setAttribute("aria-label",t("Select project","Вибери проєкт"));
  return selector;
}
function openRecipe(item) {
  const panel=$("wf-detail"), title=node("h2",local(item.title));
  title.id="wf-name";
  const close=button(t("Close","Закрити"),()=>modal.close());close.classList.add("wf-end");
  panel.replaceChildren(group(title,close),note(local(item.detail)));
  modal.showModal();
  if(item.missing.length) {
    panel.append(note(t("Missing tools · ","Бракує інструментів · ")+item.missing.map(toolName).join(", ")),
      link(t("Review installed engines","Перевірити доступні рушії"),"/engines.html"));return;
  }
  if(item.id==="package") {
    const body=stack();panel.append(body);closeTool=gamePackage(body,locale.locale==="uk");return;
  }
  const projectsForItem=projects.filter(p=>fits(item,p));
  const select=chooseProject(projectsForItem,t("Choose a project","Вибери проєкт"));
  const body=stack(), create=stack(), name=node("input");
  name.type="text";name.maxLength=100;
  const kind=item.group==="game"?"game":"film";
  const newLabel=kind==="game"?t("New game","Нова гра"):t("New film","Новий фільм");
  const add=button(t("Create","Створити"),async()=>{
    if(!name.value.trim()) {name.focus();return;}
    add.disabled=true;
    try{
      const data=await api("/api/projects",{kind,name:name.value.trim()});
      if(!projectPath(data.project))throw Error();
      projects.unshift(data.project);select.add(new Option(display(data.project),data.project.id));
      select.value=data.project.id;create.hidden=true;select.onchange();
    }catch{body.replaceChildren(note(fallback()));}finally{add.disabled=false;}
  });
  create.append(labelled(newLabel,name),add);
  create.hidden=projectsForItem.length>0;
  panel.append(group(select,button("+ "+newLabel,()=>{create.hidden=!create.hidden;if(!create.hidden)name.focus();})),create,body);
  select.onchange=()=>{
    body.replaceChildren();
    const p=projects.find(x=>x.id===select.value);
    if(!p||!fits(item,p))return;
    selected=p.id;
    const target=stack();body.append(target);
    if(item.id==="timeline")timeline(target,p,t);
    else if(item.target)target.append(link(t("Open in project","Відкрити в проєкті"),projectPath(p)+item.target,true));
    else mediaWorkflow(target,item,p,t).catch(()=>target.replaceChildren(note(fallback())));
  };
  select.onchange();
}
modal.onclose=()=>{closeTool?.();closeTool=null;$("wf-detail").replaceChildren();navigate(0);};
function library() {
  const head=heading(t("Workflows","Воркфлоу"),button(t("Set up Studio","Налаштувати Studio"),()=>navigate(1)));
  const pc=node("details","","wf-panel"), panel=recommendations();
  panel.classList.add("wf-panel","wf-picks");
  pc.append(node("summary",t("This PC and settings","Цей ПК і параметри")+" · "+profile.tools.filter(x=>x.present).length+
    " "+t("tools","інстр.")+" · "+profile.models.filter(x=>x.present).length+" "+t("models","мод.")),machine());
  const project=chooseProject(projects,t("All projects","Усі проєкти"));
  project.onchange=()=>{selected=project.value;navigate(0);};
  const results=node("details","","wf-panel");
  results.append(node("summary",t("Local results","Локальні результати")));
  results.ontoggle=async()=>{
    if(!results.open)return;
    const project=here(); if(!project)return;
    const prefix=projectPath(project), list=stack();
    if(results.lastElementChild.tagName!=="SUMMARY")results.lastElementChild.remove();
    results.append(list);
    try{
      const {sources}=await api(prefix+"api/workflows");
      for(const row of sources.filter(x=>x.kind==="result").reverse()) list.prepend(download(row,prefix));
      if(!list.children.length)list.append(note(t("No local results yet.","Ще немає локальних результатів.")));
    }catch{list.replaceChildren(note(fallback()));}
  };
  results.hidden=!here();
  const search=node("input");
  search.type="search";search.value=query;search.placeholder=t("Find a workflow","Знайти воркфлоу");search.setAttribute("aria-label",search.placeholder);
  const tabs=group(),grid=node("div","","wf-grid"),summary=node("p","","wf-note");
  const check=node("input");check.type="checkbox";check.checked=compatible;
  const checkLabel=node("label");checkLabel.append(check,t(" Only with detected tools"," Лише зі знайденими інструментами"));
  const buttons={};
  function draw(){
    for(const [key,b] of Object.entries(buttons)){
      b.className="action action-compact "+(category===key?"action-primary":"action-secondary");
      b.setAttribute("aria-pressed",String(category===key));
    }
    const rows=recipes().filter(item=>(category==="all"||item.group===category)
      &&(!here()||fits(item,here())) && (!compatible||!item.missing.length)
      && [item.id,...item.title,...item.detail].join(" ").toLowerCase().includes(query.trim().toLowerCase()));
    grid.replaceChildren();
    summary.textContent=t("Workflows found · ","Знайдено воркфлоу · ")+rows.length;
    for(const item of rows){
      const card=node("article","","wf-card");
      const badge=groups()[item.group]+"  /  "+(item.target?t("Editor","Редактор"):t("Local tool","На ПК"));
      card.append(node("span",badge,"wf-label"),node("h3",local(item.title)),node("p",local(item.detail)));
      if(item.missing.length)card.append(node("span",t("Needs ","Потрібно ")+item.missing.map(toolName).join(", "),"wf-badge wf-missing"));
      card.append(button(item.missing.length?t("Requirements","Вимоги"):t("Open workflow","Відкрити воркфлоу"),()=>openRecipe(item)));
      grid.append(card);
    }
    if(!rows.length)grid.append(note(t("Try another project or filter.","Зміни проєкт або фільтри.")));
  }
  for(const [key,label] of Object.entries(groups())){
    buttons[key]=button(label,()=>{category=key;draw();});
    tabs.append(buttons[key]);
  }
  search.oninput=()=>{query=search.value;draw();};
  check.onchange=()=>{compatible=check.checked;draw();};
  root.append(head,panel,pc,newsPanel(locale.locale,()=>navigate(1)),group(project,search),results,tabs,group(checkLabel,summary),grid);
  draw();
}
async function render(){
  const serial=++epoch;
  cleanup?.();cleanup=null;root.replaceChildren();status.textContent="";
  document.title=(step?t("Set up Studio","Налаштування Studio"):t("Workflows","Воркфлоу"))+" | Simplibator Studio";
  if(step===1){
    const panel=guide(), slot=stack();
    panel.append(node("h1",t("Connect Telegram","Підключи Telegram")),
      note(t("Pair your private chat first, or continue offline. This does not grant remote control of your PC.",
        "Під’єднай свій приватний чат або продовж офлайн. Це не надає віддаленого керування ПК.")),slot,
      group(button(t("Continue without changes","Далі без змін"),()=>navigate(2)),button(t("Set up later","Налаштувати пізніше"),finish)));
    cleanup=telegram(slot,{uk:locale.locale==="uk",onDone:()=>navigate(2)});return;
  }
  try{
    root.replaceChildren(note(t("Checking local tools…","Перевіряю локальні інструменти…")));
    const [snapshot,data]=await Promise.all([setup("profile"),api("/api/projects")]);
    if(serial!==epoch)return;
    profile=snapshot; projects=data.projects.filter(projectPath);root.replaceChildren();
    if(step===2){
      const panel=guide();
      panel.append(node("h1",t("Your computer","Твій комп’ютер")),machine(),suggestion(),
        newsPanel(locale.locale,()=>navigate(1)),
        group(button(t("Back","Назад"),()=>navigate(1)),button(t("Continue","Далі"),()=>navigate(3),true)));
    }else if(step===3)await assistant(guide(),serial);
    else library();
  } catch {
    if(serial===epoch) {fail();root.replaceChildren(group(button(t("Try again","Повторити"),()=>render()),link(t("Projects","Проєкти"),"/projects.html#projects")));}
  }
}
initializeLanguage(locale,()=>{advice="";picks=[];void render();});

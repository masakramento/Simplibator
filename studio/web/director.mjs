import { mountShotDrafts, shotHistory } from "./director-drafts.mjs";
import { initializeLanguage } from "./projects-i18n.mjs";
import { directorLocale as locale } from "./director-i18n.mjs";
import { inProjectMedia, projectPrefix } from "./project-context.mjs";
import { mountStages } from "./stage-control.mjs";
import { mountCasting } from "./film-casting.mjs";
import { mountDirection } from "./film-direction.mjs";
import { mountDirectorReview, reviewSummary, qualityState } from "./director-review-ui.mjs";

const $ = id => document.getElementById(id);
const t = (key, vars) => locale.text("director." + key, vars);
const ready = new Set(["ready", "accepted"]);
const active = new Set(["running", "stopping"]);
const fps = 24;
let state = null, plan = null, selected = null, images = [], media = [], dirty = false, working = false;
let takeView = null, loaded = false, polling = false, sequence = 0, watch = 0;
const time = frame => {
  const x = Math.floor(frame / fps);
  return [Math.floor(x / 60), x % 60].map(n => String(n).padStart(2, "0")).join(":");
};
const asRef = item => item ? {asset:item.id, revision:item.revision} : null;
const refKey = ref => ref ? ref.asset + "/" + ref.revision : "";
const editing = () => plan?.shots.find(shot => shot.id === selected);
const locked = () => active.has(state?.run?.state);
const current = () => state?.shots.find(row => row.id === selected);
const busy = () => working || locked();
const history = shotHistory(api);
const view = () => history.forShot(selected).find(item => item.id === takeView) ?? current()?.take;
const autoText = () => t(plan?.shots[0]?.id === selected ? (plan.treatment==="clip"?"ref.audio":"ref.firstText") : "ref.auto");
const lastText = () => t("none");
const setText = (element, value) => (element.textContent = value);
const urls = raw => {
  if (typeof raw !== "string") return "";
  try {
    const url = new URL(raw, location.origin);
    return inProjectMedia(url) ? url.href : "";
  } catch { return ""; }
};
const drafts = mountShotDrafts({
  $, t, history, locale:()=>locale.locale, mediaUrl:urls, preview:previewTake, refresh:render,
});
function setMedia(element, raw) {
  const next = urls(raw);
  if (!next) {
    if (element.hasAttribute("src")) element.removeAttribute("src");
  } else if (element.src !== next) {
    element.src = next;
  }
}
function notice(message = "", error = false) {
  setText($("notice"), message);
  $("notice").classList.toggle("error", error);
}
async function api(path, body) {
  if (!projectPrefix) throw Error(t("plan.wrong"));
  const value = await fetch(projectPrefix + "/api/" + path, body === undefined ? {cache:"no-store"}
    : {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)});
  const data = await value.json();
  if (value.status === 404 && path === "director/generate-take" && !data.code) throw Error(t("updateRequired"));
  if (!value.ok) throw Error(data.error || locale.text("error.request"));
  return data;
}
function listOptions(node, emptyTitle, ref, choices) {
  const key = refKey(ref);
  node.replaceChildren(new Option(emptyTitle, ""), ...choices.map(item => new Option(item.name, refKey(asRef(item)))));
  if (key && !choices.some(item => refKey(asRef(item)) === key)) node.add(new Option(t("ref.unlisted"), key));
  node.value = key;
}
function parseRef(value) {
  if (!value) return null;
  const [asset, revision] = value.split("/");
  return {asset, revision};
}
function loadInputs() {
  $("title").value = plan?.title || $("film-name").textContent;
  $("style").value = plan?.style || "";
  $("soundtrack-gain").value = plan?.soundtrackGain ?? 50;
  if (!editing()) {
    selected = plan?.shots[0]?.id ?? null;
    takeView = null;
    history.reset(selected);
  }
  loadShotInputs();
}
function renderTakeWorkflow() {
  const model = $("take-model").value;
  const preset = $("take-recipe").value;
  const disabled = busy() || !editing();
  $("take-model").disabled = disabled;
  $("take-recipe").disabled = disabled || !model;
  const names = model === "h3" ? ["Neon Decay", "Combat V3"] : ["Cinematic Sci-Fi Cyberpunk", "Better Human Motion"];
  const active = {base:[], cyber:[names[0]], motion:[names[1]], combined:names}[preset];
  $("take-recipe-help").textContent = model
    ? [active.join(" + "), t("takeHint")].filter(Boolean).join(" · ") : t("savedHint");
}
$("take-model").onchange = $("take-recipe").onchange = renderTakeWorkflow;

function loadShotInputs() {
  $("take-model").value = "";
  $("take-recipe").value = "base";
  direction.shotChanged();
  $("shot-prompt").value = editing()?.prompt || "";
  $("caption").value = editing()?.caption || "";
  $("shot-seed").value = editing()?.seed ?? "";
  $("keep-end").checked = true;
  $("frame-index").value = 0;
}
function timeline() {
  let at = 0;
  return (plan?.shots ?? []).map((shot, i) => {
    const start = at;
    at += shot.clipAudio ? Math.ceil((shot.clipAudio.endMs-shot.clipAudio.startMs)*fps/1000) : shot.seconds * fps;
    return {shot, i, start, end:at, row:state?.shots.find(row => row.id === shot.id)};
  });
}
function range(entry) {
  return time(entry.start) + "–" + time(entry.end);
}
function shotName(entry) {
  return t("shot.title", {n:entry.i+1, span:range(entry)});
}
function render() {
  if (!loaded) return;
  renderTakeWorkflow();
  stages.refresh();
  if($("cast-panel").open)casting.refresh();
  const rows = timeline(), selectedRow = rows.find(row => row.shot.id === selected);
  const oldList = $("shots");
  const oldScroll = oldList.scrollTop, oldX = oldList.scrollLeft;
  const focusShot = document.activeElement?.dataset?.shot;
  oldList.replaceChildren(...rows.map(entry => {
    const row = document.createElement("li"), button = document.createElement("button");
    button.type = "button";
    button.dataset.shot = entry.shot.id;
    button.setAttribute("aria-current", entry.shot.id === selected ? "true" : "false");
    button.textContent = shotName(entry);
    const status = document.createElement("span");
    status.className = "shot-status";
    status.dataset.status = entry.row?.state || "pending";
    status.textContent = t("shot." + status.dataset.status);
    button.append(status);
    if(state?.review?.enabled){
      const quality=document.createElement("span");quality.className="quality-status";
      quality.dataset.quality=qualityState(entry.row);quality.textContent=review.label(quality.dataset.quality);button.append(quality);
    }
    button.onclick = () => { void selectShot(entry.shot.id); };
    row.append(button);
    return row;
  }));
  oldList.scrollTop = oldScroll; oldList.scrollLeft = oldX;
  if (focusShot && !working) [...oldList.querySelectorAll("button")].find(b=>b.dataset.shot===focusShot)?.focus({preventScroll:true});
  const frames = rows.at(-1)?.end ?? 0;
  setText($("plan-total"), t("plan.total", {count:rows.length, seconds:frames/fps, frames}));
  const job = state?.run;
  const numberOfShot = rows.find(row => row.shot.id === job?.shot)?.i;
  const jobKey = !job ? (state?.revision?"job.saved":"job.idle") : job.state === "running" && job.phase === "export" ? "job.export" : "job." + job.state;
  const reviewFinished=state.review?.enabled&&job?.state==="completed"&&job?.phase==="review";
  const base = reviewFinished?(reviewSummary(state).assemblyAllowed?
    (rows.every(row=>ready.has(row.row?.state))?
      (locale.locale==="uk"?"Усі дублі схвалено. Можна збирати фільм.":"All takes approved. Ready to assemble."):
      (locale.locale==="uk"?"Перевірку завершено. Перед монтажем перевір незавершені кадри та стики.":"Review complete. Resolve pending shots or joins before assembly.")):
    (locale.locale==="uk"?"Дублі згенеровано. Перевір їх перед монтажем.":"Takes generated. Review them before assembly.")):
    t(jobKey, {done:job?.done, total:job?.total, shot:numberOfShot === undefined ? "—" : numberOfShot + 1, message:job?.error});
  const stageName=job?.state==="running" && job.currentStage ? stages.name(job.currentStage) : "";
  setText($("progress"), working ? t("plan.working") : dirty ? base + " · " + t("plan.dirty") : stageName ? base+" · "+stageName : base);
  $("progress-bar").value = job?.total ? Math.min(100, 100*job.done/job.total) : 0;
  $("pause").hidden = !locked() || job?.phase === "export"; $("pause").disabled = job?.state !== "running" || working;
  $("save").disabled = busy() || !plan;
  $("generate").disabled = busy() || !plan;
  $("generate").textContent=state.review?.enabled?(locale.locale==="uk"?"Згенерувати для перевірки":"Generate for review"):t("generate");
  $("publish-next").hidden = dirty || !state.revision;
  $("publish-next").href = "./publishing.html?video=next:director:" + state.revision;
  $("export").disabled = busy() || dirty || !rows.length || !rows.every(row=>ready.has(row.row?.state)) || !reviewSummary(state).assemblyAllowed;
  for (const id of ["title","style","mode","duration","shot-seconds","script","plan","soundtrack","soundtrack-gain",
                    "shot-prompt","caption","shot-seed","first","last","rerun","keep-end"]) $(id).disabled = busy();
  const isStory = $("mode").value === "story";
  $("story-controls").hidden = !isStory;
  $("script").maxLength = isStory ? 8000 : 200000;
  setText($("script-help"),t(isStory ? "help.story" : "help.timed"));
  direction.render();
  review.refresh();
  listOptions($("soundtrack"), t("none"), plan ? plan.soundtrack : parseRef($("soundtrack").value), media.filter(x=>["audio/wav","audio/mpeg"].includes(x.mime)));
  $("shot-editor").hidden = !selectedRow;
  if (selectedRow) {
    setText($("shot-title"),shotName(selectedRow));
    const take = view(), chosen = current()?.take;
    const saved = history.forShot(selected);
    drafts.render(selected, chosen?.id, take?.id);
    const available = chosen ? [chosen, ...saved.filter(x => x.id !== chosen.id)] : saved;
    $("takes").replaceChildren(...available.map(item => new Option(item.id.slice(0,8) + " · " + item.seed, item.id)));
    $("takes").disabled = !available.length;
    $("takes").value = take?.id ?? "";
    $("use-take").hidden = !take || take.id === chosen?.id;
    $("use-take").disabled = busy() || dirty;
    $("video").hidden = !take;
    $("empty-frame").hidden = Boolean(take);
    $("video").classList.toggle("portrait", Boolean(take && take.height > take.width));
    setMedia($("video"), take?.url);
    $("frame-tools").hidden = !take;
    $("frame-index").max = (take?.frames ?? 1) - 1;
    $("capture").disabled = working;
    $("capture-first").disabled = $("capture-last").disabled = busy();
    $("joins").hidden = !take;
    const guide = (take?.id === chosen?.id ? current()?.boundary?.url : null) ?? take?.start?.url;
    $("previous").hidden = !urls(guide);
    setMedia($("previous"), guide);
    setMedia($("first-painted"), take?.first?.url);
    setMedia($("last-painted"), take?.last?.url);
    $("keep-join").hidden = !take || take.id !== chosen?.id || current()?.state !== "boundary" || !current()?.boundary;
    $("accept").disabled = busy() || dirty;
    listOptions($("first"), autoText(), selectedRow.shot.first, images);
    listOptions($("last"), lastText(), selectedRow.shot.last, images);
    $("keep-end").disabled = busy() || !chosen || Boolean(selectedRow.shot.last);
    $("rerun").disabled = busy() || !editing();
  }
  const exportResult = state?.export;
  const engine = exportResult?.stageReceipts?.video?.template;
  setText($("director-engine"), engine?.startsWith("minimax-h3") ? "MiniMax H3 / 24 fps" : "LTX 2.5 / 24 fps");
  $("finished").hidden = $("go-to-result").hidden = !exportResult;
  if (exportResult) {
    setText($("export-state"), t(state.exportCurrent && !dirty ? "export.current" : "export.old"));
    $("movie").classList.toggle("portrait", exportResult.height > exportResult.width);
    setMedia($("movie"), exportResult.url);
    $("download").href = urls(exportResult.url);
    $("publish-result").href = "./publishing.html?video=director:" + exportResult.id;
    $("download-srt").hidden = !urls(exportResult.subtitleUrl);
    if (!$("download-srt").hidden) $("download-srt").href = urls(exportResult.subtitleUrl);
  }
}
async function refreshMedia() {
  media = (await api("project-assets")).assets;
  images = media.filter(item => item.mime === "image/png" && item.size <= 32*1024*1024);
}
async function refreshHistory() {
  const id = selected;
  if (!id || !state?.shots.some(row => row.id === id)) return history.reset(id);
  // A transient history failure must not hide the rest of the film.
  try { await history.load(id); } catch { /* Retry lives inside the drafts panel. */ }
}
async function selectShot(id) {
  selected = id; takeView = null; history.reset(id); loadShotInputs();
  const loading = refreshHistory();
  render();
  await loading;
  render();
}
function observe() {
  clearTimeout(watch);
  if (!locked()) return;
  watch = setTimeout(async () => {
    if (polling) return observe();
    const epoch = sequence;
    polling = true;
    try {
      const currentState = await api("director");
      if (epoch === sequence) {
        const previous = current()?.take?.id;
        state = currentState;
        if (previous !== current()?.take?.id) await refreshHistory();
        if (epoch === sequence) render();
      }
    } catch (e) { if (epoch === sequence) notice(e.message,true); }
    finally { polling = false; observe(); }
  }, 2500);
}
function updatePlan(changes) {
  if (plan) Object.assign(plan, changes);
  dirty = true;
  $("use-take").disabled = true;
  $("export").disabled=true;review.refresh();
}
function updateShot(changes) {
  if (editing()) {
    Object.assign(editing(), changes);
    if(editing().directionProvenance && ("direction" in changes || "prompt" in changes))editing().directionProvenance.edited=true;
  }
  dirty = true;
  $("use-take").disabled = true;
  $("export").disabled=true;review.refresh();
}
async function action(work) {
  if (working) return;
  ++sequence; working = true; notice(); render();
  try { await work(); }
  catch(e) { notice(e.message,true); }
  finally { working = false; render(); observe(); }
}
async function save() {
  if (!plan?.title?.trim() || !plan.shots.length) throw Error(t("error.title"));
  if (dirty || !state?.revision) {
    state = await api("director", {expectedRevision:state?.revision ?? null, plan});
    plan = structuredClone(state.plan);
    dirty = false;
  }
}
const stages = mountStages({
  api, locale:()=>locale.locale, assets:()=>media, status:()=>state, mediaUrl:urls,
  treatment:()=>plan ? plan.treatment : direction.mode(), writer:()=>direction.provider(),
  graphContext:()=>({shot:selected,revision:state?.revision,take:view()?.id,workflow:editing()?.workflow,
    keepEnd:$("keep-end").checked && Boolean(current()?.take) && !editing()?.last,
    dirty:dirty || working || locked(),running:locked()}),
  onGraph:async value=>{
    state=value; plan=structuredClone(state.plan);loadInputs();await refreshHistory();render();
  },
  onSaved:async(id,template)=>{
    if(id==="script")$("mode").value=template==="timed"?"timed":"story";
    const previous=state?.revision;
    state=await api("director");
    if(!dirty && state.plan && state.revision!==previous){
      plan=structuredClone(state.plan);loadInputs();await refreshHistory();
    }
    if((id==="language"||id==="voice") && $("cast-panel").open)await casting.load();
    render();
  },
  saveDraft:save,
  translate:async(preview,lines)=>{
    const latest=await api("director");
    if(latest.revision!==preview.revision)throw Error(t("translation.stale"));
    state=await api("stages/apply-translation",{stageRevision:preview.stageRevision,language:preview.language,
             expectedRevision:preview.revision,lines:Object.fromEntries(lines)});
    plan=structuredClone(state.plan);dirty=false;loadInputs();render();
  },
});
const casting=mountCasting({host:$("film-casting"),api,locale:()=>locale.locale,status:()=>state,onSaved:async()=>{
  state=await api("director");await stages.load();render();
}});
const direction=mountDirection({api,locale:()=>locale.locale,notice,shot:editing,plan:()=>plan,updateShot,
  stageDraft:body=>stages.request("script","director/script",body), refresh:render,mediaUrl:urls,refreshMedia,locked:busy,
  applyLyrics:async audioRevision=>{await save();state=await api("stages/direction/apply-lyrics",{planRevision:state.revision,audioRevision});
    plan=structuredClone(state.plan);loadInputs();await refreshHistory();render();}});
const review=mountDirectorReview({overview:$("production-review"),inspector:$("take-review"),api,action,
  locale:()=>locale.locale,context:()=>({state,busy:busy(),dirty,selected,take:view()?.id}),
  onState:async value=>{const changed=value.revision!==state?.revision;state=value;
    if(changed){plan=state.plan?structuredClone(state.plan):null;takeView=null;loadInputs();}
    await refreshHistory();render();}});
$("cast-panel").addEventListener("toggle",()=>{if($("cast-panel").open)casting.load().catch(e=>notice(e.message,true));});
$("casting-link").onclick=()=>{$("cast-panel").open=true;};
$("mode").onchange = async () => {
  if(direction.provider()!=="stage"){render();return;}
  const previous=stages.script();
  const target=$("mode").value==="timed"?"timed":"ollama";
  if(previous!==target && !(target==="ollama" && previous?.endsWith("-api"))){
    try{
      const config=await api("stages");
      await api("stages/save",{expectedRevision:config.revision,stage:"script",template:target,options:{},enabled:true});
      await stages.load();
    }catch(e){$("mode").value=previous==="timed"?"timed":"story";notice(e.message,true);}
  }
  render();
};
$("title").oninput = e => updatePlan({title:e.target.value});
$("style").oninput = e => updatePlan({style:e.target.value});
$("shot-prompt").oninput = e => {updateShot({prompt:e.target.value});direction.promptChanged();};
$("caption").oninput = e => updateShot({caption:e.target.value});
$("shot-seed").oninput = e => updateShot({seed:e.target.value !== "" ? e.target.valueAsNumber : null});
$("first").onchange = e => { updateShot({first:parseRef(e.target.value)}); render(); };
$("last").onchange = e => { updateShot({last:parseRef(e.target.value)}); render(); };
$("soundtrack").onchange = e => { updatePlan({soundtrack:parseRef(e.target.value)}); render(); };
$("soundtrack-gain").oninput = e => updatePlan({soundtrackGain:Number(e.target.value)});
$("plan").onclick = () => {
  if (plan?.shots.length && !confirm(t("plan.replace"))) return;
  void action(async () => {
    const result = await direction.draft({mode:$("mode").value, script:$("script").value,
      seconds:Number($("duration").value), shotSeconds:Number($("shot-seconds").value), style:$("style").value});
    const oldMaster=plan?.treatment==="clip";
    plan = {title:$("title").value, style:$("style").value,
            soundtrack:oldMaster?null:parseRef($("soundtrack").value), soundtrackGain:oldMaster?50:Number($("soundtrack-gain").value),...result};
    selected = result.shots[0].id; history.reset(selected); takeView = null; dirty = true; loadShotInputs();
    notice(t("plan.draft"));
  });
};
$("save").onclick = () => action(async () => { await save(); notice(t("plan.saved")); });
$("generate").onclick = () => action(async () => { await save(); state = await stages.request("render","director/generate",{expectedRevision:state.revision}); });
$("export").onclick = () => action(async () => { state = await stages.request("export","director/export",{expectedRevision:state.revision}); });
$("pause").onclick = () => action(async () => { state=await api("director/pause",{run:state.run.id}); });
$("rerun").onclick = () => {
  const model = $("take-model").value;
  const override = model ? {takeWorkflow:{model, preset:$("take-recipe").value}} : {};
  const shot = selected, keepEnd = $("keep-end").checked && Boolean(current()?.take) && !editing()?.last;
  void action(async () => {
    await save();
    takeView = null;
    state=await stages.request("render",model ? "director/generate-take" : "director/generate",{expectedRevision:state.revision, shot, keepEnd, ...override});
  });
};
$("accept").onclick = () => action(async () => {
  const prev = timeline().findIndex(entry => entry.shot.id === selected) - 1;
  const previous = timeline()[prev]?.row?.take;
  if (!previous || !current()?.take) return;
  state=await api("director/accept",{expectedRevision:state.revision,shot:selected,take:current().take.id,previousTake:previous.id});
});
function previewTake(id, play = true) {
  const player = $("video");
  player.pause();
  takeView = id === current()?.take?.id ? null : id;
  $("frame-index").value = 0;
  render();
  const take = view();
  if (!play || !takeView || !take) return;
  // Imported alternatives can change just a small interval of the shot.
  const start = take.draftRange?.startFrame ?? 0;
  player.currentTime = (Math.max(0, start - 6) + (take.first?.sourceFrameIndex ?? 1)) / fps;
  void player.play().catch(() => { /* The native player also offers manual playback. */ });
}
$("takes").onchange = e => previewTake(e.target.value, false);
$("use-take").onclick = () => {
  const take = view(), shot = selected, expectedTake = current()?.take?.id ?? null;
  if (dirty || busy() || !take || take.id === expectedTake || take.shotId !== shot) return;
  void action(async () => {
    state = await api("director/select",{expectedRevision:state.revision,shot,take:take.id,expectedTake});
    if (selected === shot) {
      takeView = null;
      await refreshHistory();
    }
  });
};
$("frame-index").onchange = e => {
  const player = $("video"), n = Math.min(Number(e.target.max), Math.max(0, Number(e.target.value)));
  if (!Number.isInteger(n) || !player.src || !Number.isFinite(player.duration)) return;
  player.pause();
  player.currentTime = (n+(view()?.first?.sourceFrameIndex??1))/fps;
};
function updateFrameIndex() {
  const v=$("video"),take=view();
  const offset=take?.first?.sourceFrameIndex??1;
  if(editing()?.clipAudio && take && !v.paused && v.currentTime>=(take.frames+offset)/fps) {
    v.pause();v.currentTime=(take.frames-1+offset)/fps;
  }
  if (document.activeElement === $("frame-index")) return;
  const frame = Math.min(Number($("frame-index").max), Math.max(0, Math.round($("video").currentTime*fps)-offset));
  $("frame-index").value = frame;
}
$("video").addEventListener("seeked", updateFrameIndex);
$("video").addEventListener("timeupdate", updateFrameIndex);
$("video").addEventListener("play",()=>{const v=$("video"),take=view();
  const offset=take?.first?.sourceFrameIndex??1;
  if(editing()?.clipAudio && take && v.currentTime>=(take.frames-1+offset)/fps)v.currentTime=offset/fps;});
function capture(side) {
  const take = view(), shot = editing(), index = Number($("frame-index").value);
  if (!take || !shot) return;
  void action(async () => {
    const {asset} = await api("director/frame", {take:take.id, index});
    if (side) {
      shot[side] = asRef(asset);
      dirty = true;
    }
    await refreshMedia();
    notice(t(side ? "frame.pinned" : "frame.saved"));
  });
}
$("capture").onclick = () => capture(null);
$("capture-first").onclick = () => capture("first");
$("capture-last").onclick = () => capture("last");
window.addEventListener("pageshow", () => { if (loaded) void refreshMedia().then(render,()=>{}); });
async function open() {
  try {
    const {project} = await api("project");
    if (project.kind !== "film") throw Error(t("plan.wrong"));
    $("film-name").textContent = project.name;
    $("library-link").href="/workflows.html?project="+project.id;
    [state] = await Promise.all([api("director"), refreshMedia(), stages.load(), direction.load()]);
    $("mode").value=stages.script()==="timed"?"timed":"story";
    plan = state.plan ? structuredClone(state.plan) : null;
    if(!plan && direction.provider()!=="stage")$("mode").value="story";
    if (plan) $("script-panel").open = false;
    loaded = true;
    $("director").hidden = false; $("media-link").hidden = false;
    const draftLink = /^#shot-([1-9]\d*)-drafts$/.exec(location.hash);
    const linkedShot = draftLink && plan?.shots[Number(draftLink[1]) - 1];
    if (linkedShot) selected = linkedShot.id;
    loadInputs();
    await refreshHistory();
    render(); observe();
    const requested=location.hash.slice(1);
    if (linkedShot) {
      $("shot-drafts").click();
      $("shots").querySelector('[aria-current="true"]')?.scrollIntoView({block:"nearest"});
      $("shot-editor").scrollIntoView({block:"start"});
    }
    if(["cartoon","film","clip","shorts"].includes(requested) && direction.mode()!==requested)await direction.select(requested);
    if(location.hash==="#production-stages")$("production-stages").scrollIntoView();
    if(location.hash==="#video-templates")stages.open("video","templates");
    if(["voice","music","guides","mix","captions","continuity","qc","export"].includes(requested.slice(6))
        && requested.startsWith("stage-"))stages.open(requested.slice(6),"templates");
    if(requested==="timeline"){
      $("script-panel").open=true;
      const key="workflow.timeline."+project.id;
      const script=sessionStorage.getItem(key);
      if(script && !$("script").value.trim() && script.length<=200000){
        $("mode").value="timed";$("script").value=script;sessionStorage.removeItem(key);render();
      }
      $("script").focus();
    }
    if(["ltx-take","h3-take","drafts"].includes(requested)){
      if(!editing()){
        $("script-panel").open=true;$("script").focus();
      }else if(requested==="drafts")$("shot-drafts").click();
      else{
        $("take-model").value=requested.split("-")[0];renderTakeWorkflow();$("take-model").focus();
      }
    }
    if(["export","night-start","owner-delivery-finish","shot-editor","take-review"].includes(requested))
      $(requested)?.scrollIntoView({block:"center"});
    if(location.hash==="#film-casting"){$("cast-panel").open=true;$("cast-panel").scrollIntoView();}
  } catch(e) { notice(e.message,true); }
}
initializeLanguage(locale, render);
void open();

import { submitPublication } from "./publication-route.mjs";
import {createLocalizer,initializeLanguage} from "./projects-i18n.mjs";
import {projectPrefix,inProjectMedia} from "./project-context.mjs";
import {publishingCatalog} from "./publishing-i18n.mjs";
import {defaultTarget,el,platforms,targetCard,targetPayload,readyTarget} from "./publishing-targets.mjs";
import {mountSocialAccounts} from "./social-accounts.mjs";

const loc=createLocalizer(publishingCatalog), t=loc.text, $=id=>document.getElementById(id);
let data=null, posting=false, when="ready", current="", lastSuggested="", jobs=[], reviews=[], accountUI=null;
const byTelegram=()=>when==="ready" && $("telegram-review").checked;
const awaitingReview=r=>["sending","waiting","approved"].includes(r.status);
let requested = new URLSearchParams(location.search).get("video"), mustChoose=false;
const drafts=new Map();

async function api(path,body) {
  const cfg=body===undefined?{cache:"no-store"}:{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)};
  const reply=await fetch(projectPrefix+"/api/"+path,cfg);
  const value=await reply.json();
  if(!reply.ok) throw new Error(publishingCatalog.en[value.code] ? t(value.code) : value.error || t("error.request"));
  return value;
}
function message(value,error=false){$("message").textContent=value;$("message").classList.toggle("is-error",error);}
function selected(){return data?.videos.find(v=>v.key===current);}
function choices(){return [...drafts.values()].filter(d=>d.enabled && !(when==="next"&&d.provider==="tiktok") &&
  !["reconnect","permissions"].includes(data?.accounts.find(a=>a.id===d.account)?.status));}
function updateButton() {
  const targets=choices();
  $("review-choice").hidden=when!=="ready";
  $("publish").textContent=t(byTelegram()?"reviewSend":when==="next"?"arm":"publish");
  $("publish").disabled=posting || !selected() || !targets.length || !targets.every(readyTarget) ||
    !$("title").value.trim() || !$("authorize").checked;
  $("authorization").textContent=t(byTelegram()?"reviewConsent":when==="next"?"approveFuture":"approveReady");
}
function invalidate(){ $("authorize").checked=false; updateButton(); }
function resetTikTok(){
  for(const d of drafts.values()) if(d.provider==="tiktok"){
    d.visibility="";d.tiktok.musicConsent=false;d.tiktok.brandedConsent=false;
    if(d.enabled && when==="ready" && d.tiktok.mode==="direct") policy(d,d);
  }
}
async function policy(account,d) {
  const marker=Symbol();d.check=marker;d.loading=true;d.error="";d.policy=null;d.visibility="";
  d.tiktok.musicConsent=false;d.tiktok.brandedConsent=false;invalidate();renderTargets();
  try{
    const result=await api("publishing/policy",{account:d.account}); if(d.check!==marker) return;
    d.policy=result;
    for(const [key,lock] of [["allowComment","commentDisabled"],["allowDuet","duetDisabled"],["allowStitch","stitchDisabled"]]) if(result[lock]) d.tiktok[key]=false;
  }catch(err){if(d.check===marker)d.error=err.message;}
  finally{if(d.check===marker){d.loading=false;renderTargets();updateButton();}}
}
function renderTargets() {
  const host=$("targets");host.replaceChildren();
  if(!data?.accounts.length){
    const a=el("a",t("noAccounts"));a.href="#connections";a.onclick=()=>{$("connections").open=true;};host.append(a);
  }
  for(const a of data?.accounts||[]){
    const d=drafts.get(a.id);
    host.append(targetCard(a,d,{t,changed:()=>{invalidate();renderTargets();},policy,future:when==="next"}));
  }
  const caption=choices().some(d=>d.provider==="instagram" || d.provider==="tiktok" && d.tiktok.mode==="direct");
  if(caption) host.append(el("p",t("caption")+" · "+[$("title").value,$("description").value].filter(Boolean).join("\n\n"),"publish-hint"));
}
function renderSource(changeTitle=false){
  const all=(data?.videos||[]).filter(s=>s.future===(when==="next"));
  if(!all.some(s=>s.key===current)) current=mustChoose?"":all[0]?.key||"";
  const select=$("source"); select.replaceChildren();
  if(mustChoose)select.add(new Option(t("choose"),""));
  const groups=new Map();
  for(const v of all){
    if(!groups.has(v.kind)){const group=el("optgroup");group.label=t("kind_"+v.kind);groups.set(v.kind,group);select.append(group);}
    groups.get(v.kind).append(new Option(v.name+" · "+v.revision.slice(0,6),v.key));
  }
  select.value=current; select.disabled=!all.length;
  const source=selected(), preview=$("preview");
  if(changeTitle && source && (!$("title").value||$("title").value===lastSuggested)){
    lastSuggested=source.name.slice(0,100);$("title").value=lastSuggested;
  }
  let url=null;
  if(source?.url){const candidate=new URL(source.url,location.href);if(inProjectMedia(candidate)) url=candidate.href;}
  if(url&&preview.src!==url){preview.pause();preview.src=url;}
  if(!url&&preview.hasAttribute("src")){preview.pause();preview.removeAttribute("src");preview.load();}
  preview.hidden=!url;
  const emptyHint=mustChoose&&all.length?"missingVideo":when==="ready"?"noSource":"noCut";
  $("source-info").textContent=t(source?(source.future?"futureHint":"readyHint"):emptyHint);
  $("edit-director").hidden=data?.project.kind!=="film";
  $("project-name").textContent=data?.project.name||"";
}
function history(){
  const list=$("history");list.replaceChildren();$("history-empty").hidden=Boolean(jobs.length || reviews.length);
  for(const review of reviews){
    const li=el("li"),top=el("div",null,"history-line");
    top.append(el("strong",review.title),el("span","Telegram · "+t("review_"+review.status)));
    li.append(top);
    if(awaitingReview(review)) li.append(el("p",t("reviewUntil")+" "+new Date(review.expires*1000).toLocaleString(loc.locale),"muted"));
    if(["waiting","uncertain"].includes(review.status)){
      const b=el("button",t("cancel"),"action action-secondary");b.type="button";
      b.onclick=async()=>{
        b.disabled=true;
        try{
          reviews=(await api("publishing/review-cancel",{id:review.id,projectId:data.project.id})).reviews;
          history();
        }catch(err){message(err.message,true);b.disabled=false;}
      };
      li.append(b);
    }
    list.append(li);
  }
  for(const job of jobs){
    const li=el("li"),top=el("div",null,"history-line");
    top.append(el("strong",job.title),el("span",t("status_"+job.status)||job.status));
    const audience=t(job.actualVisibility||job.visibility)||job.actualVisibility||job.visibility;
    li.append(top,el("p",platforms[job.provider]+" · "+job.account+" · "+audience,"muted"));
    if(job.issue) li.append(el("p",job.issue,"publish-hint"));
    const remote=job.remoteId||job.receiptId;
    if(remote) li.append(el("p",t("receipt")+" · "+remote,"publish-hint"));
    if(job.status==="published"){
      let href;
      const handle=(data?.accounts.find(account=>account.id===job.accountId)?.handle||"").replace(/^@/,"");
      if(job.provider==="youtube"&&/^[\w-]{11}$/.test(job.remoteId||""))href="https://www.youtube.com/watch?v="+job.remoteId;
      if(job.provider==="facebook"&&/^\d{1,32}$/.test(job.remoteId||""))href="https://www.facebook.com/watch/?v="+job.remoteId;
      if(job.provider==="tiktok"&&/^\d{1,32}$/.test(job.remoteId||"")&&/^[a-zA-Z0-9._]{1,64}$/.test(handle))href="https://www.tiktok.com/@"+handle+"/video/"+job.remoteId;
      if(href){const a=el("a",t("openPost"));a.href=href;a.rel="noopener noreferrer";a.target="_blank";li.append(a);}
    }
    const buttons=el("div",null,"history-buttons");
    const operations=[["cancel",job.canCancel],["pause",job.canPause],["retry",job.canRetry],
      ["found",job.status==="uncertain"],["absent",job.status==="uncertain"]];
    for(const [action,enabled] of operations) if(enabled){
      const b=el("button",t(action),"action action-secondary");b.type="button";b.onclick=async()=>{
        b.disabled=true;try{jobs=(await api("publishing/"+action,{id:job.id,checkedOnPlatform:job.status==="uncertain"})).jobs;history();}
        catch(err){message(err.message,true);b.disabled=false;}
      };buttons.append(b);
    }
    li.append(buttons);list.append(li);
  }
}
function render(){document.title=t("social.open")+" | Simplibator Studio";renderSource();renderTargets();history();updateButton();accountUI?.refresh();}
async function load(){
  try{
    const incoming=await api("publishing");
    for(const a of incoming.accounts){if(!drafts.has(a.id))drafts.set(a.id,defaultTarget(a));}
    for(const id of drafts.keys())if(!incoming.accounts.some(a=>a.id===id))drafts.delete(id);
    data=incoming;jobs=data.jobs;reviews=data.reviews||[];
    if(requested){
      const item=data.videos.find(video=>video.key===requested);
      if(item){when=item.future?"next":"ready";current=item.key;$("timing").querySelector('[value="'+when+'"]').checked=true;}
      else {mustChoose=true;message(t("missingVideo"),true);}
      requested=null;
    }
    renderSource(true);renderTargets();history();invalidate();
    if(!data.accounts.length) $("connections").open=true;
  }catch(err){message(err.message,true);}
}
$("manage").onclick=()=>{$("connections").open=true;};
$("timing").onchange=e=>{when=e.target.value;current="";mustChoose=false;resetTikTok();renderSource(true);renderTargets();invalidate();};
$("source").onchange=e=>{current=e.target.value;mustChoose=!current;resetTikTok();renderSource(true);renderTargets();invalidate();};
for(const id of ["title","description","ai"]) $(id).addEventListener("input",()=>{invalidate();renderTargets();});
$("authorize").onchange=updateButton;
$("telegram-review").onchange=invalidate;
$("post-form").onsubmit=async e=>{
  e.preventDefault();if($("publish").disabled)return;
  const s=selected(),review=byTelegram(),payload={projectId:data.project.id,language:loc.locale,telegramReview:review,
    source:{key:s.key,signature:s.signature,seenExport:s.seenExport},title:$("title").value,
    description:$("description").value, aiGenerated:$("ai").checked,targets:choices().map(targetPayload),confirmed:$("authorize").checked};
  posting=true;updateButton();
  try{
    const result=await submitPublication(api,payload);
    if(review) reviews=result.reviews;
    else jobs=result.jobs;
    history();message(t(review?"reviewOK":s.future?"armedOK":"queuedOK"));
  }catch(err){
    message(err.message,true);
    if(review) await refreshHistory();
  }finally{posting=false;invalidate();}
};
initializeLanguage(loc,render);
accountUI=mountSocialAccounts({host:$("account-host"),api,locale:()=>loc.locale,onChanged:load});
try {await accountUI.load();} catch(err) {message(err.message,true);}
await load();
async function refreshHistory(){
  try{
    const next=await api("publishing/jobs");
    jobs=next.jobs;reviews=next.reviews||[];history();
  }catch{/* Retry on the next visible tick. */}
}
setInterval(()=>{
  if(document.hidden || posting)return;
  if(reviews.some(awaitingReview) || jobs.some(j=>["armed","queued","processing","working","pausing"].includes(j.status)))refreshHistory();
},4000);

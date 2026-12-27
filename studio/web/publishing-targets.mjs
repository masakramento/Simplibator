export const platforms = {youtube:"YouTube", instagram:"Instagram", facebook:"Facebook", tiktok:"TikTok"};

export function el(tag, caption, className) {
  const node = document.createElement(tag);
  if (caption != null) node.textContent = caption;
  if (className) node.className = className;
  return node;
}
function checkbox(label, value, change, disabled=false) {
  const wrap = el("label", null, "tick"), input = el("input"); input.type="checkbox";
  input.checked=Boolean(value); input.disabled=disabled; input.onchange=()=>change(input.checked);
  wrap.append(input, el("span",label)); return wrap;
}
function choice(label, options, value, change, disabled=false) {
  const wrap=el("label",null,"field-label"), input=el("select");
  input.setAttribute("aria-label",label);
  for(const [id,name] of options) input.add(new Option(name,id));
  input.value=value; input.disabled=disabled; input.onchange=()=>change(input.value);
  wrap.append(el("span",label),input); return wrap;
}
function link(title,url) {
  const a=el("a",title); a.href=url; a.target="_blank"; a.rel="noopener noreferrer"; return a;
}
export function defaultTarget(account) {
  const p=account.provider, inboxOnly=p==="tiktok" && account.scopes?.length && !account.scopes.includes("video.publish");
  return {account:account.id, provider:p, externalId:account.externalId, enabled:false,
    visibility:p==="instagram"?"account":p==="facebook"?"public":"", madeForKids:"",notifySubscribers:false,shareToFeed:true,
    policy:null,loading:false,error:"",disclose:false,tiktok:{mode:inboxOnly?"inbox":"direct",musicConsent:false,
      allowComment:false,allowDuet:false,allowStitch:false,brandOrganic:false,brandContent:false,brandedConsent:false}};
}
export function readyTarget(d) {
  if(d.provider==="youtube") return Boolean(d.visibility && d.madeForKids!=="");
  if(d.provider!=="tiktok" || d.tiktok.mode==="inbox") return true;
  const opt=d.tiktok;
  return Boolean(d.policy?.privacyOptions.includes(d.visibility) && opt.musicConsent &&
    (!d.disclose || opt.brandOrganic || opt.brandContent) &&
    (!opt.brandContent || opt.brandedConsent && ["PUBLIC_TO_EVERYONE","MUTUAL_FOLLOW_FRIENDS"].includes(d.visibility)));
}
export function targetPayload(d) {
  const out={account:d.account,externalId:d.externalId,provider:d.provider,visibility:d.visibility};
  if(d.provider==="youtube") Object.assign(out,{madeForKids:d.madeForKids==="yes",notifySubscribers:d.notifySubscribers});
  if(d.provider==="instagram") out.shareToFeed=d.shareToFeed;
  if(d.provider==="tiktok") {out.tiktok={...d.tiktok,consent:true}; if(d.tiktok.mode==="inbox") out.visibility="inbox";}
  return out;
}
export function targetCard(account,d,{t,changed,policy,future}) {
  const card=el("div",null,"destination"), p=account.provider;
  const update=(obj,key,value)=>{obj[key]=value;changed();};
  const tick=(key,label,object=d,disabled=false)=>checkbox(t(label),object[key],v=>update(object,key,v),disabled);
  const hint=key=>el("p",t(key),"publish-hint");
  const reconnect=["reconnect","permissions"].includes(account.status), inactive=Boolean(future&&p==="tiktok") || reconnect;
  card.append(checkbox(platforms[p]+" · "+account.displayName,d.enabled&&!inactive,v=>{
    d.enabled=v; if(v && p==="tiktok" && d.tiktok.mode==="direct") policy(account,d); changed();
  },inactive));
  if(inactive){card.append(hint(reconnect?"reconnect":"ttFuture"));return card;}
  if(!d.enabled) return card;
  const fields=el("div",null,"destination-controls");card.append(fields);
  const localized=keys=>keys.map(k=>[k,t(k||"choose")]);
  if(p==="youtube"){
    fields.append(choice(t("audience"),localized(["","private","unlisted","public"]),d.visibility,v=>update(d,"visibility",v)),
      choice(t("kids"),localized(["","yes","no"]),d.madeForKids,v=>update(d,"madeForKids",v)),tick("notifySubscribers","notify"),
      hint("termsHint"),link(t("termsYt"),"https://www.youtube.com/t/terms"));
  }else if(p==="facebook") fields.append(hint("pagePublic"));
  else if(p==="instagram") fields.append(hint("accountAudience"),tick("shareToFeed","shareFeed"));
  else if(p==="tiktok"){
    const opt=d.tiktok, scopes=account.scopes||[];
    const modes=[["direct","video.publish"],["inbox","video.upload"]].filter(([,scope])=>!scopes.length||scopes.includes(scope)).map(([mode])=>[mode,t(mode)]);
    fields.append(choice(t("ttMode"),modes,opt.mode,v=>{
      opt.mode=v;d.visibility="";d.policy=null;d.error="";opt.musicConsent=false;opt.brandedConsent=false;
      if(v==="direct") policy(account,d);changed();
    }));
    if(opt.mode==="inbox"){fields.append(hint("ttInbox"));return card;}
    if(!d.policy){
      fields.append(el("p",d.error||t("ttLoading"),"publish-hint"));
      if(d.error){const retry=el("button",t("tryAgain"),"action action-secondary");retry.type="button";retry.onclick=()=>policy(account,d);fields.append(retry);}
      return card;
    }
    const policyData=d.policy;
    fields.append(el("p",t("creator")+" · "+policyData.nickname+" (@"+policyData.username+") · "+t("maximum")+" "+policyData.maxDurationSeconds+" "+t("seconds"),"publish-hint"));
    fields.append(choice(t("privacy"),localized(["",...policyData.privacyOptions]),d.visibility,v=>update(d,"visibility",v)),hint("ttAudit"));
    for(const [key,label,restricted] of [["allowComment","comment","commentDisabled"],["allowDuet","duet","duetDisabled"],["allowStitch","stitch","stitchDisabled"]])
      fields.append(tick(key,label,opt,policyData[restricted]));
    fields.append(checkbox(t("disclose"),d.disclose,v=>{
      d.disclose=v;if(!v) Object.assign(opt,{brandOrganic:false,brandContent:false,brandedConsent:false});changed();
    }));
    if(d.disclose){
      fields.append(tick("brandOrganic","brandOrganic",opt),tick("brandContent","brandContent",opt));
      fields.append(hint(opt.brandContent?"paidLabel":opt.brandOrganic?"promoLabel":"chooseBrand"));
      if(opt.brandContent) fields.append(tick("brandedConsent","acceptBranded",opt),link(t("brandTerms"),"https://www.tiktok.com/legal/page/global/bc-policy/en"));
    }
    fields.append(tick("musicConsent","confirmMusic",opt),link(t("musicTerms"),"https://www.tiktok.com/legal/page/global/music-usage-confirmation/en"),hint("ttDelay"));
  }
  return card;
}

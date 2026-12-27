/* Human review of immutable current takes. No visual AI evaluator is assumed. */
const reasons = {
 identity:["Character appearance", "Зовнішність персонажа"], motion:["Motion / physics", "Рух / фізика"],
 composition:["Composition / camera", "Композиція / камера"], script:["Script fidelity", "Відповідність сценарію"], other:["Other", "Інше"],
};
const states = {
 missing:["No take", "Немає дубля"], pending:["Awaiting review", "Очікує перевірки"],
 approved:["Approved", "Схвалено"], rejected:["Rejected", "Відхилено"],
};
export function qualityState(shot) {
 if(!shot?.take)return "missing";
 const quality=shot.quality,record=quality?.record;
 if(shot.state==="edited"||!record||record.take!==shot.take.id||record.verdict!==quality.state||record.signature!==shot.take.signature||
    !record.sha256||!shot.take.sha256||record.sha256!==shot.take.sha256)return "pending";
 return ["approved","rejected"].includes(quality.state)?quality.state:"pending";
}
export function reviewSummary(state) {
 const counts={missing:0,pending:0,approved:0,rejected:0};
 for(const shot of state?.shots||[]){
  const status=qualityState(shot);
  counts[status]++;
 }
 return {...counts,total:Object.values(counts).reduce((a,b)=>a+b,0),
  assemblyAllowed:!state?.review?.enabled || Boolean(state.shots?.length&&counts.approved===state.shots.length)};
}
export function reviewRequest(context,operation,input={}) {
 const {state,busy,dirty,selected,take}=context;
 if(busy||dirty||!state?.revision)throw Error("review_save_first");
 const body={expectedRevision:state.revision,expectedReviewRevision:state.review?.revision??null};
 if(operation==="mode")return {...body,enabled:!state.review?.enabled};
 if(!state.review?.enabled)throw Error("review_disabled");
 if(operation==="retry"){
  if(!reviewSummary(state).rejected)throw Error("review_none_rejected");
  return body;
 }
 if(operation!=="verdict")throw Error("review_operation");
 const shot=state.shots.find(s=>s.id===selected);
 if(!take||!shot?.take||shot.take.id!==take||input.shot!==selected||input.take!==take)throw Error("review_select_current");
 if(shot.state==="edited")throw Error("review_regenerate_edited");
 if(!["approved","rejected"].includes(input.verdict))throw Error("review_verdict");
 if(!Array.isArray(input.reasons)||input.reasons.some(r=>!Object.hasOwn(reasons,r)))throw Error("review_reasons");
 if(typeof input.note!=="string"||input.note.length>2000)throw Error("review_note");
 return {...body,shot:selected,take,verdict:input.verdict,reasons:[...new Set(input.reasons)],note:input.note.trim()};
}

export function mountDirectorReview({overview,inspector,context,locale,api,action,onState}) {
 let overviewKey="",inspectorKey="";
 const drafts=new Map();
 const tr=(en,uk)=>locale()==="uk"?uk:en;
 const node=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;};
 const label=status=>tr(...(states[status]||states.pending));
 const paragraph=(en,uk)=>node("p",tr(en,uk),"field-help");
 const button=(en,uk,fn)=>{const n=node("button",tr(en,uk),"action action-secondary");n.type="button";n.onclick=fn;return n;};
 function request(operation,input){
  const snapshot=context();
  if(snapshot.busy||snapshot.dirty||!snapshot.state?.revision)return;
  let body;
  try{body=reviewRequest(snapshot,operation,input);}catch(error){
   const messages={review_select_current:["Select the current take before reviewing it.","Вибери поточний дубль перед перевіркою."],
    review_regenerate_edited:["Generate the edited shot before reviewing it.","Згенеруй змінений кадр перед перевіркою."],
    review_none_rejected:["No current rejected takes to retry.","Немає відхилених поточних дублів для повтору."]};
   return action(async()=>{throw Error(messages[error.message]?tr(...messages[error.message]):error.message);});
  }
  const path={mode:"review-mode",verdict:"review",retry:"retry-rejected"}[operation];
  return action(async()=>onState(await api("director/"+path,body)));
 }
 function refresh(){
  const ctx=context(),{state,busy,dirty,selected,take}=ctx;
  if(!state)return;
  const counts=reviewSummary(state),enabled=Boolean(state.review?.enabled),blocked=busy||dirty||!state.revision;
  const summaryKey=JSON.stringify([locale(),blocked,state.revision,state.review,counts]);
  if(summaryKey!==overviewKey){
   overviewKey=summaryKey;overview.replaceChildren();
   overview.setAttribute("aria-label",tr("Production review","Перевірка виробництва"));
   overview.append(node("h2",tr("Review before assembly","Перевірка перед монтажем")));
   const mode=node("label",null,"review-switch"),check=node("input");check.type="checkbox";check.checked=enabled;check.disabled=blocked;
   check.onchange=()=>request("mode");mode.append(check,node("span",tr("Require approval for every current take","Вимагати схвалення кожного поточного дубля")));overview.append(mode);
   overview.append(paragraph("Manual review. Automated checks of appearance, motion and story are unavailable: no local visual review adapter has been qualified.","Ручна перевірка. Автоматична перевірка зовнішності, руху та сюжету недоступна: локальний модуль візуальної перевірки ще не пройшов випробування."));
   const reload=button("Refresh review state","Оновити стан перевірки",()=>action(async()=>onState(await api("director"))));reload.disabled=busy||dirty;overview.append(reload);
   if(enabled){
    overview.append(paragraph("Generation pauses before assembly. Review each take in the player; a replacement needs a new review. This does not change the generation resolution.","Генерація зупиняється перед монтажем. Перевір кожен дубль у програвачі; новий дубль потребує нової оцінки. Роздільність генерації не змінюється."));
    const list=node("dl",null,"review-counts");
    for(const key of ["approved","pending","rejected","missing"])list.append(node("dt",label(key)),node("dd",String(counts[key])));
    overview.append(list);
    const retry=button("Regenerate rejected takes","Перегенерувати відхилені дублі",()=>request("retry"));retry.disabled=blocked||!counts.rejected;overview.append(retry);
    overview.append(paragraph("Retry uses local stages only and keeps approved takes. Review the new results before assembling the film.","Повторна генерація використовує лише локальні етапи та зберігає схвалені дублі. Перед монтажем перевір нові результати."));
   }
   if(dirty||!state.revision)overview.append(paragraph("Save the plan to change review settings or record a decision.","Збережи план, щоб змінити налаштування перевірки або записати оцінку."));
  }
  const shot=state.shots?.find(s=>s.id===selected),record=shot?.quality?.record;
  const draftKey=JSON.stringify([selected,take,record?.id,state.revision]);
  const key=JSON.stringify([locale(),enabled,blocked,draftKey,shot?.take?.id,shot?.take?.signature,shot?.state,shot?.quality?.state]);
  if(key===inspectorKey)return;inspectorKey=key;inspector.replaceChildren();inspector.hidden=!enabled;
  inspector.setAttribute("aria-label",tr("Take review","Перевірка дубля"));
  if(!enabled)return;
  inspector.append(node("h3",tr("Review this take","Перевір цей дубль")));
  if(!shot?.take||!take){inspector.append(paragraph("Generate a take before reviewing it.","Згенеруй дубль, перш ніж його перевіряти."));return;}
  if(take!==shot.take.id){inspector.append(paragraph("You are viewing a historical take. Use “Use this take” first to make it current, then review it.","Ти переглядаєш попередній дубль. Спершу натисни «Використати цей дубль», щоб зробити його поточним, потім перевір його."));return;}
  if(shot.state==="edited"){inspector.append(paragraph("The shot changed after this take was generated. Generate the edited shot before reviewing it.","Кадр змінився після генерації цього дубля. Згенеруй змінений кадр, перш ніж оцінювати його."));return;}
  inspector.append(node("strong",label(qualityState(shot))));
  inspector.append(paragraph("Watch the clip and compare the character with the approved references. Check appearance, movement, framing and the script. Your decision applies only to this take.","Переглянь кліп і порівняй персонажа зі схваленими референсами. Перевір зовнішність, рух, композицію та сценарій. Твоя оцінка стосується лише цього дубля."));
  let draft=drafts.get(draftKey);
  if(!draft){draft={reasons:[...(record?.reasons||[])],note:record?.note||""};drafts.set(draftKey,draft);}
  const fields=node("fieldset",null,"review-reasons");fields.disabled=blocked;fields.append(node("legend",tr("Review areas","Що перевірено / потребує виправлення")));
  for(const [id,names] of Object.entries(reasons)){
   const row=node("label"),check=node("input");check.type="checkbox";check.checked=draft.reasons.includes(id);
   check.onchange=()=>{draft.reasons=check.checked?[...new Set([...draft.reasons,id])]:draft.reasons.filter(r=>r!==id);};
   row.append(check,node("span",tr(...names)));fields.append(row);
  }
  const note=node("textarea");note.maxLength=2000;note.rows=3;note.value=draft.note;note.disabled=blocked;
  note.oninput=()=>{draft.note=note.value;};
  const noteField=node("label",null,"review-note");noteField.append(node("span",tr("Review note / requested correction","Примітка / потрібне виправлення")),note);
  const actions=node("div",null,"director-actions");
  for(const [verdict,en,uk] of [["approved","Approve this take","Схвалити цей дубль"],["rejected","Reject this take","Відхилити цей дубль"]]){
   const b=button(en,uk,()=>request("verdict",{shot:selected,take,verdict,reasons:draft.reasons,note:draft.note}));b.disabled=blocked;actions.append(b);
  }
  inspector.append(fields,noteField,actions);
  if(record)inspector.append(paragraph("Recorded by a person for take "+record.take.slice(0,8)+". This is not an AI quality score.","Оцінку людини записано для дубля "+record.take.slice(0,8)+". Це не автоматична оцінка ШІ."));
  if(dirty)inspector.append(paragraph("Save the changed plan before reviewing this take.","Збережи змінений план, перш ніж оцінювати цей дубль."));
 }
 return {refresh,label};
}

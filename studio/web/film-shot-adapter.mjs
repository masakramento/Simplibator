export function mountShotAdapter({host, api, tr, current, onSaved}) {
  let data, disposed = false;
  const tag = (kind, text) => {
    const node = document.createElement(kind);
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const field = (name, input) => { const outer = tag("label"); outer.append(tag("span",name),input); return outer; };
  const option = (name, id) => new Option(name,id);
  const details = tag("details"); details.className = "film-shot-adapter";
  const head = tag("summary", tr("Character LoRA for one shot", "LoRA персонажа для одного шматка"));
  const form = tag("div"); form.className = "film-profile-controls"; details.append(head, form); host.append(details);
  const shot = tag("select"), model = tag("select"), strength = tag("input"), source = tag("p"), status = tag("p");
  shot.dataset.lora = "shot"; model.dataset.lora = "model"; strength.dataset.lora = "strength";
  status.setAttribute("role","status"); strength.type = "number"; strength.min = ".05"; strength.max = "2"; strength.step = ".05";
  const button = tag("button", tr("Apply to this shot", "Застосувати до цього шматка"));
  button.className = "action action-secondary"; button.type="button"; button.dataset.lora = "apply";
  function showModel() {
    const selected = data.adapters.find(a => a.id === model.value);
    strength.disabled = !selected;
    source.textContent = selected ? tr("Conditioning trigger · ", "Тригер у промпті · ") + selected.trigger +
      " · SHA-256 " + selected.sha256.slice(0,12) : "";
    button.disabled = !shot.value;
  }
  function showShot() {
    const linked = data.shots.find(s => s.id === shot.value)?.binding;
    model.value = linked?.id || ""; strength.value = linked?.strength ?? 1;
    model.disabled = !shot.value; showModel();
  }
  function render() {
    const active = current?.();
    const wanted = shot.value || active?.shot;
    shot.replaceChildren(option(tr("Choose a saved shot", "Оберіть збережений шматок"), ""),
      ...data.shots.map((s,i) => option((i+1)+" · "+s.prompt.slice(0,80),s.id)));
    if (data.shots.some(s => s.id === wanted)) shot.value = wanted;
    model.replaceChildren(option(tr("No character adapter", "Без адаптера персонажа"), ""),
      ...data.adapters.map(a => option(a.name + " · " + a.sha256.slice(0,8), a.id)));
    form.replaceChildren(field(tr("Shot", "Шматок"),shot), field(tr("Trained LTX 2.5 adapter", "Натренований адаптер LTX 2.5"),model),
      field(tr("Model strength", "Сила адаптера"),strength), source);
    if (!data.adapters.length) form.append(tag("p", tr("Train an LTX 2.5 adapter for this Film's character to list it here.",
      "Натренуйте адаптер LTX 2.5 для персонажа цього фільму, щоб обрати його тут.")));
    form.append(button,status); showShot();
  }
  async function refresh() {
    try {
      const result = await api("stages/profiles/shot-adapters");
      if (!disposed) { data=result; render(); }
    } catch (err) { if (!disposed) {status.textContent=err.message; form.append(status);} }
  }
  shot.onchange=showShot; model.onchange=showModel;
  button.onclick = async () => {
    const active=current?.();
    if (active?.dirty) {status.textContent=tr("Save the edited Film plan first.", "Спочатку збережіть зміни плану фільму.");return;}
    if (!shot.value || !data) return;
    const row=data.adapters.find(a=>a.id===model.value), power=Number(strength.value);
    if (row && (!Number.isFinite(power) || power < .05 || power > 2)) {
      status.textContent=tr("Choose a strength between 0.05 and 2.00.", "Оберіть силу від 0,05 до 2,00."); return;
    }
    button.disabled=true;
    try {
      const next=await api("stages/profiles/shot-adapter", {expectedPlanRevision:data.planRevision,
        shot:shot.value, binding:row?{id:row.id,characterId:row.characterId,sha256:row.sha256,strength:power}:null});
      if (disposed) return;
      data=next; await onSaved?.(); render();
      status.textContent=tr("Shot adapter saved.", "Прив’язку адаптера до шматка збережено.");
    } catch (err) {if (!disposed) status.textContent=err.message;} finally {if(!disposed)button.disabled=!shot.value;}
  };
  let opened=false;
  details.ontoggle=()=>{if(details.open && !opened){opened=true;refresh();}};
  return {destroy(){disposed=true;details.remove();}};
}

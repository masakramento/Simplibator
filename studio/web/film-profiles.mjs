import {mountShotAdapter} from "./film-shot-adapter.mjs";

const el = (tag, text, cls) => {
  const out = document.createElement(tag);
  if (text !== undefined) out.textContent = text;
  if (cls) out.className = cls;
  return out;
};
const idOf = value => typeof value === "string" ? value : value?.id;
const gib = value => Number.isFinite(value) ? `${(value / 1073741824).toFixed(1)} GiB` : "—";

export function mountProfiles({host, api, locale, onSaved, graphContext, stage, template}) {
  if (!host || idOf(stage) !== "video" || !["ltx-default", "ltx-custom"].includes(idOf(template))) {
    return {refresh() {}, destroy() {}};
  }
  const tr = (en, uk) => (typeof locale === "function" ? locale() : locale) === "uk" ? uk : en;
  const label = value => ({
    auto: tr("Automatic", "Автоматично"), w4a8: "W4A8 INT8 · neuregex",
    nvfp4: "NVFP4 · Lightricks", int8: "INT8 ConvRot · Lightricks", bf16: "BF16 · Lightricks",
    "gemma-int8": "Gemma 4 12B · INT8 ConvRot", "gemma-w4a8": "Gemma 4 12B · W4A8",
    "gemma-bf16": "Gemma 4 12B · BF16",
    ram: tr("RAM offload · CPU text encoder", "Вивантаження в RAM · енкодер на CPU"),
    vram: tr("GPU only · all weights in VRAM", "Тільки GPU · усі ваги у VRAM")
  })[value] || value;
  const section = el("section", undefined, "film-profiles");
  host.append(section);
  let disposed = false, version = 0, previewSerial = 0, timer = null, data, choice;
  let shotAdapter = null;
  const message = el("p", "", "film-profile-message");
  message.setAttribute("role", "status");
  const notify = (s, error = false) => { message.textContent = s; message.classList.toggle("error", error); };
  const chooseButton = (text, fn) => {
    const button = el("button", text, "action action-secondary");
    button.type = "button"; button.onclick = fn; return button;
  };
  function line(title, value) {
    const part = el("div");
    part.append(el("dt", title), el("dd", value)); return part;
  }
  function control(field, title, options, form) {
    const wrap = el("label");
    wrap.append(el("span", title));
    const select = el("select");
    select.dataset.profileField = field;
    for (const key of options) {
      const asset = data.catalog.assets.find(row => row.id === key);
      const text = label(key) + (asset ? " · " + gib(asset.bytes) + (asset.installed ? "" : tr(" · download", " · завантаження")) : "");
      const option = el("option", text);
      option.value = key; select.append(option);
    }
    select.value = choice[field];
    select.onchange = () => { choice[field] = select.value; evaluate(form); };
    wrap.append(select); form.append(wrap);
  }
  function issueText(issue, estimate) {
    if (issue.code === "film_profile_capacity") return tr("GPU only needs approximately ", "Тільки GPU потребує орієнтовно ") +
      gib(estimate.strictVramEstimateBytes) + tr(" available. Choose automatic placement or RAM offload.", " вільної VRAM. Виберіть автоматичний режим або вивантаження в RAM.");
    if (issue.code === "film_profile_missing") return tr("Install the selected model files first.", "Спочатку встановіть файли вибраної моделі.");
    if (issue.code === "film_profile_gpu") return tr("Start local ComfyUI on a CUDA GPU.", "Запустіть локальний ComfyUI на CUDA GPU.");
    if (issue.code === "film_profile_format") return tr("This local ComfyUI build lacks the selected quantization format. Choose another precision or update ComfyUI.",
      "Ця версія локального ComfyUI не підтримує вибрану квантизацію. Оберіть іншу точність або оновіть ComfyUI.");
    return issue.message;
  }
  async function evaluate(form) {
    const serial = ++previewSerial;
    const save = form.querySelector("[data-profile-save]");
    if (save) save.disabled = true;
    try {
      const result = await api("stages/profiles/preview", {profile: {...choice}});
      if (!disposed && serial === previewSerial) detail(form, result);
    } catch (err) { if (!disposed && serial === previewSerial) notify(err.message, true); }
  }
  function detail(form, result) {
    const out = form.querySelector(".film-profile-detail"), save = form.querySelector("[data-profile-save]");
    const {hardware: h, catalog: c} = data, p = result.effective, e = result.estimate;
    const metrics = el("dl");
    metrics.append(
      line(tr("Selected files", "Вибрані файли"), label(p.quantization) + " / " + label(p.encoder)),
      line(tr("Measured on this PC", "Замір на цьому ПК"), (h.gpu || "GPU —") + " · " +
        tr("VRAM free / total ", "VRAM вільно / всього ") + gib(h.freeVram) + " / " + gib(h.totalVram) +
        " · " + tr("system RAM ", "системна RAM ") + gib(h.totalRam)),
      line(tr("GPU-only estimate", "Оцінка для режиму тільки GPU"), gib(e.strictVramEstimateBytes) +
        tr(" including ", ", з них ") + gib(e.weightBytes) + tr(" of weights", " — файли ваг"))
    );
    const notes = el("p", h.computeCapability && Number(h.computeCapability) >= 10 ?
      tr("This Blackwell GPU accelerates NVFP4. Use automatic placement or RAM offload on a 16 GiB card; W4A8 reduces weight storage.",
         "Цей GPU Blackwell прискорює NVFP4. Для карти на 16 GiB виберіть автоматичний режим або вивантаження в RAM. W4A8 зменшує розмір ваг.") :
      tr("W4A8 and INT8 are options for smaller cards. GPU-only placement needs the free VRAM shown above.",
         "Для менших карт є W4A8 та INT8. Режиму тільки GPU потрібен вільний обсяг VRAM, вказаний вище."));
    const scaling = el("p", tr("For larger GPUs, compare the estimate with measured free VRAM. At 48–80 GiB, INT8 or BF16 can be considered when the complete pair fits. Actual use also depends on shot length and resolution.",
      "Для потужніших GPU порівняйте оцінку з вільною VRAM. На картах 48–80 GiB можна розглянути INT8 або BF16, якщо вся пара поміщається. Фактичні витрати також залежать від тривалості та роздільності кадру."));
    out.replaceChildren(metrics, notes, scaling);
    if (result.issues.length) out.append(el("p",result.issues.map(i => issueText(i, e)).join(" "),"film-profile-issue"));
    for (const key of [p.quantization, p.encoder]) {
      const asset = c.assets.find(row => row.id === key);
      if (asset && !asset.installed) download(out, asset);
    }
    save.disabled = !!result.issues.length || JSON.stringify(data.selected) === JSON.stringify(choice);
  }
  function download(out, asset) {
    const block = el("details", undefined, "film-profile-pack");
    block.append(el("summary", tr("Install ", "Встановити ") + label(asset.id) + " · " + gib(asset.bytes)));
    const terms = el("a", asset.license);
    terms.href = asset.licenseUrl; terms.target = "_blank"; terms.rel = "noopener";
    const source = el("a", asset.repo + " · " + asset.revision.slice(0, 8));
    source.href = asset.source; source.target = "_blank"; source.rel = "noopener";
    block.append(el("p", asset.name), source, el("p", asset.destination), terms);
    if (asset.backboneLicense) {
      const backbone = el("a", asset.backboneLicense);
      backbone.href = asset.backboneLicenseUrl; backbone.target = "_blank"; backbone.rel = "noopener";
      block.append(backbone);
    }
    const gate = el("label", undefined, "film-profile-consent"), check = el("input");
    check.type = "checkbox";
    gate.append(check, el("span", tr("I approve the download of this file under these terms.", "Погоджую завантаження цього файлу на вказаних умовах.")));
    const start = chooseButton(tr("Download and verify", "Завантажити й перевірити"), async () => {
      start.disabled = true;
      try {
        await api("stages/profiles/install", {id:asset.id, manifestSha256:asset.manifestSha256, consent:check.checked});
        if (!disposed) await refresh(true);
      } catch (err) { if (!disposed) {notify(err.message, true); start.disabled = !check.checked;} }
    });
    start.disabled = true; check.onchange = () => {start.disabled = !check.checked;};
    const job = data.installs[asset.id];
    if (job?.state === "running") {
      block.open = true;
      block.append(el("p", tr("Downloading ", "Завантажується ") + gib(job.bytes) + " / " + gib(job.total)));
    } else {
      if (job?.state === "failed") block.append(el("p", job.message, "film-profile-issue"));
      block.append(gate, start);
    }
    out.append(block);
  }
  function draw(view) {
    const title = el("h3", tr("LTX model and memory", "Модель LTX та памʼять"));
    const form = el("div", undefined, "film-profile-controls");
    control("quantization", tr("Video transformer precision", "Квантизація відеомоделі"), data.catalog.quantizations, form);
    control("encoder", tr("LTX text encoder", "Текстовий енкодер LTX"), data.catalog.encoders, form);
    control("memory", tr("Weight placement", "Розміщення ваг"), data.catalog.memory, form);
    const hint = el("p", tr("Gemma encodes text into LTX conditioning during inference. Choose the story-writing model in the Script template.",
      "Gemma кодує текст для LTX під час генерації кадрів. Модель для написання сюжету обирається у шаблоні сценарію."));
    const policy = el("p", tr("Automatic uses your running local ComfyUI. RAM offload and GPU only launch a temporary local ComfyUI worker for each take.",
      "Автоматичний режим використовує ваш запущений локальний ComfyUI. Для вивантаження в RAM і режиму тільки GPU студія запускає окремий локальний ComfyUI на час дубля."));
    const info = el("div", undefined, "film-profile-detail");
    const save = chooseButton(tr("Save film video profile", "Зберегти відеопрофіль фільму"), async () => {
      save.disabled = true;
      try {
        await api("stages/profiles/save", {expectedRevision:data.revision, profile:{...choice}});
        if (disposed) return;
        await refresh();
        await onSaved?.("video", idOf(template));
      } catch (err) { if (!disposed) notify(err.message, true); }
    });
    save.dataset.profileSave = ""; save.disabled = true;
    form.append(hint, policy, info, save, message);
    section.replaceChildren(title, form);
    shotAdapter?.destroy();
    shotAdapter=mountShotAdapter({host:section,api,tr,current:graphContext,onSaved:()=>onSaved?.("video",idOf(template))});
    if (view) detail(form, view); else evaluate(form);
    if (data.measurements.length) {
      const history = el("details");
      history.append(el("summary", tr("Measured renders in this film", "Заміри готових дублів фільму")));
      for (const take of data.measurements) {
        const m = take.profile.runtime.memory;
        history.append(el("p", label(take.profile.quantization)+" · "+label(take.profile.memoryPolicy)+" · "+take.seconds+" s · "+
          tr("sampled peak GPU / host RAM ", "замір піку GPU / RAM ПК ") + gib(m.sampledPeakDeviceVramBytes)+" / "+gib(m.sampledPeakHostRamBytes)));
      }
      section.append(history);
    }
  }
  async function refresh(preserve = false) {
    const own = ++version;
    try {
      const next = await api("stages/profiles");
      if (disposed || own !== version) return;
      const keep = preserve && choice;
      data = next; if (!keep) choice = {...data.selected};
      notify(""); draw(keep ? null : data);
      clearTimeout(timer);
      if (Object.values(data.installs).some(j => j.state === "running"))
        timer = setTimeout(() => refresh(true), 3500);
    } catch (err) { if (!disposed && own === version) {section.append(message); notify(err.message, true);} }
  }
  refresh();
  return {refresh, destroy() {disposed = true; clearTimeout(timer); shotAdapter?.destroy(); section.remove();}};
}

import {preview, targets} from "./effects-preview.mjs";

const $ = id => document.getElementById("fx-" + id);
const bones = {head: "Голова", right_hand: "Права рука"};
const fresh = () => ({schema: 1, name: "Світляки біля струмка", preset: "fireflies", color: "#ffdb68",
                      size: 1, rate: 28, target: "map", instance: "map", bone: null,
                      offset: [0, .4, 0], enabled: true});

let effect = fresh();
let library = [];
let asset = "", version = null;
let dirty = false, busy = false, paused = false;

function report(text, error = false) {
  $("state").textContent = text;
  $("state").dataset.error = error;
}

async function api(path, data) {
  const response = await fetch("./api/" + path, data === undefined ? {cache: "no-store"} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(data),
  });
  const result = await response.json();
  if (!response.ok || result.ok === false) throw new Error(result.error || "Не вдалося виконати дію.");
  return result;
}

function currentAsset() {
  return library.find(item => item.id === asset);
}

function label() {
  const [,name] = targets[effect.target].find(([key]) => key === effect.instance);
  $("live-target").textContent = [name, bones[effect.bone], effect.enabled ? "" : "вимкнено"].filter(Boolean).join(" · ");
  $("size-label").value = effect.size.toFixed(2).replace(".", ",");
  $("rate-label").value = effect.rate;
}

function renderPlacement() {
  $("target").value = effect.target;
  $("instance").replaceChildren(...targets[effect.target].map(([id, name]) => new Option(name, id)));
  $("instance").value = effect.instance;
  $("bone-field").hidden = effect.target !== "character";
  $("bone").value = effect.bone || "";
  $("x").value = effect.offset[0];
  $("y").value = effect.offset[1];
  $("z").value = effect.offset[2];
  label();
}

function showControls() {
  $("name").value = effect.name;
  $("preset").value = effect.preset;
  $("color").value = effect.color;
  $("size").value = effect.size;
  $("rate").value = effect.rate;
  $("enabled").checked = effect.enabled;
  renderPlacement();
}

function updateButtons() {
  $("save").disabled = busy;
  $("export").disabled = busy;
  $("new").disabled = busy;
  $("library").disabled = busy;
  for (const control of document.querySelectorAll(".fx-properties input, .fx-properties select")) {
    control.disabled = busy;
  }
  document.querySelectorAll(".fx-version button").forEach(button => {
    button.disabled = busy || button.dataset.version === version;
  });
}

function renderLibrary() {
  $("library").replaceChildren(new Option("Новий ефект", ""),
    ...library.map(item => new Option(item.name, item.id)));
  $("library").value = asset;
  const current = currentAsset()?.versions || [];
  $("history").replaceChildren(...current.map((item,index) => {
    const row = document.createElement("div");
    row.className = "fx-version";
    const desc = document.createElement("small");
    const when = new Intl.DateTimeFormat("uk-UA", {dateStyle:"short", timeStyle:"short"}).format(new Date(item.created));
    desc.textContent = `Версія ${current.length - index} · ${when}${item.id === version ? " · поточна" : ""}`;
    const action = document.createElement("button");
    action.className = "secondary";
    action.textContent = "Відновити";
    action.dataset.version = item.id;
    action.onclick = () => restore(item.id);
    row.append(desc, action);
    return row;
  }));
  updateButtons();
}

async function refreshLibrary() {
  library = (await api("effects")).assets;
  renderLibrary();
}

async function load(id) {
  if (!id) {
    asset = "";
    version = null;
    effect = fresh();
  } else {
    const result = await api("effect?asset=" + encodeURIComponent(id));
    asset = id;
    version = result.version;
    effect = {...result.effect, enabled: result.effect.enabled !== false};
  }
  dirty = false;
  showControls();
  renderLibrary();
  report(id ? "Ефект збережено в проєкті." : "Новий ефект.");
}

function edited() {
  dirty = true;
  label();
  report("Є незбережені зміни.");
}

async function save() {
  if (!effect.name.trim()) throw new Error("Введіть назву.");
  if (["x", "y", "z"].some(key => !Number.isFinite($(key).valueAsNumber) || Math.abs($(key).valueAsNumber) > 5)) {
    throw new Error("Зміщення по кожній осі має бути від −5 до 5 метрів.");
  }
  const result = asset
    ? await api("effect", {asset, expected: version, effect})
    : await api("effects", {name: effect.name, effect});
  asset = result.asset || asset;
  version = result.version;
  dirty = false;
  await refreshLibrary();
  report(effect.enabled ? "Версію збережено. Ефект з’явиться в грі під час наступного запуску." :
    "Версію збережено. Ефект вимкнено для наступного запуску гри.");
}

async function perform(action) {
  if (busy) return;
  busy = true;
  updateButtons();
  try {
    await action();
  } catch (error) {
    report(error.message, true);
    $("library").value = asset;
  } finally {
    busy = false;
    updateButtons();
  }
}

function maySwitch() {
  return !dirty || confirm("Перейти без збереження поточних змін?");
}

function restore(id) {
  if (!maySwitch()) return;
  return perform(async () => {
    await api("restore", {asset, version: id, expected: version});
    await refreshLibrary();
    await load(asset);
    report("Попередню версію відновлено як нову.");
  });
}

for (const key of ["name", "preset", "color", "size", "rate", "enabled", "instance", "bone"]) {
  $(key).addEventListener("input", () => {
    const control = $(key);
    effect[key] = key === "enabled" ? control.checked : key === "size" || key === "rate" ? control.valueAsNumber :
      key === "bone" ? control.value || null : control.value;
    edited();
  });
}
for (const [index, axis] of ["x", "y", "z"].entries()) {
  $(axis).addEventListener("input", ({target}) => {
    if (target.validity.valid && Number.isFinite(target.valueAsNumber)) {
      effect.offset[index] = target.valueAsNumber;
      edited();
    }
  });
}
$("target").onchange = ({target}) => {
  effect.target = target.value;
  effect.instance = targets[effect.target][0][0];
  effect.bone = null;
  renderPlacement();
  edited();
};
$("pause").onclick = () => {
  paused = !paused;
  $("pause").setAttribute("aria-pressed", String(paused));
  $("pause").textContent = paused ? "Відтворити" : "Призупинити";
};
$("save").onclick = () => perform(save);
$("new").onclick = () => { if (maySwitch()) perform(() => load("")); };
$("library").onchange = ({target}) => {
  if (!maySwitch()) { target.value = asset; return; }
  perform(() => load(target.value));
};
$("export").onclick = () => perform(async () => {
  if (dirty || !asset) await save();
  const result = await api("effect-export", {asset, version});
  const url = new URL(result.url, location.origin);
  if (url.origin !== location.origin) throw new Error("Очікувався локальний файл проєкту.");
  const link = document.createElement("a");
  link.href = url;
  link.download = "Studio-Effects.zip";
  document.body.append(link);
  link.click();
  link.remove();
  report("Проєкт Godot готовий до завантаження.");
});

showControls();
preview($("picture"), () => ({effect, position: $("position").valueAsNumber, paused}));
await perform(async () => {
  await refreshLibrary();
  await load(library[0]?.id || "");
});

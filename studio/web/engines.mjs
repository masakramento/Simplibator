import {createLocalizer, initializeLanguage} from "./projects-i18n.mjs";

const locale = createLocalizer({
  en: {
    "engines.title": "Local engines",
    "engines.description": "Check tools, model files and the workflows this Studio can run.",
    "engines.refresh": "Refresh checks",
    "engines.checking": "Checking local tools…",
    "engines.runtime": "Installed tools",
    "engines.actions": "Creative actions",
    "engines.models": "Model files",
    "engines.workflow": "Workflow details",
    "engines.hash": "Canonical workflow SHA-256",
    "engines.pending": "Available after the model files are in place",
    "engines.modelDigest": "Reported package SHA-256",
    "engines.artifact": "Previous test output SHA-256",
    "engines.seed": "Previous test seed",
    "engines.manifest": "Pinned model manifest SHA-256",
    "engines.targetDigest": "Expected file SHA-256",
    "engines.revision": "Pinned revision",
    "engines.memory": "{ram} RAM · {vram} VRAM",
    "engines.verified": "Recipe verified in an earlier run",
    "engines.unverified": "Execution test pending",
    "engines.shaPending": "Model checksum unchecked",
    "engines.files": "{count} of {total} required files detected by size",
    "engines.staged": "{staged} staged of {expected}",
    "engines.fileMissing": "Missing · requires {expected}",
    "engines.fileSize": "{size} of {expected}",
    "engines.fileReady": "{size} · expected size",
    "engines.input": "Requires a reference PNG",
    "engines.gib": "{value} GiB",
    "status.responding": "Responding",
    "status.installed": "Installed · response unavailable",
    "status.not-detected": "Undetected in the Studio install",
    "status.available": "Prerequisites detected",
    "status.blocked": "Blocked",
    "status.unchecked": "Checks incomplete",
    "status.present": "File detected",
    "status.listed": "Listed by Ollama",
    "status.not-listed": "Absent from Ollama’s model list",
    "action.image": "Generate an image",
    "action.refine": "Edit a reference image",
    "action.video": "Generate video with LTX 2.5",
    "action.chat": "Local creative chat",
    "action.scene": "Build a Blender scene",
    "action.motion": "Render a motion study",
    "issue.runtime-unavailable": "Could not verify a response from {items}.",
    "issue.node-catalog-unavailable": "ComfyUI’s node catalog is unavailable.",
    "issue.nodes-missing": "Missing ComfyUI nodes · {items}",
    "issue.models-not-listed": "Model absent from the runtime list · {items}",
    "issue.model-list-unavailable": "Ollama’s model list is unavailable.",
    "issue.model-file-missing": "Model file missing · {items}",
    "issue.ltx-roles-missing": "Missing model parts · {items}",
    "issue.workflow-unavailable": "Could not resolve the workflow from the installed files.",
    "issue.codec-unavailable": "Encoder unavailable in this FFmpeg build · {items}",
    "issue.scene-fixture-missing": "The motion study’s bridge scene is missing.",
    "role.transformer": "Transformer",
    "role.encoder": "Text encoder",
    "role.video_vae": "Video VAE",
    "role.audio_vae": "Audio VAE",
    "role.upscaler": "Spatial upscaler",
  },
  uk: {
    "engines.title": "Локальні рушії",
    "engines.description": "Перевір інструменти, файли моделей і доступні сценарії запуску.",
    "engines.refresh": "Оновити перевірки",
    "engines.checking": "Перевіряю локальні інструменти…",
    "engines.runtime": "Встановлені інструменти",
    "engines.actions": "Творчі дії",
    "engines.models": "Файли моделей",
    "engines.workflow": "Дані сценарію",
    "engines.hash": "SHA-256 нормалізованого сценарію",
    "engines.pending": "З’явиться після встановлення файлів моделі",
    "engines.modelDigest": "SHA-256 пакета за даними інструмента",
    "engines.artifact": "SHA-256 результату попереднього тесту",
    "engines.seed": "Seed попереднього тесту",
    "engines.manifest": "SHA-256 закріпленого маніфесту моделей",
    "engines.targetDigest": "Очікувана SHA-256 файлу",
    "engines.revision": "Закріплена ревізія",
    "engines.memory": "{ram} RAM · {vram} VRAM",
    "engines.verified": "Сценарій перевірено попереднім запуском",
    "engines.unverified": "Потрібен тестовий запуск",
    "engines.shaPending": "Контрольну суму моделі ще не перевірено",
    "engines.files": "За розміром знайдено {count} із {total} потрібних файлів",
    "engines.staged": "Підготовлено {staged} із {expected}",
    "engines.fileMissing": "Відсутній · потрібно {expected}",
    "engines.fileSize": "{size} із {expected}",
    "engines.fileReady": "{size} · очікуваний розмір",
    "engines.input": "Потрібне референсне зображення PNG",
    "engines.gib": "{value} ГіБ",
    "status.responding": "Відповідає",
    "status.installed": "Встановлено · відповіді немає",
    "status.not-detected": "У теці Студії не знайдено",
    "status.available": "Потрібні компоненти знайдено",
    "status.blocked": "Заблоковано",
    "status.unchecked": "Перевірку не завершено",
    "status.present": "Файл знайдено",
    "status.listed": "Є у списку Ollama",
    "status.not-listed": "Відсутня у списку моделей Ollama",
    "action.image": "Генерація зображення",
    "action.refine": "Редагування референсу",
    "action.video": "Генерація відео з LTX 2.5",
    "action.chat": "Локальний творчий чат",
    "action.scene": "Створення сцени Blender",
    "action.motion": "Рендер етюду з рухом",
    "issue.runtime-unavailable": "Не вдалося підтвердити відповідь від {items}.",
    "issue.node-catalog-unavailable": "Каталог вузлів ComfyUI недоступний.",
    "issue.nodes-missing": "Бракує вузлів ComfyUI · {items}",
    "issue.models-not-listed": "Моделі немає у списку рушія · {items}",
    "issue.model-list-unavailable": "Список моделей Ollama недоступний.",
    "issue.model-file-missing": "Файл моделі відсутній · {items}",
    "issue.ltx-roles-missing": "Бракує частин моделі · {items}",
    "issue.workflow-unavailable": "Не вдалося зібрати сценарій із встановлених файлів.",
    "issue.codec-unavailable": "У цій збірці FFmpeg немає кодера · {items}",
    "issue.scene-fixture-missing": "Відсутня сцена містка для етюду.",
    "role.transformer": "Трансформер",
    "role.encoder": "Кодер тексту",
    "role.video_vae": "VAE для відео",
    "role.audio_vae": "VAE для звуку",
    "role.upscaler": "Модель збільшення роздільності",
  },
});

const $ = id => document.getElementById(id);
const t = locale.text;
let snapshot = null;
let loading = false;
let error = "";

function el(tag, className = "", text = "") {
  const element = document.createElement(tag);
  element.className = className;
  element.textContent = text;
  return element;
}

function status(state) {
  const label = el("p", "engine-status", t("status." + state));
  label.dataset.state = state;
  return label;
}

function bytes(value) {
  if (value < 1024 ** 3) return locale.bytes(value);
  const number = new Intl.NumberFormat(locale.locale, {maximumFractionDigits: 2});
  return t("engines.gib", {value: number.format(value / 1024 ** 3)});
}

function details(label, entries) {
  const element = el("details", "engine-details");
  const list = el("dl");
  for (const [key, value] of entries) {
    const data = el("dd");
    data.append(el("code", "", String(value)));
    list.append(el("dt", "", t(key)), data);
  }
  element.append(el("summary", "", label), list);
  return element;
}

function engineCard(engine) {
  const row = el("li", "engine-tool");
  row.append(el("h3", "", engine.name), status(engine.status));
  if (engine.version) row.append(el("p", "engine-detail", engine.version));
  if (engine.device) row.append(el("p", "engine-detail", engine.device));
  if (engine.ramBytes && engine.vramBytes) {
    row.append(el("p", "engine-detail", t("engines.memory", {ram: bytes(engine.ramBytes), vram: bytes(engine.vramBytes)})));
  }
  return row;
}

function actionRow(action, labels) {
  const row = el("li", "engine-action");
  const title = el("div", "engine-action-title");
  const body = el("div");
  title.append(el("h3", "", t("action." + action.id)), el("p", "engine-detail", action.engines.map(id => labels[id]).join(" + ")));
  body.append(status(action.state));
  const evidence = action.verification.status === "verified-recipe";
  body.append(el("p", evidence ? "engine-detail engine-verified" : "engine-detail",
    t(evidence ? "engines.verified" : "engines.unverified")));
  if (action.input === "reference-png") body.append(el("p", "engine-detail", t("engines.input")));
  if (action.issues.length) {
    const list = el("ul", "engine-issues");
    for (const issue of action.issues) {
      const items = issue.items.map(item => t("role." + item) || item).join(", ");
      list.append(el("li", "", t("issue." + issue.code, {items})));
    }
    body.append(list);
  }
  row.append(title, body);
  if (action.workflow) {
    const workflow = action.workflow;
    const entries = [["engines.hash", workflow.sha256 ?? t("engines.pending")]];
    if (evidence) {
      entries.push(["engines.artifact", action.verification.artifactSha256], ["engines.seed", action.verification.seed]);
    }
    const card = details(t("engines.workflow") + " · " + workflow.id, entries);
    card.classList.add("engine-action-details");
    row.append(card);
  }
  return row;
}

function candidateState(candidate) {
  const expected = bytes(candidate.expectedBytes);
  if (candidate.state === "byte-count-matched") return t("engines.fileReady", {size: bytes(candidate.bytes)});
  if (candidate.bytes !== null) return t("engines.fileSize", {size: bytes(candidate.bytes), expected});
  if (candidate.stagedBytes > 0) return t("engines.staged", {staged: bytes(candidate.stagedBytes), expected});
  return t("engines.fileMissing", {expected});
}

function ltxModel(model, row, summary) {
  summary.append(el("p", "engine-detail", t("engines.files", {
    count: model.roles.filter(role => role.selectedFile).length, total: model.roles.length,
  })), el("p", "engine-detail", t("engines.shaPending")));
  const roles = el("div", "engine-roles");
  for (const role of model.roles) {
    const record = el("details", "engine-details engine-role-details");
    const variants = el("ul", "engine-variants");
    record.open = !role.selectedFile;
    record.append(el("summary", "", t("role." + role.id)));
    for (const candidate of role.candidates) {
      const variant = el("li");
      variant.append(el("p", "", candidate.file), el("p", "", candidateState(candidate)),
        details(t("engines.targetDigest"), [["engines.targetDigest", candidate.expectedSha256]]));
      variants.append(variant);
    }
    record.append(variants);
    roles.append(record);
  }
  roles.append(details(model.repository, [["engines.revision", model.revision], ["engines.manifest", model.manifestSha256]]));
  row.append(roles);
}

function modelRow(model) {
  const row = el("article", "engine-model");
  const summary = el("div");
  row.append(el("h3", "", model.name), summary);
  if (model.roles) {
    ltxModel(model, row, summary);
    return row;
  }
  summary.append(status(model.state));
  const description = [model.file, model.quantization, model.bytes && bytes(model.bytes)].filter(Boolean);
  if (description.length) summary.append(el("p", "engine-detail", description.join(" · ")));
  if (model.digest) summary.append(details(t("engines.modelDigest"), [["engines.modelDigest", model.digest]]));
  if (model.integrity === "unchecked" && model.bytes) summary.append(el("p", "engine-detail", t("engines.shaPending")));
  return row;
}

function render() {
  document.title = t("engines.title") + " | Simplibator Studio";
  $("refresh-engines").disabled = loading;
  const message = $("engine-status");
  message.textContent = loading ? t("engines.checking") : t(error);
  message.classList.toggle("is-error", !!error);
  $("engine-catalog").hidden = !snapshot;
  if (!snapshot) return;
  const labels = Object.fromEntries(snapshot.engines.map(engine => [engine.id, engine.name]));
  $("engine-runtime").replaceChildren(...snapshot.engines.map(engineCard));
  $("engine-actions").replaceChildren(...snapshot.actions.map(action => actionRow(action, labels)));
  $("engine-models").replaceChildren(...snapshot.models.map(modelRow));
}

async function refresh() {
  if (loading) return;
  error = "";
  snapshot = null;
  loading = true;
  render();
  try {
    const response = await fetch("/api/engines", {cache: "no-store", signal: AbortSignal.timeout(10000)});
    if (!response.ok) throw new Error("error.request");
    const catalog = await response.json();
    if (catalog?.schema !== 1 || ![catalog.engines, catalog.actions, catalog.models].every(Array.isArray)) {
      throw new Error("error.response");
    }
    snapshot = catalog;
  } catch (failure) {
    snapshot = null;
    error = failure instanceof TypeError || failure.name === "TimeoutError" ? "error.unavailable"
      : failure.message === "error.request" ? "error.request" : "error.response";
  } finally {
    loading = false;
    render();
  }
}

$("refresh-engines").addEventListener("click", refresh);
initializeLanguage(locale, render);
refresh();

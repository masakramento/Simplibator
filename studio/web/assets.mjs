import { createLocalizer, initializeLanguage } from "./projects-i18n.mjs";

const locale = createLocalizer({
  en: {
    "media.breadcrumb": "Project navigation",
    "media.files": "Files",
    "media.engines": "Engines",
    "media.editFilm": "Edit film",
    "media.count.one": "{count} file",
    "media.count.other": "{count} files",
    "media.import": "Import media",
    "media.importing": "Importing file…",
    "media.importedResult": "File ready in your media library.",
    "media.drop": "Or drop a file here",
    "media.supported": "PNG, JPG, WebP, MP4, WebM, WAV, MP3 · 128 MiB max",
    "media.search": "Search files",
    "media.loading": "Loading your media library…",
    "media.empty": "Import a file to start building this project.",
    "media.noMatches": "No files match your search.",
    "media.preview": "Preview",
    "media.choose": "Choose a file to preview it and edit its details.",
    "media.image": "Image",
    "media.video": "Video",
    "media.audio": "Audio",
    "media.download": "Download original",
    "media.name": "Display name",
    "media.notes": "Notes",
    "media.notesPlaceholder": "Describe this asset’s role in the project",
    "media.save": "Save details",
    "media.saving": "Saving details…",
    "media.saved": "Details saved.",
    "media.reload": "Load saved details",
    "media.source": "File details",
    "media.originalName": "Original name",
    "media.imported": "Imported",
    "media.revision": "Revision",
    "media.loadError": "Could not open this media library",
    "media.fileType": "Choose a PNG, JPG, WebP, MP4, WebM, WAV or MP3 file.",
    "media.fileEmpty": "This file is empty.",
    "media.fileSize": "Choose a file no larger than 128 MiB.",
    "media.fileCount": "Drop one file at a time.",
    "media.invalidFile": "The Studio could not read this file. Check its format.",
    "media.invalidDetails": "Enter a display name of up to 100 characters and notes of up to 4,000 characters.",
    "media.conflict": "This file’s details changed in another window. Load the saved details before trying again.",
    "media.conflictLoaded": "Loaded the current saved details.",
    "media.discard": "Leave these unsaved details?",
    "media.previewError": "The browser cannot preview this file. You can still download the original.",
  },
  uk: {
    "media.breadcrumb": "Навігація проєктом",
    "media.files": "Файли",
    "media.engines": "Рушії",
    "media.editFilm": "Монтаж фільму",
    "media.count.one": "{count} файл",
    "media.count.few": "{count} файли",
    "media.count.many": "{count} файлів",
    "media.count.other": "{count} файла",
    "media.import": "Імпортувати медіа",
    "media.importing": "Імпортую файл…",
    "media.importedResult": "Файл доступний у медіатеці.",
    "media.drop": "Або перетягни сюди файл",
    "media.supported": "PNG, JPG, WebP, MP4, WebM, WAV, MP3 · до 128 МіБ",
    "media.search": "Пошук файлів",
    "media.loading": "Завантажую медіатеку…",
    "media.empty": "Імпортуй файл, щоб почати роботу над проєктом.",
    "media.noMatches": "За цим запитом файлів не знайдено.",
    "media.preview": "Перегляд",
    "media.choose": "Вибери файл для перегляду й редагування його опису.",
    "media.image": "Зображення",
    "media.video": "Відео",
    "media.audio": "Аудіо",
    "media.download": "Завантажити оригінал",
    "media.name": "Назва в медіатеці",
    "media.notes": "Нотатки",
    "media.notesPlaceholder": "Опиши, для чого цей матеріал у проєкті",
    "media.save": "Зберегти опис",
    "media.saving": "Зберігаю опис…",
    "media.saved": "Опис збережено.",
    "media.reload": "Завантажити збережений опис",
    "media.source": "Відомості про файл",
    "media.originalName": "Початкова назва",
    "media.imported": "Дата імпорту",
    "media.revision": "Версія",
    "media.loadError": "Не вдалося відкрити медіатеку",
    "media.fileType": "Вибери файл PNG, JPG, WebP, MP4, WebM, WAV або MP3.",
    "media.fileEmpty": "Файл порожній.",
    "media.fileSize": "Вибери файл розміром до 128 МіБ.",
    "media.fileCount": "Перетягуй по одному файлу.",
    "media.invalidFile": "Студія не змогла прочитати файл. Перевір його формат.",
    "media.invalidDetails": "Введи назву до 100 символів і нотатки до 4 000 символів.",
    "media.conflict": "Опис файла змінився в іншому вікні. Завантаж збережений опис і повтори спробу.",
    "media.conflictLoaded": "Завантажено поточний збережений опис.",
    "media.discard": "Залишити незбережені зміни?",
    "media.previewError": "Браузер не може показати файл. Оригінал можна завантажити.",
  },
});

const $ = id => document.getElementById(id);
const t = locale.text;
const mediaTypes = new Set(["image", "video", "audio"]);
const MAX_FILE_SIZE = 128 * 1024 * 1024;
const search = $("asset-search");
const form = $("asset-metadata");
const nameField = $("asset-name");
const notesField = $("asset-notes");
const selector = $("media-file");
const importPanel = $("media-drop");
const preview = $("media-preview");

let project = null;
let assets = [];
let selected = null;
let busy = "";
let loading = true;
let workspaceError = "";
let importMessage = null;
let metadataMessage = null;
let previewError = false;
let conflict = false;

function message(key, error = false) {
  return {key, error};
}

function displayStatus(element, status) {
  element.textContent = status ? t(status.key) : "";
  element.classList.toggle("is-error", !!status?.error);
}

function validProject(record) {
  if (!record || typeof record.name !== "string") return false;
  const expectedHref = new URL("./", location.href).pathname;
  if (record.href !== expectedHref) return false;
  if (record.kind === "legacy") return record.href === "/";
  return typeof record.id === "string" && /^[a-f0-9]{32}$/.test(record.id) &&
    record.href === `/p/${record.id}/` && ["film", "game"].includes(record.kind);
}

function localMediaURL(value) {
  if (!project || typeof value !== "string") return null;
  try {
    const url = new URL(value, location.href);
    if (url.origin !== location.origin || url.search || url.hash || url.username || url.password) return null;
    const prefix = project.href + "media/";
    const storedFile = url.pathname.startsWith(prefix) ? url.pathname.slice(prefix.length) : "";
    return /^[a-f0-9]{32}\/original\.(png|jpe?g|webp|mp4|webm|wav|mp3)$/.test(storedFile) ? url.href : null;
  } catch {
    return null;
  }
}

function validAsset(record) {
  return record && typeof record.id === "string" && /^[a-f0-9]{32}$/.test(record.id) &&
    typeof record.name === "string" && typeof record.sourceName === "string" &&
    typeof record.notes === "string" && typeof record.revision === "string" && /^[a-f0-9]{32}$/.test(record.revision) &&
    Number.isSafeInteger(record.size) && record.size > 0 && mediaTypes.has(record.mediaType) &&
    !!localMediaURL(record.url);
}

function element(tag, className = "", content = "") {
  const result = document.createElement(tag);
  result.className = className;
  result.textContent = content;
  return result;
}

function dirty() {
  return !!selected && (nameField.value.trim() !== selected.name || notesField.value !== selected.notes);
}

function maySwitch() {
  return !dirty() || window.confirm(t("media.discard"));
}

function selectedPreview() {
  preview.replaceChildren();
  preview.classList.toggle("audio-preview", selected?.mediaType === "audio");
  previewError = false;
  if (!selected) return;
  const url = localMediaURL(selected.url);
  if (!url) return;
  const tag = selected.mediaType === "image" ? "img" : selected.mediaType;
  const player = document.createElement(tag);
  player.className = "asset-player";
  if (tag === "img") {
    player.alt = selected.name;
  } else {
    player.controls = true;
    player.preload = "metadata";
    if (tag === "video") player.playsInline = true;
    player.setAttribute("aria-label", selected.name);
  }
  player.addEventListener("error", () => {
    if (!player.isConnected) return;
    player.hidden = true;
    previewError = true;
    displayStatus($("preview-status"), message("media.previewError", true));
  });
  preview.append(player);
  player.src = url;
  $("download-file").href = url;
  $("download-file").download = selected.sourceName;
}

function selectAsset(record) {
  selected = record;
  nameField.value = record?.name ?? "";
  notesField.value = record?.notes ?? "";
  metadataMessage = null;
  conflict = false;
  selectedPreview();
  const url = new URL(location.href);
  if (record) url.searchParams.set("asset", record.id);
  else url.searchParams.delete("asset");
  history.replaceState(null, "", url);
  render();
}

function assetCard(asset) {
  const item = element("li");
  const button = element("button", "asset-row");
  button.type = "button";
  button.disabled = !!busy;
  button.setAttribute("aria-pressed", String(selected?.id === asset.id));
  const symbol = element("span", `asset-kind media-${asset.mediaType}`);
  symbol.setAttribute("aria-hidden", "true");
  const body = element("span", "asset-row-body");
  body.append(element("strong", "", asset.name),
    element("small", "", t("media." + asset.mediaType) + " · " + locale.bytes(asset.size)));
  button.append(symbol, body);
  button.addEventListener("click", () => {
    if (busy || selected?.id === asset.id || !maySwitch()) return;
    selectAsset(asset);
    $("asset-list").querySelector('[aria-pressed="true"]')?.focus();
  });
  item.append(button);
  return item;
}

function renderList() {
  const lowercase = value => value.toLocaleLowerCase(locale.locale);
  const query = lowercase(search.value.trim());
  const visible = assets.filter(asset => !query ||
    lowercase(asset.name + " " + asset.sourceName).includes(query));
  $("asset-list").replaceChildren(...visible.map(assetCard));
  $("asset-count").textContent = loading ? "" : locale.count("media.count", assets.length);
  $("asset-list-status").textContent = loading ? t("media.loading")
    : assets.length === 0 ? t("media.empty") : visible.length === 0 ? t("media.noMatches") : "";
  search.disabled = loading || !project || !assets.length;
}

function renderInspector() {
  $("inspector-empty").hidden = !!selected;
  $("asset-inspector").hidden = !selected;
  $("selection-status").textContent = t(loading ? "media.loading"
    : assets.length ? "media.choose" : "media.empty");
  if (!selected) return;
  $("asset-title").textContent = selected.name;
  $("publish-asset").hidden = selected.mediaType !== "video";
  $("publish-asset").href = "./publishing.html?video=import:" + selected.revision;
  $("asset-type").textContent = t("media." + selected.mediaType) + " · " + locale.bytes(selected.size);
  $("original-name").textContent = selected.sourceName;
  $("imported-date").textContent = locale.date(selected.created) || "—";
  $("asset-revision").textContent = selected.revision;
  $("asset-hash").textContent = typeof selected.sha256 === "string" ? selected.sha256 : "—";
  nameField.disabled = !!busy;
  notesField.disabled = !!busy;
  $("save-metadata").disabled = !!busy || conflict || !dirty();
  $("save-metadata").textContent = t(busy === "save" ? "media.saving" : "media.save");
  $("reload-metadata").hidden = !conflict;
  $("reload-metadata").disabled = !!busy;
  displayStatus($("metadata-status"), metadataMessage);
  displayStatus($("preview-status"), previewError ? message("media.previewError", true) : null);
}

function render() {
  document.title = t("project.media") + " | Simplibator Studio";
  const projectName = project?.kind === "legacy" ? t("project.legacyName") : project?.name ?? "";
  $("project-label").textContent = projectName;
  $("project-summary").textContent = project ? t("project." + project.kind) + " · " + projectName : "";
  const workspace = $("open-workspace");
  workspace.hidden = !project;
  $("open-film").hidden = project?.kind !== "film";
  if (project) {
    workspace.href = project.href;
    workspace.textContent = t(project.kind === "legacy" ? "project.workspace" : "project.workspace." + project.kind);
  }
  $("workspace-state").hidden = !workspaceError;
  $("workspace-error-message").textContent = workspaceError ? t(workspaceError) : "";
  $("media-layout").hidden = !!workspaceError;
  $("import-file").disabled = loading || !!busy || !project;
  $("import-file").textContent = t(busy === "upload" ? "media.importing" : "media.import");
  displayStatus($("import-status"), importMessage);
  renderList();
  renderInspector();
}

async function getJSON(url) {
  const response = await fetch(url, {cache: "no-store"});
  if (!response.ok) throw new Error(response.status === 404 ? "error.missing" : "error.request");
  return response.json();
}

async function readAssetList() {
  const data = await getJSON("./api/project-assets");
  if (!Array.isArray(data?.assets)) throw new Error("error.response");
  return data.assets.filter(validAsset);
}

async function loadWorkspace() {
  workspaceError = "";
  loading = true;
  render();
  try {
    const {project: record} = await getJSON("./api/project");
    if (!validProject(record)) throw new Error("error.response");
    project = record;
    assets = await readAssetList();
    const id = new URLSearchParams(location.search).get("asset");
    selectAsset(assets.find(asset => asset.id === id) ?? assets[0] ?? null);
  } catch (error) {
    workspaceError = error instanceof TypeError ? "error.unavailable"
      : error instanceof SyntaxError ? "error.response" : error.message;
  } finally {
    loading = false;
    render();
  }
}

function rememberAsset(asset) {
  const index = assets.findIndex(item => item.id === asset.id);
  if (index === -1) assets.unshift(asset);
  else assets[index] = asset;
}

async function importFile(file) {
  if (loading || busy || !project || !file) return;
  let invalid = "";
  if (!/\.(?:png|jpe?g|webp|mp4|webm|wav|mp3)$/i.test(file.name)) invalid = "media.fileType";
  else if (!file.size) invalid = "media.fileEmpty";
  else if (file.size > MAX_FILE_SIZE) invalid = "media.fileSize";
  if (invalid) {
    importMessage = message(invalid, true);
    render();
    return;
  }
  if (!maySwitch()) return;
  busy = "upload";
  importMessage = null;
  render();
  try {
    const response = await fetch("./api/project-assets?name=" + encodeURIComponent(file.name), {
      method: "POST",
      headers: {"Content-Type": "application/octet-stream"},
      body: file,
    });
    if (!response.ok) throw new Error(({400: "media.invalidFile", 403: "error.denied",
      404: "error.missing", 413: "media.fileSize", 415: "media.fileType"})[response.status] ?? "error.request");
    const {asset} = await response.json();
    if (!validAsset(asset)) throw new Error("error.response");
    rememberAsset(asset);
    search.value = "";
    selectAsset(asset);
    importMessage = message("media.importedResult");
  } catch (error) {
    importMessage = message(error instanceof TypeError ? "error.unavailable"
      : error instanceof SyntaxError ? "error.response" : error.message, true);
  } finally {
    busy = "";
    render();
  }
}

async function saveMetadata() {
  if (!selected || !dirty() || busy || conflict) return;
  const name = nameField.value.trim();
  const notes = notesField.value;
  if (!name || name.length > 100 || notes.length > 4000) {
    metadataMessage = message("media.invalidDetails", true);
    renderInspector();
    nameField.focus();
    return;
  }
  busy = "save";
  metadataMessage = null;
  render();
  try {
    const response = await fetch(`./api/project-assets/${selected.id}/metadata`, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({name, notes, expectedRevision: selected.revision}),
    });
    if (!response.ok) {
      conflict = response.status === 409;
      throw new Error(({400: "media.invalidDetails", 403: "error.denied",
        404: "error.missing", 409: "media.conflict"})[response.status] ?? "error.request");
    }
    const {asset} = await response.json();
    if (!validAsset(asset) || asset.id !== selected.id) throw new Error("error.response");
    rememberAsset(asset);
    selected = asset;
    nameField.value = asset.name;
    notesField.value = asset.notes;
    if (asset.mediaType === "image" && preview.firstElementChild) preview.firstElementChild.alt = asset.name;
    else preview.firstElementChild?.setAttribute("aria-label", asset.name);
    metadataMessage = message("media.saved");
  } catch (error) {
    metadataMessage = message(error instanceof TypeError ? "error.unavailable"
      : error instanceof SyntaxError ? "error.response" : error.message, true);
  } finally {
    busy = "";
    render();
  }
}

async function loadSavedDetails() {
  if (!conflict || busy || !maySwitch()) return;
  busy = "reload";
  renderInspector();
  try {
    assets = await readAssetList();
    selectAsset(assets.find(asset => asset.id === selected.id) ?? null);
    metadataMessage = message("media.conflictLoaded");
  } catch (error) {
    metadataMessage = message(error instanceof TypeError ? "error.unavailable" : "error.request", true);
  } finally {
    busy = "";
    render();
  }
}

$("retry-workspace").addEventListener("click", loadWorkspace);
$("import-file").addEventListener("click", () => selector.click());
selector.addEventListener("change", () => {
  importFile(selector.files[0]);
  selector.value = "";
});
search.addEventListener("input", renderList);
form.addEventListener("input", () => {
  if (!conflict) metadataMessage = null;
  renderInspector();
});
form.addEventListener("submit", event => {
  event.preventDefault();
  saveMetadata();
});
$("reload-metadata").addEventListener("click", loadSavedDetails);
window.addEventListener("beforeunload", event => {
  if (dirty()) {
    event.preventDefault();
    event.returnValue = "";
  }
});
importPanel.addEventListener("dragover", event => {
  if (!Array.from(event.dataTransfer.types).includes("Files")) return;
  event.preventDefault();
  if (!busy && !loading && project) importPanel.classList.add("drop-active");
});
importPanel.addEventListener("dragleave", event => {
  if (!importPanel.contains(event.relatedTarget)) importPanel.classList.remove("drop-active");
});
importPanel.addEventListener("drop", event => {
  event.preventDefault();
  importPanel.classList.remove("drop-active");
  if (busy || loading || !project) return;
  if (event.dataTransfer.files.length > 1) {
    importMessage = message("media.fileCount", true);
    render();
  } else {
    importFile(event.dataTransfer.files[0]);
  }
});

initializeLanguage(locale, render);
loadWorkspace();

import { initializeLanguage } from "./projects-i18n.mjs";
import { filmLocale as locale } from "./film-i18n.mjs";

const $ = id => document.getElementById(id);
const t = locale.text;
const baseSizes = {"16:9": [1280, 720], "9:16": [720, 1280], "1:1": [720, 720]};
const resolutions = new Set(["720p", "1080p"]);
const rates = {"24": [24, 1], "25": [25, 1], "30": [30, 1], "60": [60, 1], "30000/1001": [30000, 1001]};
const mediaTypes = new Set(["image", "video", "audio"]);
const mediaGlyphs = {image: "▧", video: "▶", audio: "♪"};
const token = /^[a-f0-9]{32}$/;
const scope = location.pathname.match(/^\/p\/[a-f0-9]{32}\//)?.[0] ?? "";
const sceneLimit = 12;

let project = null;
let sources = new Map();
let cut = {fps: "24", ratio: "16:9", scenes: [], audio: null};
let revision = null;
let savedSignature = JSON.stringify(cut);
let lastExport = null;
let selection = null;
let busy = "load";
let opened = false;
let openError = "";
let conflict = false;
let cutStatus = null;
let sourceError = "";
let refreshing = false;
let invalidExport = false;
let exportPlaybackError = false;

const durations = new Map();
let player = null;
let previewIdentity = "";
let previewError = "";

function isToken(value) {
  return typeof value === "string" && token.test(value);
}

function seconds(frame, fps = cut.fps) {
  const [numerator, denominator] = rates[fps];
  return frame * denominator / numerator;
}

function frames(duration, fps = cut.fps) {
  const [numerator, denominator] = rates[fps];
  return Math.floor(duration * numerator / denominator + 1e-7);
}

function timecode(frame, fps = cut.fps) {
  if (!Number.isSafeInteger(frame)) return "—";
  const ms = Math.round(seconds(frame, fps) * 1000);
  const hours = Math.floor(ms / 3600000);
  const minutes = String(Math.floor(ms / 60000) % 60).padStart(2, "0");
  const whole = String(Math.floor(ms / 1000) % 60).padStart(2, "0");
  const fraction = String(ms % 1000).padStart(3, "0");
  return `${hours ? hours + ":" : ""}${minutes}:${whole}.${fraction}`;
}

function number(value, options) {
  return new Intl.NumberFormat(locale.locale, options).format(value);
}

function span(scene) {
  return Number.isSafeInteger(scene.startFrame) && Number.isSafeInteger(scene.endFrame)
    ? Math.max(0, scene.endFrame - scene.startFrame) : 0;
}

function timelineFrames() {
  return cut.scenes.reduce((total, scene) => total + span(scene), 0);
}

function measuredFrames(source) {
  return durations.has(source?.id) ? Math.round(durations.get(source.id) / seconds(1)) : null;
}

function isFrame(value, minimum = 0, maximum = frames(3600)) {
  return Number.isSafeInteger(value) && value >= minimum && value <= maximum;
}

function validSceneRange(scene, source) {
  const max = Math.min(frames(3600), measuredFrames(source) ?? Infinity);
  return isFrame(scene.startFrame) && isFrame(scene.endFrame, scene.startFrame + 1, max);
}

function validAudioRange(audio, source) {
  const duration = durations.get(source?.id);
  return isFrame(audio.startFrame, 0, frames(3600) - 1) && (!duration || seconds(audio.startFrame) < duration)
    && isFrame(audio.offsetFrame, 0, timelineFrames() - 1) && isFrame(audio.gain, 0, 100);
}

function cutIssue() {
  for (const scene of cut.scenes) {
    const source = sources.get(scene.assetId);
    if (!source || source.mediaType === "audio") return "film.missingSource";
    if (!validSceneRange(scene, source)) return "film.clipRange";
  }
  if (timelineFrames() > frames(180)) return "film.durationCap";
  if (cut.audio) {
    const source = sources.get(cut.audio.assetId);
    if (!source || source.mediaType !== "audio") return "film.missingSource";
    if (!validAudioRange(cut.audio, source)) return "film.audioRange";
  }
  return "";
}

function dirty() {
  return JSON.stringify(cut) !== savedSignature;
}

function localMediaURL(value) {
  if (!scope || typeof value !== "string") return null;
  try {
    const url = new URL(value, location.href);
    if (url.origin !== location.origin || url.search || url.hash || url.username || url.password) return null;
    const prefix = scope + "media/";
    const file = url.pathname.startsWith(prefix) ? url.pathname.slice(prefix.length) : "";
    return /^[a-f0-9]{32}\/[A-Za-z0-9_.-]+$/.test(file) ? url.href : null;
  } catch {
    return null;
  }
}

function mapSources(data) {
  if (!Array.isArray(data.sources)) throw new Error("error.response");
  const records = new Map();
  for (const source of data.sources) {
    const url = localMediaURL(source?.url);
    if (url && isToken(source.id) && typeof source.name === "string" && mediaTypes.has(source.mediaType)) {
      records.set(source.id, {...source, url});
    }
  }
  return records;
}

function readCut(value) {
  const resolution = value?.resolution === undefined ? "720p" : value.resolution;
  if (!value || !Object.hasOwn(rates, value.fps) || !Object.hasOwn(baseSizes, value.ratio)
      || !resolutions.has(resolution)
      || !Array.isArray(value.scenes) || value.scenes.length > sceneLimit) throw new Error("error.response");
  const scenes = value.scenes.map(scene => {
    if (!isToken(scene?.id) || !isToken(scene.assetId) || !Number.isSafeInteger(scene.startFrame)
        || !Number.isSafeInteger(scene.endFrame) || typeof scene.title !== "string"
        || typeof scene.subtitle !== "string") throw new Error("error.response");
    const {id, assetId, startFrame, endFrame, title, subtitle} = scene;
    return {id, assetId, startFrame, endFrame, title, subtitle};
  });
  let audio = null;
  if (value.audio != null) {
    const {assetId, startFrame, offsetFrame, gain} = value.audio;
    if (!isToken(assetId) || ![startFrame, offsetFrame, gain].every(Number.isSafeInteger)) {
      throw new Error("error.response");
    }
    audio = {assetId, startFrame, offsetFrame, gain};
  }
  const record = {fps: value.fps, ratio: value.ratio, scenes, audio};
  if (resolution === "1080p") record.resolution = resolution;
  return record;
}

function readExport(record) {
  const url = localMediaURL(record?.url);
  if (!url?.endsWith("/film.mp4") || !isToken(record.id) || !isToken(record.revision)
      || !Object.hasOwn(rates, record.fps)
      || ![record.bytes, record.frames, record.width, record.height].every(value => Number.isSafeInteger(value) && value > 0)) {
    return null;
  }
  const subtitleUrl = localMediaURL(record.subtitleUrl);
  return {...record, url, subtitleUrl: subtitleUrl?.endsWith("/subtitles.srt") ? subtitleUrl : null};
}

function applySnapshot(data) {
  if (data.revision !== null && !isToken(data.revision)) throw new Error("error.response");
  cut = readCut(data.cut);
  revision = data.revision;
  savedSignature = JSON.stringify(cut);
  lastExport = readExport(data.export);
  invalidExport = data.export != null && !lastExport;
  conflict = false;
  if (!picked()) selection = cut.scenes[0] ? {kind: "scene", id: cut.scenes[0].id} : null;
}

const codes = {
  revision_conflict: "film.conflict",
  film_clip_range: "film.clipRange",
  film_audio_range: "film.audioRange",
  film_source_missing: "film.missingSource",
  film_encoder_missing: "film.ffmpegError",
  film_font_missing: "film.fontError",
  film_limit: "film.durationCap",
  film_busy: "film.encoderBusy",
  film_resolution: "film.resolutionError",
};

async function request(path, payload) {
  const options = payload === undefined ? {cache: "no-store"} : {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(payload),
  };
  const response = await fetch(`./api/${path}`, options);
  const value = await response.json().catch(() => null);
  if (!response.ok) {
    const status = response.status;
    const key = codes[value?.code] ?? ({403: "error.denied", 404: "error.missing", 409: "film.conflict",
      503: "film.ffmpegError"})[status] ?? "error.request";
    throw new Error(key);
  }
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("error.response");
  return value;
}

function errorKey(error, fallback = "error.request") {
  const key = error instanceof TypeError ? "error.unavailable" : error.message;
  return key !== "error.request" && t(key) ? key : fallback;
}

function picked() {
  if (selection?.kind === "scene") {
    const scene = cut.scenes.find(item => item.id === selection.id);
    return scene ? {scene, source: sources.get(scene.assetId)} : null;
  }
  if (selection?.kind === "audio") return cut.audio ? {audio: cut.audio, source: sources.get(cut.audio.assetId)} : null;
  if (selection?.kind === "source" && sources.has(selection.id)) return {source: sources.get(selection.id)};
  return null;
}

function element(tag, className = "", text = "") {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

function showStatus(node, key, error = false) {
  node.textContent = key ? t(key) : "";
  node.classList.toggle("is-error", !!key && error);
}

function select(kind, id, focusList) {
  selection = {kind, id};
  render(true);
  if (focusList) $(focusList).querySelector('[aria-pressed="true"]')?.focus();
}

function sidebarSource(source) {
  const item = element("li");
  const button = element("button", "source-item");
  button.type = "button";
  button.disabled = !!busy;
  button.setAttribute("aria-pressed", String(selection?.kind === "source" && selection.id === source.id));
  const tile = element("span", "media-tile");
  tile.dataset.type = source.mediaType;
  tile.setAttribute("aria-hidden", "true");
  tile.append(element("span", "media-glyph", mediaGlyphs[source.mediaType]));
  if (source.mediaType === "image") {
    const thumbnail = element("img");
    thumbnail.loading = "lazy";
    thumbnail.decoding = "async";
    thumbnail.alt = "";
    thumbnail.addEventListener("error", () => { thumbnail.hidden = true; });
    thumbnail.src = source.url;
    tile.append(thumbnail);
  }
  const label = element("span", "source-text");
  label.append(element("span", "source-name", source.name), element("span", "source-type", t("film." + source.mediaType)));
  button.append(tile, label);
  button.addEventListener("click", () => select("source", source.id, "source-list"));
  item.append(button);
  return item;
}

function renderSources() {
  const search = $("source-search");
  const query = search.value.trim().toLocaleLowerCase(locale.locale);
  const visible = [...sources.values()].filter(source => source.name.toLocaleLowerCase(locale.locale).includes(query));
  $("source-list").replaceChildren(...visible.map(sidebarSource));
  search.disabled = !!busy || !sources.size;
  $("import-media").hidden = !!sources.size;
  $("refresh-sources").disabled = !!busy || refreshing;
  $("refresh-sources").textContent = t(refreshing ? "film.refreshing" : "film.refresh");
  const empty = !sources.size ? "film.noSources" : !visible.length ? "film.noMatches" : "";
  showStatus($("source-status"), sourceError || empty, !!sourceError);
}

function sequenceItem(scene, index, start) {
  const item = element("li");
  const button = element("button", "sequence-item");
  button.type = "button";
  button.disabled = !!busy;
  button.setAttribute("aria-pressed", String(selection?.kind === "scene" && selection.id === scene.id));
  const heading = scene.title.trim() || sources.get(scene.assetId)?.name || t("film.missingSource");
  const timing = validSceneRange(scene, sources.get(scene.assetId))
    ? `${timecode(start)} → ${timecode(start + span(scene))}` : t("film.invalidScene");
  const text = element("span", "sequence-text");
  text.append(element("span", "sequence-name", heading), element("span", "sequence-time", timing));
  button.append(element("span", "sequence-label", String(index + 1)), text);
  button.addEventListener("click", () => select("scene", scene.id, "sequence-list"));
  item.append(button);
  return item;
}

function renderSequence() {
  let start = 0;
  const list = cut.scenes.map((scene, index) => {
    const item = sequenceItem(scene, index, start);
    start += span(scene);
    return item;
  });
  $("sequence-list").replaceChildren(...list);
  $("sequence-empty").hidden = !!list.length;
  $("sequence-total").textContent = t("film.sequenceTotal", {
    time: timecode(start),
    frames: locale.count("film.frameCount", start),
  });
  const item = $("soundtrack-item");
  item.hidden = !cut.audio;
  $("soundtrack-empty").hidden = !!cut.audio;
  if (cut.audio) {
    item.disabled = !!busy;
    item.setAttribute("aria-pressed", String(selection?.kind === "audio"));
    $("soundtrack-name").textContent = sources.get(cut.audio.assetId)?.name ?? t("film.missingSource");
    $("soundtrack-range").textContent = t("film.soundtrackEntry", {
      time: timecode(cut.audio.offsetFrame),
      gain: number(cut.audio.gain / 100, {style: "percent"}),
    });
  }
}

const sceneInputs = {"scene-start": "startFrame", "scene-end": "endFrame", "scene-title": "title", "scene-subtitle": "subtitle"};
const audioInputs = {"audio-start": "startFrame", "audio-offset": "offsetFrame", "audio-gain": "gain"};

function renderInspector(fill) {
  const {scene, audio, source} = picked() ?? {};
  $("inspect-title").textContent = t(audio ? "film.editAudio" : "film.edit");
  $("inspect-empty").hidden = !!(scene || audio);
  $("scene-details").hidden = !scene;
  $("audio-details").hidden = !audio;
  if (scene) {
    for (const [id, key] of Object.entries(sceneInputs)) {
      $(id).disabled = !!busy;
      if (fill) $(id).value = scene[key] ?? "";
    }
    const index = cut.scenes.indexOf(scene);
    const duration = measuredFrames(source);
    const invalid = !validSceneRange(scene, source);
    $("scene-source").textContent = source?.name ?? t("film.missingSource");
    $("scene-start").max = Math.max(0, Math.min(frames(3600), (duration ?? Infinity) - 1));
    $("scene-end").max = Math.min(frames(3600), duration ?? Infinity);
    $("scene-start").setAttribute("aria-invalid", String(invalid));
    $("scene-end").setAttribute("aria-invalid", String(invalid));
    const timing = t("film.clipTiming", {
      start: timecode(scene.startFrame),
      end: timecode(scene.endFrame),
      seconds: number(seconds(span(scene)), {maximumFractionDigits: 3}),
    });
    const available = duration === null ? "" : " · " + t("film.clipAvailable", {frame: number(duration)});
    $("scene-timing").textContent = (invalid ? t("film.clipRange") : timing) + available;
    $("move-earlier").disabled = !!busy || index === 0;
    $("move-later").disabled = !!busy || index === cut.scenes.length - 1;
    $("remove-scene").disabled = !!busy;
  }
  if (audio) {
    for (const [id, key] of Object.entries(audioInputs)) {
      $(id).disabled = !!busy;
      if (fill) $(id).value = audio[key] ?? "";
    }
    const invalid = !validAudioRange(audio, source);
    $("audio-source").textContent = source?.name ?? t("film.missingSource");
    $("audio-start").max = frames(3600) - 1;
    $("audio-offset").max = Math.max(0, timelineFrames() - 1);
    $("audio-start").setAttribute("aria-invalid", String(invalid));
    $("audio-offset").setAttribute("aria-invalid", String(invalid));
    $("audio-timing").textContent = invalid ? t("film.audioRange") : t("film.audioTiming", {
      start: timecode(audio.startFrame),
      offset: timecode(audio.offsetFrame),
    });
    const gain = number(audio.gain / 100, {style: "percent"});
    $("audio-gain-value").textContent = gain;
    $("audio-gain").setAttribute("aria-valuetext", gain);
    $("remove-audio").disabled = !!busy;
  }
}

function addIssue(source) {
  if (!source) return "film.missingSource";
  if (source.mediaType === "audio") return timelineFrames() > 0 ? "" : "film.needScene";
  if (cut.scenes.length >= sceneLimit) return "film.sceneCap";
  if (timelineFrames() >= frames(180)) return "film.durationCap";
  if (source.mediaType === "video") {
    const available = measuredFrames(source);
    if (available === null) return previewError || "film.previewLoading";
    if (available === 0) return "film.clipTooShort";
  }
  return "";
}

function previewBounds() {
  const {scene, audio, source} = picked() ?? {};
  const duration = durations.get(source?.id);
  if (!player || player.readyState === 0 || !duration) return null;
  const last = Math.ceil(duration / seconds(1) - 1e-7);
  let start = 0;
  let end = last;
  if (scene) {
    if (!validSceneRange(scene, source)) return null;
    start = scene.startFrame;
    end = Math.min(last, scene.endFrame);
  } else if (audio) {
    if (!validAudioRange(audio, source)) return null;
    start = audio.startFrame;
    end = Math.min(last, start + timelineFrames() - audio.offsetFrame);
  }
  return end > start ? {start, end, stop: Math.min(duration, seconds(end))} : null;
}

function showTransport(bounds) {
  $("preview-transport").hidden = !bounds;
  if (!bounds) return;
  $("preview-play").textContent = t(player.paused ? "film.play" : "film.pause");
  const input = $("preview-frame");
  const frame = Math.min(bounds.end - 1, Math.max(bounds.start, frames(player.currentTime)));
  input.min = bounds.start;
  input.max = bounds.end - 1;
  input.value = frame;
  const time = t("film.previewTime", {frame: number(frame), time: timecode(frame)});
  input.setAttribute("aria-valuetext", time);
  $("preview-time").textContent = time;
}

function constrainPreview(reset = false) {
  const bounds = previewBounds();
  if (!bounds) {
    if (player && !player.paused) player.pause();
  } else if (reset || player.currentTime < seconds(bounds.start) - 1e-6) {
    player.currentTime = seconds(bounds.start);
  } else if (player.currentTime >= bounds.stop) {
    player.pause();
    player.currentTime = seconds(bounds.end - 1);
  }
  showTransport(bounds);
}

let playbackTick = 0;
function trackPlayback() {
  cancelAnimationFrame(playbackTick);
  constrainPreview();
  if (player && !player.paused) playbackTick = requestAnimationFrame(trackPlayback);
}

function mountPreview(source) {
  if (player) player.pause();
  cancelAnimationFrame(playbackTick);
  player = null;
  const mount = $("preview-player");
  mount.replaceChildren();
  previewError = "";
  if (!source) return;
  const image = source.mediaType === "image";
  const media = element(image ? "img" : source.mediaType);
  if (image) {
    media.alt = source.name;
  } else {
    player = media;
    media.preload = "metadata";
    media.playsInline = true;
    media.addEventListener("loadedmetadata", () => {
      if (media !== player) return;
      if (!Number.isFinite(media.duration) || media.duration <= 0) {
        previewError = "film.previewError";
      } else {
        durations.set(source.id, media.duration);
      }
      constrainPreview(true);
      renderCut();
    });
    media.addEventListener("timeupdate", () => {
      if (media === player) constrainPreview();
    });
    media.addEventListener("play", trackPlayback);
    media.addEventListener("pause", () => {
      if (media !== player) return;
      cancelAnimationFrame(playbackTick);
      showTransport(previewBounds());
    });
  }
  media.addEventListener("error", () => {
    if (!media.isConnected) return;
    previewError = "film.previewError";
    renderPreview();
  });
  if (source.mediaType === "audio") {
    const symbol = element("span", "audio-symbol", mediaGlyphs.audio);
    symbol.setAttribute("aria-hidden", "true");
    mount.append(symbol);
  }
  mount.append(media);
  media.src = source.url;
}

function renderPreview() {
  const {source, scene, audio} = picked() ?? {};
  const identity = source ? `${selection.kind}:${selection.id ?? ""}:${source.url}` : "";
  if (identity !== previewIdentity) {
    previewIdentity = identity;
    mountPreview(source);
  }
  const composition = $("preview-composition");
  composition.dataset.ratio = cut.ratio;
  composition.dataset.kind = source?.mediaType ?? "";
  composition.hidden = !source || previewError === "film.previewError";
  $("preview-empty").hidden = !composition.hidden;
  $("preview-empty").textContent = t(previewError === "film.previewError" ? previewError
    : scene || audio ? "film.missingSource" : "film.previewEmpty");
  $("preview-label").textContent = source?.name ?? "";
  for (const [id, content] of [["preview-title-overlay", scene?.title], ["preview-subtitle-overlay", scene?.subtitle]]) {
    $(id).textContent = content ?? "";
    $(id).hidden = !content?.trim();
  }
  const use = $("use-source");
  use.hidden = selection?.kind !== "source" || !source;
  const problem = use.hidden ? "" : addIssue(source);
  const audioAction = cut.audio?.assetId === source?.id ? "film.viewAudio"
    : cut.audio ? "film.replaceAudio" : "film.useAudio";
  use.textContent = t(source?.mediaType === "audio" ? audioAction : "film.add");
  use.disabled = !!busy || !!problem || use.hidden;
  const waiting = player && !player.readyState ? "film.previewLoading" : "";
  const feedback = previewError === "film.previewError" ? (problem === previewError ? "" : problem)
    : previewError || problem || waiting;
  showStatus($("preview-feedback"), feedback, feedback !== "film.previewLoading");
  if (player) player.volume = audio ? audio.gain / 100 : 1;
  constrainPreview();
}

function renderControls() {
  const changed = dirty();
  const status = $("cut-state");
  status.dataset.state = changed ? "edited" : "";
  status.textContent = t(changed ? "film.unsaved" : revision ? "film.saved" : "film.new");
  $("film-fps").value = cut.fps;
  $("film-ratio").value = cut.ratio;
  const resolution = cut.resolution ?? "720p";
  $("film-resolution").value = resolution;
  $("film-fps").disabled = $("film-ratio").disabled = $("film-resolution").disabled = !!busy;
  const scale = resolution === "1080p" ? 1.5 : 1;
  const [width, height] = baseSizes[cut.ratio];
  $("film-output-size").textContent = `${width * scale} × ${height * scale}`;
  const problem = cutIssue();
  const save = $("save-cut");
  save.disabled = !!busy || !changed || !!problem || conflict;
  save.textContent = t(busy === "save" ? "film.saving" : busy === "reload" ? "film.reloading" : "film.save");
  const renderButton = $("export-cut");
  $("arm-cut").hidden = !revision || changed || !cut.scenes.length;
  $("arm-cut").href = "./publishing.html?video=next:edit:" + revision;
  renderButton.disabled = !!busy || changed || !revision || !cut.scenes.length || !!problem || conflict;
  renderButton.textContent = t(busy === "export" ? "film.rendering" : "film.export");
  $("reload-cut").hidden = !conflict;
  $("reload-cut").disabled = !!busy;
  const action = busy === "export" ? "film.renderProgress" : cutStatus?.key;
  const feedback = action || problem || (changed && cut.scenes.length ? "film.exportSave" : "");
  showStatus($("cut-message"), feedback, action ? !!cutStatus?.error : !!problem);
  $("film-editor").setAttribute("aria-busy", String(!!busy));
}

function renderExport() {
  const video = $("export-preview");
  $("export-downloads").hidden = !lastExport;
  video.hidden = !lastExport || exportPlaybackError;
  if (!lastExport) {
    if (video.hasAttribute("src")) {
      video.removeAttribute("src");
      video.load();
    }
    $("export-info").textContent = "";
    showStatus($("export-status"), invalidExport ? "film.exportInvalid" : "film.noExport", invalidExport);
    return;
  }
  if (video.src !== lastExport.url) {
    exportPlaybackError = false;
    video.src = lastExport.url;
    video.hidden = false;
  }
  $("export-info").textContent = t("film.exportInfo", {
    width: lastExport.width,
    height: lastExport.height,
    fps: lastExport.fps,
    duration: timecode(lastExport.frames, lastExport.fps),
    size: locale.bytes(lastExport.bytes),
  });
  const mp4 = $("download-film");
  mp4.href = lastExport.url;
  $("publish-cut").href = "./publishing.html?video=edit:" + lastExport.id;
  mp4.download = "film.mp4";
  const srt = $("download-subtitles");
  srt.hidden = !lastExport.subtitleUrl;
  if (lastExport.subtitleUrl) {
    srt.href = lastExport.subtitleUrl;
    srt.download = "subtitles.srt";
  } else {
    srt.removeAttribute("href");
  }
  const stale = lastExport.revision !== revision || dirty();
  showStatus($("export-status"), exportPlaybackError ? "film.exportPreviewError"
    : stale ? "film.previousExport" : "", exportPlaybackError);
}

function renderCut(fill = false) {
  renderControls();
  renderSequence();
  renderInspector(fill);
  renderPreview();
  renderExport();
}

function render(fill = false) {
  document.title = t("film.editor") + " | Simplibator Studio";
  $("project-label").textContent = project?.name ?? "";
  $("media-link").hidden = !project;
  $("characters-link").hidden = !project;
  $("characters-link").textContent=document.documentElement.lang==="uk"?"Персонажі та LoRA":"Characters & LoRA";
  $("video-link").hidden = !project;
  $("director-link").hidden = !project;
  $("film-load").hidden = opened;
  $("film-load-title").textContent = t(openError ? "film.openError" : "film.loading");
  $("retry-load").hidden = !openError || openError === "film.wrongProject";
  showStatus($("film-load-error"), openError, true);
  $("film-editor").hidden = !opened;
  if (!opened) return;
  renderSources();
  renderCut(fill);
}

async function openFilm() {
  busy = "load";
  openError = "";
  render();
  try {
    const data = await request("project");
    const record = data.project;
    if (!scope || record?.kind !== "film" || record.href !== scope || !isToken(record.id)
        || scope !== `/p/${record.id}/`) throw new Error("film.wrongProject");
    project = record;
    const [library, snapshot] = await Promise.all([request("film/sources"), request("film")]);
    sources = mapSources(library);
    applySnapshot(snapshot);
    opened = true;
  } catch (error) {
    openError = errorKey(error);
  } finally {
    busy = "";
    render(true);
  }
}

async function refreshSources() {
  if (busy || refreshing) return;
  refreshing = true;
  sourceError = "";
  renderSources();
  try {
    sources = mapSources(await request("film/sources"));
    if (!picked()) selection = null;
  } catch (error) {
    sourceError = errorKey(error);
  } finally {
    refreshing = false;
    render(true);
  }
}

function edited(fill = false) {
  if (!conflict) cutStatus = null;
  if (fill) renderSources();
  renderCut(fill);
}

function useSource() {
  const {source} = picked() ?? {};
  if (busy || selection?.kind !== "source" || addIssue(source)) return;
  if (source.mediaType === "audio") {
    if (cut.audio?.assetId !== source.id) {
      cut.audio = {assetId: source.id, startFrame: 0, offsetFrame: 0, gain: 100};
      cutStatus = conflict ? cutStatus : null;
    }
    select("audio", source.id);
    return;
  }
  const duration = source.mediaType === "image" ? Math.round(5 / seconds(1)) : measuredFrames(source);
  const endFrame = Math.min(duration, frames(180) - timelineFrames());
  const scene = {id: crypto.randomUUID().replaceAll("-", ""), assetId: source.id,
    startFrame: 0, endFrame, title: "", subtitle: ""};
  cut.scenes.push(scene);
  selection = {kind: "scene", id: scene.id};
  edited(true);
}

function moveScene(direction) {
  const {scene} = picked() ?? {};
  if (busy || !scene) return;
  const from = cut.scenes.indexOf(scene);
  const to = from + direction;
  if (to < 0 || to >= cut.scenes.length) return;
  [cut.scenes[from], cut.scenes[to]] = [cut.scenes[to], cut.scenes[from]];
  edited();
}

function removeScene() {
  const {scene} = picked() ?? {};
  if (busy || !scene) return;
  const index = cut.scenes.indexOf(scene);
  cut.scenes.splice(index, 1);
  const sibling = cut.scenes[Math.min(index, cut.scenes.length - 1)];
  selection = sibling ? {kind: "scene", id: sibling.id}
    : cut.audio ? {kind: "audio", id: cut.audio.assetId} : null;
  edited(true);
}

function removeAudio() {
  if (busy || !cut.audio) return;
  cut.audio = null;
  selection = cut.scenes[0] ? {kind: "scene", id: cut.scenes[0].id} : null;
  edited(true);
}

function changeFPS(fps) {
  if (busy || cut.fps === fps || !Object.hasOwn(rates, fps)) return;
  const old = cut.fps;
  const audioWasValid = cut.audio && validAudioRange(cut.audio, sources.get(cut.audio.assetId));
  const scale = value => Number.isSafeInteger(value) ? Math.round(seconds(value, old) / seconds(1, fps)) : value;
  cut.fps = fps;
  for (const scene of cut.scenes) {
    const hadRange = span(scene) > 0;
    scene.startFrame = scale(scene.startFrame);
    scene.endFrame = scale(scene.endFrame);
    if (hadRange) {
      const sourceEnd = measuredFrames(sources.get(scene.assetId));
      scene.endFrame = Math.min(Math.max(scene.startFrame + 1, scene.endFrame), sourceEnd ?? Infinity);
      if (scene.endFrame > 0) scene.startFrame = Math.min(scene.startFrame, scene.endFrame - 1);
    }
  }
  if (cut.audio) {
    cut.audio.startFrame = scale(cut.audio.startFrame);
    cut.audio.offsetFrame = scale(cut.audio.offsetFrame);
    if (audioWasValid && timelineFrames() > 0) cut.audio.offsetFrame = Math.min(cut.audio.offsetFrame, timelineFrames() - 1);
  }
  edited(true);
}

async function saveCut() {
  if (busy || conflict || !dirty() || cutIssue()) return;
  busy = "save";
  cutStatus = null;
  render();
  try {
    const data = await request("film", {expectedRevision: revision, cut});
    applySnapshot(data);
  } catch (error) {
    const key = errorKey(error);
    conflict = key === "film.conflict";
    cutStatus = {key, error: true};
  } finally {
    busy = "";
    render(true);
  }
}

async function reloadCut() {
  if (busy || !conflict || (dirty() && !window.confirm(t("film.reloadConfirm")))) return;
  busy = "reload";
  render();
  try {
    applySnapshot(await request("film"));
    cutStatus = {key: "film.reloaded"};
  } catch (error) {
    cutStatus = {key: errorKey(error), error: true};
  } finally {
    busy = "";
    render(true);
  }
}

async function exportCut() {
  if (busy || conflict || dirty() || !revision || !cut.scenes.length || cutIssue()) return;
  player?.pause();
  $("export-preview").pause();
  busy = "export";
  cutStatus = null;
  render();
  try {
    const data = await request("film/export", {revision});
    const artifact = readExport(data.export);
    if (!artifact || artifact.revision !== revision) throw new Error("film.exportInvalid");
    lastExport = artifact;
    invalidExport = false;
    cutStatus = {key: "film.exportReady"};
  } catch (error) {
    const key = errorKey(error, "film.exportError");
    conflict = key === "film.conflict";
    cutStatus = {key, error: true};
  } finally {
    busy = "";
    render();
  }
}

function togglePlayback() {
  const bounds = previewBounds();
  if (!bounds) return;
  if (!player.paused) {
    player.pause();
    return;
  }
  const current = player;
  previewError = "";
  showStatus($("preview-feedback"), "");
  if (current.currentTime >= seconds(bounds.end - 1)) current.currentTime = seconds(bounds.start);
  current.play().catch(() => {
    if (current !== player) return;
    previewError = "film.playError";
    renderPreview();
  });
}

function inputNumber(input) {
  return Number.isFinite(input.valueAsNumber) ? input.valueAsNumber : null;
}

for (const [id, key] of Object.entries(sceneInputs)) {
  $(id).addEventListener("input", event => {
    const {scene} = picked() ?? {};
    if (busy || !scene) return;
    const input = event.target;
    scene[key] = input.type === "number" ? inputNumber(input) : input.value;
    edited();
  });
}

for (const [id, key] of Object.entries(audioInputs)) {
  $(id).addEventListener("input", event => {
    if (busy || !cut.audio) return;
    cut.audio[key] = inputNumber(event.target);
    edited();
  });
}

$("retry-load").addEventListener("click", openFilm);
$("source-search").addEventListener("input", renderSources);
$("refresh-sources").addEventListener("click", refreshSources);
$("use-source").addEventListener("click", useSource);
$("move-earlier").addEventListener("click", () => moveScene(-1));
$("move-later").addEventListener("click", () => moveScene(1));
$("remove-scene").addEventListener("click", removeScene);
$("remove-audio").addEventListener("click", removeAudio);
$("soundtrack-item").addEventListener("click", () => { if (!busy && cut.audio) select("audio", cut.audio.assetId); });
$("film-ratio").addEventListener("change", event => {
  if (!busy && Object.hasOwn(baseSizes, event.target.value)) {
    cut.ratio = event.target.value;
    edited();
  }
});
$("film-resolution").addEventListener("change", event => {
  const resolution = event.target.value;
  if (busy || !resolutions.has(resolution)) return;
  if (resolution === "720p") delete cut.resolution;
  else cut.resolution = resolution;
  edited();
});
$("film-fps").addEventListener("change", event => changeFPS(event.target.value));
$("save-cut").addEventListener("click", saveCut);
$("reload-cut").addEventListener("click", reloadCut);
$("export-cut").addEventListener("click", exportCut);
$("preview-play").addEventListener("click", togglePlayback);
$("preview-frame").addEventListener("input", event => {
  if (!previewBounds()) return;
  player.pause();
  player.currentTime = seconds(event.target.valueAsNumber);
  showTransport(previewBounds());
});
$("export-preview").addEventListener("error", event => {
  if (lastExport && event.target.src === lastExport.url) {
    exportPlaybackError = true;
    renderExport();
  }
});
window.addEventListener("beforeunload", event => {
  if (opened && dirty()) {
    event.preventDefault();
    event.returnValue = "";
  }
});

initializeLanguage(locale, () => render(true));
openFilm();

import { initializeLanguage } from "./projects-i18n.mjs";
import { locale } from "./h3-access-i18n.mjs";

const t = locale.text;
const $ = id => document.getElementById(id);
const active = job => ["running", "cancelling"].includes(job?.state);

export function mailLink({to, subject, body}) {
  if (!/^[\w.+-]+@[\w.-]+$/.test(to) || /[\r\n]/.test(subject)) throw Error("error.response");
  return "mailto:" + to + "?subject=" + encodeURIComponent(subject) + "&body=" + encodeURIComponent(body);
}

function size(value) {
  if (value < 1024 ** 3) return locale.bytes(value);
  return new Intl.NumberFormat(locale.locale, {maximumFractionDigits: 2}).format(value / 1024 ** 3) + " GiB";
}

function renderPack(pack) {
  $("size").textContent = size(pack.bytes);
  $("destination").textContent = pack.destination;
  $("revision").textContent = pack.revision;
  $("digest").textContent = pack.digest;
  $("files").replaceChildren(...pack.files.map(file => {
    const row = document.createElement("li"), details = document.createElement("details");
    const name = document.createElement("summary"), sha = document.createElement("code"), info = document.createElement("p");
    name.textContent = file.name;
    sha.textContent = "SHA-256 · " + file.sha256;
    info.className = "meta";
    info.textContent = size(file.bytes) + " · " + t(file.present ? "present" : "missing");
    details.append(name, sha);
    row.append(details, info);
    return row;
  }));
}

function renderJob(job) {
  $("job").hidden = !job;
  $("install").hidden = active(job) || job?.state === "complete";
  if (!job) return;
  $("finish").hidden = job.state !== "complete";
  $("cancel").hidden = job.state !== "running";
  $("job-status").textContent = t(job.state);
  $("progress").hidden = !active(job);
  $("progress").max = job.total || 1;
  $("progress").value = job.done || 0;
  const counts = active(job) && job.total ? size(job.done || 0) + " / " + size(job.total) : "";
  $("current-file").textContent = [counts, job.name, job.downloadedBytes && size(job.downloadedBytes),
    job.error && t("error")].filter(Boolean).join(" · ");
}

export function actionFor(status, action, consent = false) {
  const body = {action, projectId: status.projectId, digest: status.pack.digest};
  if (action === "cancel") return body;
  if (action !== "install" || consent !== true) throw Error("Download consent required");
  return {...body, consent};
}

export function mount() {
  const projectId = location.pathname.match(/^\/p\/([a-f0-9]{32})\//)?.[1];
  let status, busy = false, timer;
  $("email").href = mailLink({
    to: "api@minimax.io", subject: "MiniMax H3 licensing - authorization request",
    body: "Dear MiniMax licensing team,\n\nI would like to download and use H3 locally with ComfyUI.\nApplicant: [name or organization]\nTerritory: [country]\nUse: [describe personal or commercial purpose]\nPlease confirm the applicable licensing requirements and any additional steps.\nThank you."
  });
  function render() {
    $("heading").textContent = t("heading");
    $("steps").hidden = !status;
    if (status) {
      renderPack(status.pack);
      renderJob(status.job);
    }
  }
  async function update(body) {
    if (busy || !projectId) return;
    busy = true;
    clearTimeout(timer);
    try {
      const response = await fetch("./api/h3", {mode:"same-origin", redirect:"error", cache:"no-store",
        ...(body && {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)})});
      if (!response.ok) throw Error();
      const data = await response.json();
      if (data.projectId !== projectId || !Array.isArray(data.pack?.files)) throw Error();
      status = data;
      $("notice").textContent = "";
      if (active(status.job)) timer = setTimeout(() => update(), 1500);
    } catch {
      status = null;
      $("notice").textContent = t("error");
    } finally {
      busy = false;
      render();
    }
  }
  $("install").onsubmit = event => {
    event.preventDefault();
    if (!status || busy || !$("install-consent").checked) return;
    $("install").reset();
    update(actionFor(status, "install", true));
  };
  $("cancel").onclick = () => update(actionFor(status, "cancel"));
  $("refresh").onclick = () => update();
  window.addEventListener("pagehide", () => {clearTimeout(timer); $("install").reset();});
  window.addEventListener("pageshow", e => {if (e.persisted) update();});
  initializeLanguage(locale, render);
  return update();
}
if (typeof document !== "undefined") mount();

import {createLocalizer, initializeLanguage} from "./projects-i18n.mjs";
import {projectPrefix} from "./project-context.mjs";

const terms = {
  title: ["Save videos to your phone", "Завантаж відео на телефон"],
  intro: ["Connect both devices to the same trusted network. Only the videos you choose will be available.",
    "Під’єднай обидва пристрої до однієї довіреної мережі. На телефоні будуть доступні лише вибрані відео."],
  videos: ["Project videos", "Відео проєкту"],
  picked: ["Selected videos", "Вибрані відео"],
  browse: ["Choose files from this computer", "Вибрати файли з комп’ютера"],
  back: ["Back to project videos", "До відео проєкту"],
  local: ["Local file · temporary copy", "Локальний файл · тимчасова копія"],
  phone_selection: ["Choose 1–12 MP4 or WebM videos.", "Вибери від 1 до 12 відео MP4 або WebM."],
  count: ["{n} of 12 selected · up to 8 GiB", "Вибрано {n} з 12 · до 8 ГіБ"],
  search: ["Search by title or version", "Знайти за назвою чи версією"],
  empty: ["Import an MP4 or WebM in the media library, or export a film.",
    "Імпортуй MP4 чи WebM у медіатеці або експортуй фільм."],
  noMatches: ["No videos match your search.", "За цим запитом відео не знайдено."],
  setup: ["Private access", "Приватний доступ"],
  instructions: ["Choose videos, then open access to get a QR code and a one-time code for one phone. Keep Studio running.",
    "Вибери відео та відкрий доступ. З’являться QR-код і одноразовий код для одного телефона. Залиш Studio увімкненою."],
  network: ["Computer’s local IP address", "Локальна IP-адреса комп’ютера"],
  noNetwork: ["Connect to a local network and reload.", "Під’єднайся до локальної мережі й онови сторінку."],
  start: ["Open access for 15 minutes", "Відкрити доступ на 15 хвилин"],
  preparing: ["Preparing copies…", "Готую копії…"],
  waiting: ["Connect a phone", "Підключи телефон"],
  scan: ["Scan the QR code or type the address in your phone browser. Enter this code once.",
    "Відскануй QR-код або введи адресу в браузері телефона. Введи цей одноразовий код."],
  certificate: ["Studio uses a temporary certificate. Before entering the code, compare its SHA-256 fingerprint with the one below. If you cannot verify it, stop.",
    "Studio використовує тимчасовий сертифікат. Перед введенням коду звір його відбиток SHA-256 з наведеним нижче. Якщо перевірити не вдається, зупинись."],
  paired: ["Phone connected", "Телефон підключено"],
  pairedHint: ["Tap Download under each video on the phone. Wait for downloads to finish before closing access.",
    "Натисни «Завантажити» під кожним відео на телефоні. Дочекайся завершення завантажень перед закриттям доступу."],
  stop: ["Close access now", "Закрити доступ зараз"],
  closed: ["Access closed. To reconnect, start a new transfer.", "Доступ закрито. Для повторного підключення відкрий його знову."],
  trouble: ["Phone can’t connect?", "Телефон не підключається?"],
  troubleshooting: ["Use a trusted private network without guest isolation. Windows may block incoming connections on a public network. Keep the firewall on. If needed, allow only the displayed TCP port on a private network for this transfer. Five wrong codes close access.",
    "Використовуй довірену приватну мережу без ізоляції гостей. У загальнодоступній мережі Windows може блокувати підключення. Залиш брандмауер увімкненим. За потреби дозволь лише показаний в адресі TCP-порт у приватній мережі на час передачі. Після п’яти хибних кодів доступ закриється."],
  director: ["Director export", "Експорт режисера"], edit: ["Film export", "Експорт фільму"],
  video: ["Video", "Відео"], take: ["Take", "Дубль"], import: ["Import", "Імпорт"],
  phone_size: ["Select up to 8 GiB.", "Вибери файли загальним розміром до 8 ГіБ."],
  phone_stale: ["A file changed or is missing. Refresh the list.", "Файл змінено або відсутній. Онови список."],
  phone_busy: ["A transfer is already in progress. Refresh the page.", "Передача вже триває. Онови сторінку."],
  phone_io: ["Check free disk space, the selected files and the network.", "Перевір вільне місце на диску, вибрані файли та мережу."],
  phone_packages: ["Install the optional phone transfer dependencies.", "Встанови компоненти для передачі на телефон."],
  recovery_workspace: ["Transfers are off in recovery mode.", "У режимі відновлення передачу вимкнено."],
};
const catalog = index => Object.fromEntries(Object.entries(terms).map(([key, pair]) => [key, pair[index]]));
const locale = createLocalizer({en: catalog(0), uk: catalog(1)});
const t = locale.text, $ = id => document.getElementById(id);
let data, session, deadline, busy = true, error = "", notice = "", polling = false;
let selected = new Set(), files = [];

async function api(action, body = {}) {
  const upload = action === "files";
  const response = await fetch(projectPrefix + "/api/phone/" + action, {
    method: "POST", cache: "no-store", referrerPolicy: "same-origin",
    headers: {"Content-Type": upload ? "application/octet-stream" : "application/json"},
    body: upload ? body : JSON.stringify(body),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.code);
  return result;
}

function populate() {
  const query = $("filter").value.trim().toLowerCase();
  const list = $("videos");
  list.replaceChildren();
  const rows = session?.videos ?? (files.length ? files.map((file, i) => ({
    name: file.name, kind: "local", key: "local:" + i, bytes: file.size, format: file.name.split(".").pop(),
  })) : data?.videos || []);
  for (const row of rows) {
    if (!(row.name + " " + row.key).toLowerCase().includes(query)) continue;
    const label = document.createElement("label");
    label.className = "kind-choice";
    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = selected.has(row.key);
    box.disabled = busy || !!session || !!files.length || (!box.checked && selected.size === 12);
    box.onchange = () => {
      if (box.checked) selected.add(row.key);
      else selected.delete(row.key);
      for (const other of list.querySelectorAll("input")) other.disabled = !other.checked && selected.size === 12;
      update();
    };
    const title = document.createElement("strong"), meta = document.createElement("small");
    title.textContent = row.name;
    meta.textContent = row.kind === "local" ? t("local")
      : [t(row.kind), row.format.toUpperCase(), row.key.split(":")[1].slice(0, 8)].join(" · ");
    const info = document.createElement("span"), size = document.createElement("small");
    info.append(title, meta);
    size.textContent = row.bytes ? locale.bytes(row.bytes) : "";
    label.append(box, info, size);
    list.append(label);
  }
  $("empty").textContent = !data || list.childElementCount ? "" : t(data.videos.length ? "noMatches" : "empty");
}

function update() {
  const n = session?.videos.length ?? (files.length || selected.size);
  $("count").textContent = t("count", {n});
  $("start").disabled = busy || !n || !$("host").value;
  $("browse").disabled = $("clear").disabled = busy || !data;
  $("start").textContent = t(busy && data ? "preparing" : "start");
  $("stop").disabled = busy;
  $("feedback").textContent = t(error || notice);
  $("feedback").classList.toggle("is-error", !!error);
  $("retry").hidden = !error || busy;
}

function clock() {
  const left = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
  $("clock").textContent = [Math.floor(left / 60), left % 60].map(n => String(n).padStart(2, "0")).join(":");
}

function render() {
  document.title = t("title") + " | Simplibator Studio";
  $("project").textContent = data?.project.kind === "legacy" ? t("project.legacyName") : data?.project.name || "";
  $("setup").hidden = !!session;
  $("active").hidden = !session;
  $("invite").hidden = !session?.pin;
  $("paired").hidden = !session?.paired;
  $("state").textContent = t(session?.paired ? "paired" : "waiting");
  $("heading").textContent = t(session || files.length ? "picked" : "videos");
  $("sources").hidden = !!session;
  $("clear").hidden = !files.length;
  $("filter").hidden = !!session || !!files.length;
  $("host").disabled = busy || !data?.hosts.length;
  $("network-warning").hidden = !data || !!data.hosts.length;
  if (session?.pin) $("qr").src = session.qr;
  else $("qr").removeAttribute("src");
  $("pin").textContent = session?.pin?.replace(/(.{4})/, "$1 ") || "";
  $("url").textContent = session?.url || "";
  $("fingerprint").textContent = session?.fingerprint || "";
  if (session) clock();
  populate();
  update();
}

function setSession(next) {
  if (next) {
    selected = new Set(next.videos.map(row => row.key));
    files = [];
    $("filter").value = "";
    deadline = Date.now() + next.seconds * 1000;
    notice = "";
  } else if (session) {
    selected.clear();
    notice = "closed";
  }
  session = next;
}

async function action(name) {
  busy = true;
  error = notice = "";
  render();
  try {
    if (name === "list") {
      data = await api("list");
      $("host").replaceChildren(...data.hosts.map(ip => new Option(ip, ip)));
      selected.clear();
      files = [];
      setSession((await api("status")).session);
    } else if (name === "start" && files.length) {
      const manifest = {host: $("host").value, files: files.map(f => ({name: f.name, bytes: f.size}))};
      const body = new Blob([JSON.stringify(manifest) + "\n", ...files]);
      setSession((await api("files", body)).session);
    } else {
      const body = name === "start" ? {keys: [...selected], host: $("host").value} : {id: session.id};
      setSession((await api(name, body)).session);
    }
  } catch (e) {
    error = ({phone_network: "noNetwork", social_source: "phone_stale", phone_missing: "closed"})[e.message]
      || (Object.hasOwn(terms, e.message) ? e.message : "error.request");
  } finally {
    busy = false;
    render();
  }
}

async function refresh() {
  if (polling || busy || !session) return;
  const previous = session;
  polling = true;
  try {
    const next = (await api("status")).session;
    if (busy || session !== previous) return;
    if (error === "error.unavailable") error = "";
    setSession(next);
    if (!next || next.id !== previous.id || next.paired !== previous.paired) render();
    else update();
  } catch {
    if (!busy && session === previous) { error = "error.unavailable"; update(); }
  } finally {
    polling = false;
  }
}

$("browse").onclick = () => $("files").click();
$("files").onchange = () => {
  const chosen = Array.from($("files").files);
  $("files").value = "";
  if (!chosen.length) return;
  selected.clear();
  $("filter").value = "";
  error = notice = "";
  if (chosen.length > 12 || chosen.some(f => !/\.(mp4|webm)$/i.test(f.name) || f.size < 16)) error = "phone_selection";
  else if (chosen.reduce((total, f) => total + f.size, 0) > 8 * 1024 ** 3) error = "phone_size";
  files = error ? [] : chosen;
  render();
};
$("clear").onclick = () => { files = []; error = notice = ""; render(); };
$("start").onclick = () => action("start");
$("stop").onclick = () => action("stop");
$("retry").onclick = () => action("list");
$("filter").oninput = populate;
initializeLanguage(locale, render);
action("list");
setInterval(() => { if (session) clock(); }, 1000);
setInterval(refresh, 2500);

import {createLocalizer, initializeLanguage} from "./projects-i18n.mjs";
import {origin, phoneInvitation} from "./join-phone.mjs";

const terms = {
  deviceGate:["Check your phone","Перевір телефон"],
  deviceCheck:["Enter the code shown in the viewer on your own phone within two minutes. Reject unexpected requests. Only this browser will be trusted for this PC link, for up to eight hours.",
    "Протягом двох хвилин введи код з екрана перегляду на своєму телефоні. Відхиляй несподівані запити. Довіра діє лише для цього браузера до відключення ПК, максимум вісім годин."],
  deviceLabel:["Device code from phone","Код пристрою з телефона"],
  allowDevice:["Trust this browser","Довіряти цьому браузеру"],
  rejectDevice:["Reject","Відхилити"],
  deviceTrusted:["Browser verified for this PC link. Disconnect the PC to forget it.","Браузер підтверджено. Щоб скасувати довіру, відключи ПК."],
  deviceWait:["A new phone must show a device code. Return here to enter it before sharing.","На новому телефоні з’явиться код пристрою. Повернися сюди, щоб ввести його перед відкриттям доступу."],
  deviceFailed:["Code incorrect or expired. Reconnect the phone.","Код хибний або прострочений. Підключи телефон ще раз."],
  title:["My PC in Simplibator HUB","Мій ПК у Simplibator HUB"],
  intro:["Watch and download selected media on your phone. Keep Studio running on this PC.",
    "Переглядай і завантажуй вибрані матеріали на телефоні. Залиш Studio запущеною на цьому ПК."],
  pilotLabel:["Private pilot and local testing (legacy)","Приватний пілот і локальна перевірка (попередній режим)"],
  joinIntro:["Select projects. Sign in with your verified account on the website. After downloading Studio, copy the PC code here.",
    "Вибери проєкти. Увійди на сайті у свій підтверджений акаунт. Після завантаження Studio скопіюй сюди код ПК."],
  ticket:["One-time PC code · 32 characters","Одноразовий код ПК · 32 символи"],
  relayInfo:["Only use a code from your own account. Encrypted transfers use TURN. The relay sees network addresses and mobile data charges may apply.",
    "Бери код лише зі свого акаунта. Зашифровані файли передаються через TURN. Ретранслятор бачить мережеві адреси. Можлива плата за мобільний трафік."],
  installText:["Phone access needs WebRTC. Download and install the components from PyPI on this PC. This can take up to 3 minutes.",
    "Для доступу з телефона потрібен WebRTC. Завантаж і встанови компоненти з PyPI на цей ПК. Це може тривати до 3 хвилин."],
  prepare:["Install WebRTC from PyPI","Встановити WebRTC з PyPI"],
  preparing:["Installing WebRTC…","Встановлюю WebRTC…"],
  prepareError:["Installation not confirmed. Check your connection and refresh this page.",
    "Встановлення не підтверджено. Перевір інтернет і онови сторінку."],
  joinError:["Could not connect. Check the website, your PC code and the selected projects.",
    "Не вдалося підключитися. Перевір сайт, код ПК й вибрані проєкти."],
  webSession:["Your phone can view the selected library without editing projects.",
    "На телефоні можна переглядати вибрану медіатеку без редагування проєктів."],
  sendInfo:["Create a one-time invitation for your phone and send the link and six digits to your verified email. Keep both private.",
    "Створи одноразове запрошення для телефона й надішли посилання та шість цифр на свою підтверджену пошту. Збережи їх у таємниці."],
  invite:["Create QR code and send email","Створити QR-код і надіслати лист"],
  inviting:["Creating invitation…","Створюю запрошення…"],
  scan:["Scan the QR code or open the link on your phone. Enter the six digits there.",
    "Відскануй QR-код або відкрий посилання на телефоні. Введи там шість цифр."],
  qrLabel:["One-time phone invitation QR code","QR-код одноразового запрошення для телефона"],
  manual:["Show link for manual entry","Показати посилання для ручного введення"],
  expires:["Time left","Залишилося"],
  mailed:["Email accepted for delivery.","Поштовий сервер прийняв лист."],
  notMailed:["Email delivery wasn’t confirmed. Use the QR code or link here.",
    "Надсилання листа не підтверджено. Скористайся QR-кодом або посиланням тут."],
  expired:["Invitation expired.","Термін запрошення минув."],
  hide:["Hide invitation","Сховати запрошення"],
  inviteError:["Invitation not confirmed. Check your email and connection.",
    "Запрошення не підтверджено. Перевір пошту й підключення."],
  pilot:["For phone access, keep Studio and the private Hub gateway running on this PC. For local testing, use a test account and sample projects with mobile access off.",
    "Для доступу з телефона залиш Studio й приватний шлюз Hub запущеними на цьому ПК. Для локальної перевірки використовуй тестовий акаунт і пробні проєкти з вимкненим мобільним доступом."],
  scope:["Video library","Відеотека"], all:["Select all","Вибрати всі"], none:["Clear selection","Зняти вибір"],
  only:["Include saved versions, imports, takes and exports, even if unpublished. New projects stay private until selected.",
    "Доступні збережені версії, імпорти, дублі й експорти, зокрема неопубліковані. Нові проєкти треба вибрати окремо."],
  off:["Link this PC","Підключити цей ПК"],online:["Connected to Simplibator HUB","Підключено до Simplibator HUB"],
  reconnecting:["Reconnecting…","Відновлюю зв’язок…"],connecting:["Connecting…","Підключення…"],
  instructions:["Select projects and open local Simplibator HUB on this PC. For mobile access, choose “Get PC code”. Enter owner and the PC code here, enable mobile access and confirm downloads. For local testing, sign in, choose “Link Studio PC” and use your test account and code.",
    "Вибери проєкти й відкрий локальний Simplibator HUB на цьому ПК. Для телефона натисни «Отримати код ПК». Введи тут акаунт owner і код ПК, увімкни мобільний доступ і підтвердь завантаження. Для локальної перевірки увійди в Hub, натисни «Підключити ПК зі Studio» й введи тестовий акаунт і код."],
  open:["Open local Simplibator HUB ↗","Відкрити локальний Simplibator HUB ↗"],
  name:["Hub account","Акаунт Hub"],code:["One-time PC code","Одноразовий код ПК"],
  mobile:["Allow mobile access for this link. Encrypted transfers use the TURN relay and may use mobile data. Connection servers see network addresses.",
    "Дозволяю мобільний доступ для цього підключення. Зашифровані файли передаються через TURN і можуть витрачати мобільний трафік. Сервери з’єднання бачать мережеві адреси."],
  extras:["Optional downloads","Додаткові завантаження"],
  tracks:["Finished soundtracks (MP3, WAV)","Готові звукові доріжки (MP3, WAV)"],
  games:["Images from game projects","Зображення з ігрових проєктів"],
  noStems:["Project files and individual stems stay on this PC.","Файли проєктів і окремі аудіодоріжки залишаються на ПК."],
  videosOnly:["Videos only","Лише відео"],
  confirm:["Allow downloads of current and future videos and the extras selected above from these projects while linked. Preview limits apply.",
    "Дозволяю завантажувати наявні й майбутні відео та вибрані додаткові матеріали цих проєктів на час підключення. Обмеження перегляду діють."],
  previews:["Video access","Доступ до відео"],
  previewHelp:["Limit a saved video to a smaller preview of up to 30 seconds. This blocks downloads of the original through Hub until you restore access, even after reconnecting.",
    "Заміни оригінал у Hub на зменшену копію тривалістю до 30 секунд. Завантаження оригіналу через Hub буде заблоковане до відновлення доступу, навіть після повторного підключення."],
  previewNote:["Refresh the list on your phone after changes. Copies already received cannot be recalled.",
    "Після змін онови список на телефоні. Уже отримані копії відкликати неможливо."],
  project:["Project","Проєкт"], video:["Saved video","Збережене відео"],
  pickProject:["Choose a project","Вибери проєкт"], pickVideo:["Choose a video","Вибери відео"],
  refresh:["Refresh list","Оновити список"], empty:["No saved videos","Збережених відео немає"],
  protect:["Limit to preview","Залишити лише прев’ю"], restore:["Restore original downloads","Відновити доступ до оригіналу"],
  preview:["Preview only","Лише прев’ю"], original:["Original allowed","Оригінал дозволено"],
  confirmRestore:["Allow original downloads of “{title}” from “{project}” whenever this project is shared in Hub?",
    "Дозволити завантажувати оригінал «{title}» з проєкту «{project}», коли доступ до нього відкрито в Hub?"],
  loading:["Loading videos…","Завантажую список відео…"], saving:["Updating access…","Оновлюю доступ…"],
  saved:["Access updated. Refresh the list on your phone.","Доступ змінено. Онови список на телефоні."],
  choiceError:["Could not confirm access. Refresh the list before trying again.","Не вдалося перевірити доступ. Онови список і повтори спробу."],
  requests:["Stem requests","Запити на окремі аудіодоріжки"],
  requestHelp:["Acknowledge a request to clear it from this list. No files are sent.",
    "Познач запит як прочитаний, щоб прибрати його зі списку. Файли не надсилаються."],
  ack:["Mark as read","Позначити як прочитаний"],
  ackError:["Could not clear the request. Try again.","Не вдалося прибрати запит. Повтори спробу."],
  connect:["Connect selected projects","Підключити вибрані проєкти"],
  session:["Keep Studio running. The library travels directly over WebRTC.",
    "Залиш Studio увімкненою. Відеотека передається напряму через WebRTC."],
  mobileSession:["Read-only web access is on. For first sign-in, in Simplibator HUB on this PC choose “Get phone code”. Enter the 12-digit code within 5 minutes and create your username and password. Use them next time.",
    "Вебперегляд увімкнено. Для першого входу у Simplibator HUB на цьому ПК натисни «Отримати код телефона». Введи 12-значний код протягом 5 хвилин та створи логін і пароль. Надалі входь за ними."],
  relay:["Check the trusted mobile relay configuration on this PC and request a new code.",
    "Перевір налаштування довіреного ретранслятора на цьому ПК й отримай новий код."],
  stop:["Disconnect this PC","Від’єднати цей ПК"],
  revoked:["Access revoked","Доступ відкликано"],
  denied:["Get a new PC code in Hub. For a phone, enter owner, enable mobile access and confirm downloads.",
    "Отримай новий код ПК у Hub. Для телефона введи owner, увімкни мобільний доступ і підтвердь завантаження."],
  packages:["The optional WebRTC components are missing.","Відсутні додаткові компоненти WebRTC."],
  offline:["The local pilot is offline. Check that Simplibator HUB is running.","Локальний пілот недоступний. Перевір, чи запущений Simplibator HUB."],
};
const catalog = i => Object.fromEntries(Object.entries(terms).map(([k, v]) => [k, v[i]]));
const locale = createLocalizer({en:catalog(0), uk:catalog(1)});
const t = locale.text, $ = id => document.getElementById(id);
let projects = [], selected = new Set(), status, busy = true, failure = "", revision = 0;
const active = () => ["online","reconnecting","connecting"].includes(status?.state);
const projectName = p => p.kind === "legacy" ? t("project.legacyName") : p.name;
let project = "", video = "", choices = [], note = "", loading = false, saving = false;
let acknowledging = false, ackError = false, requestView = "", preparing = false;
const phone = phoneInvitation($, t, call);
const ready = () => status && !active() && !busy;
const webSupported = () => typeof status?.remote === "boolean" && typeof status.needsPackages === "boolean";
const canJoin = () => ready() && webSupported() && !status.needsPackages && selected.size > 0 &&
  /^[a-zA-Z0-9_-]{32}$/.test($("ticket").value) && $("webConsent").checked;

async function call(action, body = {}) {
  const res = await fetch("/api/hub-videos/" + action, {method:"POST",referrerPolicy:"same-origin",
    mode:"same-origin", cache:"no-store", redirect:"error",
    signal:AbortSignal.timeout(action === "prepare" ? 180000 : 30000),
    headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
  const data = await res.json();
  if (!res.ok) throw Error(data.code);
  return data;
}

function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

function option(value, text) {
  const node = element("option", text);
  node.value = value;
  return node;
}

function previewControls() {
  const item = choices.find(row => row.key === video);
  const locked = loading || saving;
  $("project").disabled = locked || !projects.length;
  $("video").disabled = locked || !choices.length;
  $("reload").disabled = locked || !project;
  $("access").textContent = item ? t(item.preview ? "preview" : "original") : "";
  $("protect").hidden = !!item?.preview;
  $("restore").hidden = !item?.preview;
  $("protect").disabled = $("restore").disabled = locked || !item;
  $("previewStatus").className = note === "choiceError" ? "status-text is-error" : "status-text";
  $("previewStatus").textContent = t(saving ? "saving" : loading ? "loading" : note);
}

// Keep the editor independent from connection polling and project sharing grants.
function editor() {
  $("project").replaceChildren(option("", t("pickProject")), ...projects.map(p => option(p.id, projectName(p))));
  $("project").value = project;
  const empty = project && !choices.length && !loading && !note;
  $("video").replaceChildren(option("", t(empty ? "empty" : "pickVideo")));
  for (const row of choices) {
    const ref = row.key.split(":").at(-1).slice(0, 8);
    $("video").append(option(row.key, [row.title, ref, t(row.preview ? "preview" : "original")].join(" · ")));
  }
  $("video").value = video;
  previewControls();
}

async function loadChoices() {
  if (loading || saving) return;
  const next = $("project").value;
  if (project !== next) video = "";
  project = next;
  choices = [];
  note = "";
  loading = !!project;
  editor();
  if (!project) return;
  try {
    const {items} = await call("choices", {project});
    choices = items.filter(item => typeof item?.key === "string" && item.key &&
      typeof item.title === "string" && typeof item.preview === "boolean");
    if (!choices.some(item => item.key === video)) video = "";
  } catch {
    video = "";
    note = "choiceError";
  } finally {
    loading = false;
    editor();
  }
}

async function access(restore) {
  const item = choices.find(row => row.key === video);
  const source = projects.find(p => p.id === project);
  if (loading || saving || !source || !item || item.preview !== restore) return;
  if (restore && !window.confirm(t("confirmRestore", {title:item.title, project:projectName(source)}))) return;
  saving = true;
  previewControls();
  try {
    const result = await call(restore ? "restore" : "protect", {project, key:item.key, confirm:true});
    if (result.ok !== true) throw Error();
    item.preview = !restore;
    note = "saved";
  } catch {
    choices = [];
    note = "choiceError";
  } finally {
    saving = false;
    editor();
  }
}

function requests() {
  const rows = active() && Array.isArray(status.requests) ? status.requests : [];
  const signature = JSON.stringify([locale.locale, status?.id, rows, acknowledging, ackError]);
  if (signature === requestView) return;
  requestView = signature;
  $("requests").hidden = !rows.length;
  $("requestError").textContent = ackError ? t("ackError") : "";
  $("requestList").replaceChildren();
  for (const row of rows) {
    const entry = document.createElement("article");
    const details = document.createElement("div");
    details.append(element("strong", row.title), element("small", row.projectName));
    const button = element("button", t("ack"));
    button.className = "action action-secondary action-compact";
    button.type = "button";
    button.disabled = acknowledging;
    const id = status.id;
    button.onclick = () => acknowledge(id, row);
    entry.append(details, button);
    $("requestList").append(entry);
  }
}

async function acknowledge(id, {project, key}) {
  if (busy || acknowledging || !active() || id !== status.id) return;
  acknowledging = true;
  ackError = false;
  revision++;
  requests();
  try {
    if ((await call("ack", {id, project, key})).ok !== true) throw Error();
    if (id === status.id) status.requests = status.requests.filter(row => row.project !== project || row.key !== key);
  } catch { ackError = id === status?.id; }
  finally {
    acknowledging = false;
    requests();
  }
}

function controls() {
  const mobile = $("mobile").checked;
  $("extras").hidden = !mobile;
  $("extras").disabled = !mobile || busy;
  if (!mobile) $("tracks").checked = $("games").checked = false;
  $("connect").disabled = !ready() || !selected.size || !$("consent").checked ||
    !$("account").value.trim() || !$("code").value.trim();
  $("all").disabled = busy || active() || !projects.length;
  $("all").textContent = t(selected.size === projects.length && projects.length ? "none" : "all");
  $("stop").disabled = busy;
  $("install").hidden = !status?.needsPackages;
  $("prepare").disabled = !ready();
  $("webExtras").disabled = $("ticket").disabled = $("webConsent").disabled = busy;
  $("join").disabled = !canJoin();
}

let requestId = "";
function render() {
  const linked = active();
  const nextId = linked && status?.trust?.request || "";
  if (nextId !== requestId) $("deviceCode").value = "";
  requestId = nextId;
  $("deviceGate").hidden = !requestId;
  $("deviceState").hidden = !linked || !status?.trust || !!requestId;
  $("deviceState").textContent = t(status?.trust?.trusted ? "deviceTrusted" : "deviceWait");
  $("state").textContent = t(preparing ? "preparing" : busy ? "connecting" : status?.state || "off");
  $("website").hidden = linked || !webSupported();
  $("pilotPanel").hidden = !status || (linked && !!status.remote);
  if (linked && !status.remote && $("linked").hidden) $("pilotPanel").open = true;
  $("pilotHelp").hidden = linked;
  $("open").href = "http://127.0.0.1:8211/";
  $("link").hidden = linked;
  $("instructions").hidden = linked;
  $("linked").hidden = !linked;
  $("session").textContent = t(status?.remote ? "webSession" : status?.mobile ? "mobileSession" : "session");
  phone.sync(status, busy || !!failure);
  $("permissions").hidden = !status?.mobile;
  $("permissions").textContent = ["tracks","games"].filter(key => status?.[key]).map(key => t(key)).join(" · ") || t("videosOnly");
  requests();
  $("owner").textContent = status?.remote ? origin : status?.account || "";
  $("error").textContent = t(failure);
  const list = $("projects");
  list.replaceChildren();
  for (const p of projects) {
    const row = document.createElement("label");
    row.className = "kind-choice";
    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = selected.has(p.id);
    box.disabled = busy || linked;
    box.onchange = () => {
      if (box.checked) selected.add(p.id); else selected.delete(p.id);
      $("webConsent").checked = $("consent").checked = false;
      controls();
    };
    const title = element("strong", projectName(p));
    row.append(box,title);
    list.append(row);
  }
  controls();
}

async function act(name, remote = false) {
  if ((busy && name !== "status") || (name === "connect" && (active() || (remote && !canJoin())))) return;
  busy = true;
  revision++;
  failure = "";
  ackError = false;
  render();
  try {
    if (name === "status") {
      projects = (await (await fetch("/api/projects")).json()).projects;
    }
    const body = remote ? {projects:[...selected], account:"owner", remote:true, mobile:true,
      code:$("ticket").value, tracks:$("webTracks").checked, games:$("webGames").checked, confirm:true}
      : name === "connect" ? {projects:[...selected], account:$("account").value.trim(),
      code:$("code").value.trim(), confirm:$("consent").checked,
      ...($("mobile").checked ? {mobile:true, tracks:$("tracks").checked, games:$("games").checked} : {})}
      : name === "disconnect" ? {id:status.id} : {};
    $("ticket").value = $("code").value = "";
    status = await call(name, body);
    if (name === "status") {
      const excluded = new Set(status.excluded || []);
      projects = projects.filter(row => !excluded.has(row.id));
      editor();
    }
    selected = new Set(active() ? status.projects : []);
  } catch (e) {
    failure = remote ? "joinError" : ["denied", "packages", "relay"].includes(e.message) ? e.message : "offline";
    if (name === "connect") {
      try {
        status = await call("status");
        if (active()) { selected = new Set(status.projects); failure = ""; }
      } catch { status = null; failure = "error.unavailable"; }
    }
  } finally {
    busy = false;
    $("code").value = "";
    $("mobile").checked = false;
    $("webConsent").checked = $("consent").checked = false;
    $("webTracks").checked = $("webGames").checked = false;
    render();
  }
}

$("prepare").onclick = async () => {
  if (!ready() || !webSupported() || !status.needsPackages) return;
  busy = preparing = true;
  failure = "";
  $("webConsent").checked = false;
  render();
  try {
    if ((await call("prepare", {confirm:true})).ok !== true) throw Error();
    status.needsPackages = false;
  } catch { failure = "prepareError"; }
  finally { busy = preparing = false; render(); }
};
$("website").onsubmit = e => { e.preventDefault(); if (canJoin()) return act("connect", true); };
$("website").oninput = e => {
  if (e.target !== $("webConsent")) $("webConsent").checked = false;
  controls();
};
async function confirmDevice(reject) {
  if (busy || !requestId || !active()) return;
  const code = reject ? "" : $("deviceCode").value.replace(/[ -]/g,"").toLowerCase();
  if (!reject && !/^[a-f0-9]{16}$/.test(code)) {
    $("deviceCode").focus();
    return;
  }
  busy = true;
  revision++;
  $("deviceCode").value = "";
  try {
    await call("authorize-phone", {id:status.id,request:requestId,code});
    failure = "";
  } catch { failure = "deviceFailed"; }
  try { status = await call("status"); } catch { failure = "error.unavailable"; }
  busy = false;
  render();
}
$("deviceForm").onsubmit = event => {event.preventDefault();return confirmDevice(false);};
$("rejectDevice").onclick = () => confirmDevice(true);
function hideSecrets() {
  $("deviceCode").value = "";
  phone.clear();
  $("ticket").value = $("code").value = "";
  $("webConsent").checked = $("consent").checked = false;
  controls();
}
window.addEventListener("pagehide", hideSecrets);
document.addEventListener?.("visibilitychange", () => { if (document.hidden) hideSecrets(); });
$("link").onsubmit = e => { e.preventDefault(); if (!$("connect").disabled) act("connect"); };
$("link").oninput = e => {
  if (e.target !== $("consent")) $("consent").checked = false;
  controls();
};
$("stop").onclick = () => act("disconnect");
$("all").onclick = () => {
  selected = selected.size === projects.length ? new Set() : new Set(projects.map(p => p.id));
  $("webConsent").checked = $("consent").checked = false;
  render();
};
$("project").onchange = $("reload").onclick = loadChoices;
$("video").onchange = () => {
  if (loading || saving) return;
  video = $("video").value;
  note = "";
  previewControls();
};
$("protect").onclick = () => access(false);
$("restore").onclick = () => access(true);
initializeLanguage(locale, () => { render(); editor(); });
act("status");
setInterval(async () => {
  if (!active() || busy || acknowledging) return;
  const before = revision;
  try {
    const next = await call("status");
    if (before !== revision) return;
    status = next;
    failure = "";
    selected = new Set(active() ? next.projects : []);
    if (!active()) $("webConsent").checked = $("consent").checked = false;
    render();
  } catch {
    if (before === revision) { failure = "error.unavailable"; render(); }
  }
}, 3500);

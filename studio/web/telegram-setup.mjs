// Optional desktop pairing. The only automatic request is a local status check.
const labels = {
  status: ["Checking this workspace…", "Перевіряємо робочий простір…"],
  waiting: ["Waiting for Telegram…", "Чекаємо на відповідь Telegram…"],
  intro: ["1 · Create a dedicated bot", "1 · Створіть окремого бота"],
  create: ["Open the verified @BotFather in Telegram", "Відкрийте офіційний @BotFather у Telegram"],
  steps: ["Tap Start and send /newbot. Choose a display name, then a unique username ending in bot. Copy the API token from BotFather into the field below.",
    "Натисніть «Розпочати» й надішліть /newbot. Виберіть назву, потім унікальне ім’я користувача із закінченням bot. Скопіюйте токен API з відповіді BotFather в поле нижче."],
  secret: ["Keep this token private. Anyone with it can control the bot. If exposed, revoke it in BotFather.",
    "Тримайте токен у секреті. Він дає доступ до керування ботом. Якщо його побачив хтось інший, відкличте токен у BotFather."],
  token: ["Bot token", "Токен бота"],
  consent: ["I created this bot just for Studio. Allow Studio to check it with Telegram and read recent bot updates once per check to match my private chat.",
    "Я створив цей бот лише для Studio. Дозволяю перевірити його в Telegram і під час кожної ручної перевірки один раз прочитати останні події бота, щоб знайти мій особистий чат."],
  check: ["Check bot", "Перевірити бота"],
  private: ["2 · Open your private chat", "2 · Відкрийте особистий чат"],
  start: ["Open this bot and tap Start in Telegram. If the command does not appear, send the full line below in that private chat. This step expires in 5 minutes.",
    "Відкрийте бота й натисніть «Розпочати» в Telegram. Якщо команда не з’явилася, надішліть у цей особистий чат увесь рядок нижче. На цей крок є 5 хвилин."],
  send: ["Check chat and send one code", "Перевірити чат і надіслати один код"],
  verify: ["3 · Confirm the code", "3 · Підтвердьте код"],
  sent: ["Read the 8-digit code in your bot’s reply and enter it here within 5 minutes. Never send it back in Telegram.",
    "Введіть тут 8 цифр із відповіді вашого бота протягом 5 хвилин. Не надсилайте код у Telegram."],
  code: ["Telegram code", "Код із Telegram"],
  save: ["Verify and save pairing", "Перевірити й зберегти прив’язку"],
  vault: ["Studio saves the connection for this workspace under your Windows account. Pairing alone does not start deliveries, message monitoring or AI requests.",
    "Studio зберігає прив’язку до цього робочого простору під вашим обліковим записом Windows. Сама прив’язка не запускає доставку, моніторинг повідомлень чи запити до ШІ."],
  existing: ["A Telegram connection is already saved", "Прив’язку Telegram уже збережено"],
  unchanged: ["Studio kept the existing connection. No messages were read or sent.", "Studio зберегла чинні налаштування. Повідомлення не читалися й не надсилалися."],
  paired: ["Private chat verified and saved", "Особистий чат підтверджено й збережено"],
  ready: ["Compatible delivery tools can now use this chat when you request delivery.", "Сумісні інструменти доставки можуть використати цей чат на ваш запит."],
  next: ["Continue", "Далі"],
  restart: ["Start over", "Почати спочатку"],
  retry: ["Check saved connection", "Перевірити збережену прив’язку"],
  telegram_vault: ["The Windows vault is unavailable. Sign in as the workspace owner or skip this step.", "Сховище Windows недоступне. Увійдіть як власник робочого простору або пропустіть цей крок."],
  telegram_denied: ["Open setup from the local Studio window.", "Відкрийте налаштування в локальному вікні Studio."],
  telegram_existing: ["An existing connection is protected. Check it in the original workspace.", "Наявна прив’язка захищена. Перевірте її у вихідному робочому просторі."],
  telegram_token: ["Copy the complete token from BotFather and try again.", "Скопіюйте весь токен із BotFather та повторіть спробу."],
  telegram_network: ["Telegram did not respond as expected. Check your connection.", "Не вдалося отримати відповідь від Telegram. Перевірте підключення."],
  telegram_conflict: ["The bot may be in use or temporarily limited. Wait and try a new, dedicated bot.", "Бот уже використовується або тимчасово обмежений. Зачекайте й спробуйте окремого нового бота."],
  telegram_pending: ["No matching private message yet. Send the command to the bot and check again.", "Потрібного повідомлення ще немає. Надішліть команду боту в особистому чаті та перевірте знову."],
  telegram_expired: ["Pairing expired or changed. Start over.", "Час сплив або сеанс змінився. Почніть спочатку."],
  telegram_busy: ["Another check is in progress. Try again shortly.", "Уже триває перевірка. Спробуйте трохи пізніше."],
  telegram_code: ["The code did not match. Check the latest message.", "Код не збігся. Перевірте останнє повідомлення."],
  telegram_unconfirmed: ["Delivery was not confirmed. Ignore any code from this attempt and start over.", "Доставку не підтверджено. Не використовуйте код із цієї спроби. Почніть спочатку."],
  unknown: ["Studio could not confirm the last action. Check the saved connection before retrying.", "Studio не підтвердила останню дію. Перед повторною спробою перевірте збережену прив’язку."],
};

async function request(action, values = {}) {
  const response = await fetch("./api/telegram-setup", {
    method: "POST", cache: "no-store", mode: "same-origin", redirect: "error", referrerPolicy: "same-origin",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({projectId: "legacy", action, ...values}),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.code);
  return result;
}

export function mount(root, {uk = false, onDone = () => {}} = {}) {
  const t = key => labels[key][uk ? 1 : 0];
  const el = (tag, text, cls = "") => {
    const node = document.createElement(tag);
    node.textContent = text;
    node.className = cls;
    return node;
  };
  const panel = el("div", "", "telegram-setup");
  const content = el("div", "", "tg-fields");
  const status = el("p", "", "tg-status");
  status.setAttribute("role", "status");
  panel.append(content, status);
  root.replaceChildren(panel);
  let current = null, disposed = false, busy = false;

  function link(label, target) {
    const node = el("a", label);
    node.href = "https://t.me/" + target;
    node.target = "_blank";
    node.rel = "noopener noreferrer";
    return node;
  }
  function button(key, action, secondary = false) {
    const node = el("button", t(key), "action " + (secondary ? "action-secondary" : "action-primary"));
    node.type = "button";
    node.onclick = action;
    return node;
  }
  function password(key, maxLength) {
    const label = el("label", t(key), "tg-label");
    const input = document.createElement("input");
    input.type = "password";
    input.autocomplete = "off";
    input.spellcheck = false;
    input.autocapitalize = "none";
    input.maxLength = maxLength;
    if (key === "code") input.inputMode = "numeric";
    label.append(input);
    return {label, input};
  }
  function reset() {
    const previous = current;
    current = null;
    if (previous?.session) request("cancel", {session: previous.session}).catch(() => {});
  }
  async function run(action, values) {
    if (busy || disposed) return;
    busy = true;
    status.classList.remove("tg-error");
    status.textContent = t(action === "status" ? "status" : "waiting");
    const controls = [...content.querySelectorAll("input,button")];
    controls.forEach(node => { node.disabled = true; });
    try {
      const result = await request(action, values);
      if (disposed) {
        if (result.session) request("cancel", {session: result.session}).catch(() => {});
        return;
      }
      if (result.state === "waiting") current = result;
      if (result.state === "paired") current = null;
      status.textContent = "";
      draw(result.state, action === "status");
    } catch (error) {
      if (disposed) return;
      const key = Object.hasOwn(labels, error.message) ? error.message : "unknown";
      status.textContent = t(key);
      status.classList.add("tg-error");
      if (action === "status" || ["unknown", "telegram_unconfirmed", "telegram_expired", "telegram_existing"].includes(key)) {
        content.replaceChildren(button("retry", () => { reset(); run("status"); }, true));
      }
    } finally {
      busy = false;
      controls.forEach(node => { node.disabled = false; });
      controls.forEach(node => node.oninput?.());
    }
  }
  function draw(state, initial) {
    const row = el("div", "", "tg-buttons");
    const restart = button("restart", () => { reset(); run("status"); }, true);
    const note = el("p", t("vault"), "tg-note");
    if (state === "paired") {
      content.replaceChildren(el("h3", t(initial ? "existing" : "paired")),
        el("p", t(initial ? "unchanged" : "ready")), note, button("next", () => onDone()));
    } else if (state === "new") {
      const {label, input} = password("token", 148);
      const consent = el("label", "", "tg-consent");
      const check = document.createElement("input");
      check.type = "checkbox";
      check.autocomplete = "off";
      consent.append(check, el("span", t("consent")));
      const start = button("check", () => {
        if (!check.checked || !input.value.trim()) return;
        const token = input.value.trim();
        input.value = "";
        run("start", {token, consent: true});
      });
      const update = () => { start.disabled = !check.checked || !input.value.trim(); };
      check.onchange = input.oninput = update;
      update();
      content.replaceChildren(el("h3", t("intro")), link(t("create"), "BotFather"), el("p", t("steps")),
        label, el("p", t("secret"), "tg-note"), consent, note, start);
    } else if (state === "waiting") {
      if (!/^[a-z][a-z0-9_]{1,28}bot$/i.test(current.username) || !/^[a-zA-Z0-9_-]{32}$/.test(current.challenge)) {
        throw new Error("telegram_token");
      }
      const {username, challenge, session} = current;
      row.append(button("send", () => run("verify", {session, language: uk ? "uk" : "en", consent: true})), restart);
      content.replaceChildren(el("h3", t("private")), link("@" + username, username + "?start=" + challenge),
        el("p", t("start")), el("code", "/start " + challenge), row);
    } else if (state === "sent") {
      const {label, input} = password("code", 8);
      const save = button("save", () => {
        if (!/^[0-9]{8}$/.test(input.value)) return;
        const code = input.value;
        input.value = "";
        run("finish", {session: current.session, code, consent: true});
      });
      input.oninput = () => { save.disabled = !/^[0-9]{8}$/.test(input.value); };
      input.oninput();
      row.append(save, restart);
      content.replaceChildren(el("h3", t("verify")), el("p", t("sent")), label, note, row);
    } else {
      throw new Error("unknown");
    }
  }
  run("status");
  return () => {
    disposed = true;
    reset();
    panel.querySelectorAll("input").forEach(input => { input.value = ""; });
    panel.remove();
  };
}

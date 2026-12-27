import { createLocalizer } from "./projects-i18n.mjs";

export const terms = {
  back: ["Back to Director", "До режисера"],
  intro: ["Before downloading, installing or using H3, read the current license. The standard grant excludes the EU (including Poland), UK, South Korea and US. Obtain any required permission directly from MiniMax. A request is not permission. Studio and AI do not verify or grant rights.",
    "До завантаження, встановлення або використання H3 прочитай чинну ліцензію. Стандартний дозвіл не охоплює ЄС (зокрема Польщу), Велику Британію, Південну Корею та США. Потрібний дозвіл отримай у MiniMax. Заявка не дає дозволу. Studio та ШІ не перевіряють і не надають прав."],
  refresh: ["Refresh", "Оновити"],
  email: ["Draft an email in my mail app", "Відкрити чернетку у своїй пошті"],
  regions: ["Apply to MiniMax", "Подати заявку в MiniMax"],
  terms: ["Read H3 license", "Прочитати ліцензію H3"],
  error: ["Could not complete the request. Refresh and check your project.", "Запит не виконано. Онови сторінку й перевір проєкт."],
  heading: ["Local installation", "Локальне встановлення"],
  installConsent: ["I accept the license terms, checked the destination and free space, and authorize downloading these files from Hugging Face.",
    "Приймаю умови ліцензії, перевірив папку й вільний простір і дозволяю завантажити ці файли з Hugging Face."],
  install: ["Download and install", "Завантажити й встановити"], running: ["Installing model", "Встановлюю модель"],
  cancelling: ["Cancelling…", "Скасовую…"], cancelled: ["Installation cancelled", "Встановлення скасовано"],
  complete: ["Model installed", "Модель встановлено"], failed: ["Installation failed", "Встановити не вдалося"], cancel: ["Cancel installation", "Скасувати встановлення"],
  pack: ["Local model files", "Локальні файли моделі"], destination: ["Destination", "Папка встановлення"],
  presence: ["A size match is preliminary. Installation checks each SHA-256.", "Збіг розміру є попередньою ознакою. Під час встановлення перевіряється кожен SHA-256."],
  present: ["Size matches", "Розмір збігається"], missing: ["Size unmatched", "Немає збігу"], revision: ["Revision and pack hash", "Версія та хеш пакета"],
};

const catalog = index => Object.fromEntries(Object.entries(terms).map(([key, pair]) => [key, pair[index]]));
export const locale = createLocalizer({en: catalog(0), uk: catalog(1)});

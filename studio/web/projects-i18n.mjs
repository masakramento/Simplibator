export const localeKey = "simplibator.locale";

const common = {
  en: {
    "hub.registration": "Register with Simplibator HUB before using Studio for production.",
    "h3.notice": "MiniMax H3 requires applicable rights before download or use. Check territorial restrictions.",
    "navigation.projects": "Projects",
    "navigation.workflows": "Workflows",
    "navigation.music": "Music",
    "navigation.hub": "Simplibator HUB · Phone",
    "navigation.language": "Interface language",
    "navigation.local": "Local storage",
    "project.film": "Film",
    "project.game": "Game",
    "project.legacy": "Existing project",
    "project.legacyName": "Existing Studio project",
    "project.workspace": "Open workspace",
    "project.workspace.film": "Open Film workspace",
    "project.workspace.game": "Open Game workspace",
    "project.media": "Media library",
    "phone.open": "To phone",
    "social.open": "Publishing",
    "social.postVideo": "Publish video",
    "social.after": "Publish after export",
    "action.retry": "Try again",
    "error.unavailable": "Could not connect to Simplibator Studio. Start the Studio and try again.",
    "error.request": "The Studio could not complete the request.",
    "error.response": "The Studio returned an incomplete response.",
    "error.missing": "The selected project or file is unavailable.",
    "error.denied": "The Studio rejected this request.",
    "size.byte": "{value} B",
    "size.kibibyte": "{value} KiB",
    "size.mebibyte": "{value} MiB",
  },
  uk: {
    "hub.registration": "До початку роботи в Studio зареєструйся в Simplibator HUB.",
    "h3.notice": "До завантаження чи використання MiniMax H3 отримай потрібні права. Перевір територіальні обмеження.",
    "navigation.projects": "Проєкти",
    "navigation.workflows": "Воркфлоу",
    "navigation.music": "Музика",
    "navigation.hub": "Simplibator HUB · Телефон",
    "navigation.language": "Мова інтерфейсу",
    "navigation.local": "Локальне сховище",
    "project.film": "Фільм",
    "project.game": "Гра",
    "project.legacy": "Наявний проєкт",
    "project.legacyName": "Наявний проєкт Студії",
    "project.workspace": "Відкрити майстерню",
    "project.workspace.film": "Відкрити майстерню фільму",
    "project.workspace.game": "Відкрити майстерню гри",
    "project.media": "Медіатека",
    "phone.open": "На телефон",
    "social.open": "Публікація",
    "social.postVideo": "Опублікувати відео",
    "social.after": "Опублікувати після експорту",
    "action.retry": "Повторити",
    "error.unavailable": "Не вдалося з’єднатися із Simplibator Studio. Запусти Студію та повтори спробу.",
    "error.request": "Студія не змогла виконати запит.",
    "error.response": "Студія повернула неповну відповідь.",
    "error.missing": "Вибраний проєкт або файл недоступний.",
    "error.denied": "Студія відхилила цей запит.",
    "size.byte": "{value} Б",
    "size.kibibyte": "{value} КіБ",
    "size.mebibyte": "{value} МіБ",
  },
};

function storedLocale() {
  try {
    return localStorage.getItem(localeKey) === "uk" ? "uk" : "en";
  } catch {
    return "en";
  }
}

export function createLocalizer(catalog = {}) {
  let locale = storedLocale();
  const numericLocale = () => locale === "uk" ? "uk-UA" : "en";

  function text(key, parameters = {}) {
    const message = catalog[locale]?.[key] ?? common[locale][key]
      ?? catalog.en?.[key] ?? common.en[key] ?? "";
    return message.replace(/\{([a-zA-Z]+)\}/g, (original, name) =>
      Object.hasOwn(parameters, name) ? String(parameters[name]) : original);
  }

  return {
    get locale() { return locale; },
    text,
    setLocale(value, persist = true) {
      locale = value === "uk" ? "uk" : "en";
      if (persist) {
        try { localStorage.setItem(localeKey, locale); } catch { /* Session-only preference. */ }
      }
    },
    apply() {
      document.documentElement.lang = locale;
      for (const element of document.querySelectorAll("[data-i18n]")) {
        element.textContent = text(element.dataset.i18n);
      }
      for (const element of document.querySelectorAll("[data-i18n-label]")) {
        element.setAttribute("aria-label", text(element.dataset.i18nLabel));
      }
      for (const element of document.querySelectorAll("[data-i18n-placeholder]")) {
        element.placeholder = text(element.dataset.i18nPlaceholder);
      }
    },
    count(key, count) {
      const suffix = new Intl.PluralRules(numericLocale()).select(count);
      const formatted = new Intl.NumberFormat(numericLocale()).format(count);
      return text(key + "." + suffix, {count: formatted}) || text(key + ".other", {count: formatted});
    },
    date(value) {
      if (!value) return "";
      const date = new Date(value);
      if (Number.isNaN(date.getTime())) return "";
      return new Intl.DateTimeFormat(numericLocale(), {dateStyle: "medium"}).format(date);
    },
    bytes(value) {
      const [magnitude, unit] = value >= 1024 ** 2 ? [1024 ** 2, "mebibyte"]
        : value >= 1024 ? [1024, "kibibyte"] : [1, "byte"];
      const formatted = new Intl.NumberFormat(numericLocale(), {maximumFractionDigits: 1})
        .format(value / magnitude);
      return text("size." + unit, {value: formatted});
    },
  };
}

export function initializeLanguage(localizer, render) {
  const selector = document.querySelector("#language-select");
  function update() {
    selector.value = localizer.locale;
    localizer.apply();
    render();
  }
  selector.addEventListener("change", () => {
    localizer.setLocale(selector.value);
    update();
  });
  window.addEventListener("storage", event => {
    if (event.key === localeKey || event.key === null) {
      localizer.setLocale(storedLocale(), false);
      update();
    }
  });
  update();
}

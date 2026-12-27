import { createLocalizer, initializeLanguage } from "./projects-i18n.mjs";

const locale = createLocalizer({
  en: {
    "projects.title": "Projects",
    "projects.description": "Make films and games with assets saved on this computer.",
    "projects.library": "My projects",
    "projects.search": "Search projects",
    "projects.count.one": "{count} project",
    "projects.count.other": "{count} projects",
    "projects.empty": "No projects yet. Create a Film or Game project to begin.",
    "projects.noMatches": "No projects match your search.",
    "projects.loading": "Loading your projects…",
    "projects.create": "Create a project",
    "projects.name": "Project name",
    "projects.namePlaceholder": "Name your project",
    "projects.type": "Project type",
    "projects.filmDescription": "Scenes, references and sound",
    "projects.gameDescription": "Worlds, characters and assets",
    "projects.createAction": "Create project",
    "projects.creating": "Creating project…",
    "projects.openLabel": "Open {name}",
    "projects.mediaLabel": "Media library for {name}",
    "projects.badName": "Enter a project name of up to 100 characters.",
    "projects.rejected": "The project could not be created. Check its name and type.",
    "projects.conflict": "The Studio could not create another project with these details.",
  },
  uk: {
    "projects.title": "Проєкти",
    "projects.description": "Створюй фільми та ігри. Матеріали зберігаються на цьому комп’ютері.",
    "projects.library": "Мої проєкти",
    "projects.search": "Пошук проєктів",
    "projects.count.one": "{count} проєкт",
    "projects.count.few": "{count} проєкти",
    "projects.count.many": "{count} проєктів",
    "projects.count.other": "{count} проєкту",
    "projects.empty": "Проєктів ще немає. Створи фільм або гру, щоб почати.",
    "projects.noMatches": "За цим запитом нічого не знайдено.",
    "projects.loading": "Завантажую проєкти…",
    "projects.create": "Створити проєкт",
    "projects.name": "Назва проєкту",
    "projects.namePlaceholder": "Введи назву проєкту",
    "projects.type": "Тип проєкту",
    "projects.filmDescription": "Сцени, референси та звук",
    "projects.gameDescription": "Світи, персонажі та ресурси",
    "projects.createAction": "Створити проєкт",
    "projects.creating": "Створюю проєкт…",
    "projects.openLabel": "Відкрити проєкт {name}",
    "projects.mediaLabel": "Медіатека проєкту {name}",
    "projects.badName": "Введи назву проєкту до 100 символів.",
    "projects.rejected": "Не вдалося створити проєкт. Перевір його назву та тип.",
    "projects.conflict": "Не вдалося створити ще один проєкт із такими даними.",
  },
});

const $ = id => document.getElementById(id);
const t = locale.text;
const form = $("create-project");
const search = $("project-search");
let projects = [];
let loading = true;
let listError = "";
let formMessage = "";
let creating = false;

function projectPath(project) {
  if (project?.kind === "legacy" && project.href === "/") return "/";
  if (project && typeof project.id === "string" && /^[a-f0-9]{32}$/.test(project.id)
      && (project.kind === "game" || project.kind === "film")
      && project.href === `/p/${project.id}/`) return project.href;
  return null;
}

function element(tag, className = "", content = "") {
  const result = document.createElement(tag);
  result.className = className;
  result.textContent = content;
  return result;
}

function displayName(project) {
  return project.kind === "legacy" ? t("project.legacyName") : project.name;
}

function projectCard(project) {
  const item = element("li", "project-card");
  const emblem = element("span", `project-emblem kind-${project.kind}`);
  emblem.setAttribute("aria-hidden", "true");
  const body = element("div", "project-card-body");
  const name = displayName(project);
  const title = element("h3", "", name);
  const subtitle = element("p", "project-meta");
  subtitle.append(element("span", "", t("project." + project.kind)));
  const created = locale.date(project.created);
  if (created) {
    const date = element("time", "", created);
    date.dateTime = project.created;
    subtitle.append(date);
  }
  body.append(title, subtitle);
  const buttons = element("div", "project-card-actions");
  const media = element("a", "action action-secondary action-compact", t("project.media"));
  media.href = projectPath(project) + "assets.html";
  media.setAttribute("aria-label", t("projects.mediaLabel", {name}));
  const open = element("a", "action action-workspace action-compact", t("project.workspace"));
  open.href = projectPath(project);
  open.setAttribute("aria-label", t("projects.openLabel", {name}));
  const publish = element("a", "action action-secondary action-compact", t("social.open"));
  publish.href = projectPath(project) + "publishing.html";
  const phone = element("a", "action action-secondary action-compact", t("phone.open"));
  phone.href = projectPath(project) + "phone.html";
  const workflows = element("a", "action action-workspace action-compact", t("navigation.workflows"));
  workflows.href = "/workflows.html?project=" + encodeURIComponent(project.id);
  const music = element("a", "action action-secondary action-compact", t("navigation.music"));
  music.href = projectPath(project) + "sequencer.html";
  buttons.append(media, phone, publish, music, workflows, open);
  item.append(emblem, body, buttons);
  return item;
}

function render() {
  document.title = t("projects.title") + " | Simplibator Studio";
  const normalized = value => value.toLocaleLowerCase(locale.locale);
  const query = normalized(search.value.trim());
  const visible = projects.filter(project => !query || normalized(displayName(project)).includes(query));
  $("project-list").replaceChildren(...visible.map(projectCard));
  $("project-count").textContent = loading || listError ? "" : locale.count("projects.count", projects.length);
  search.disabled = loading || !!listError || projects.length === 0;
  $("retry-projects").hidden = !listError;
  const state = $("projects-status");
  state.classList.toggle("is-error", !!listError);
  state.textContent = loading ? t("projects.loading") : listError ? t(listError)
    : projects.length === 0 ? t("projects.empty") : visible.length === 0 ? t("projects.noMatches") : "";
  state.parentElement.hidden = !state.textContent;

  $("create-status").textContent = formMessage ? t(formMessage) : "";
  $("create-status").classList.toggle("is-error", !!formMessage && !creating);
  $("create-submit").textContent = t(creating ? "projects.creating" : "projects.createAction");
  $("create-submit").disabled = loading || !!listError || creating;
  $("project-name").disabled = creating;
  $("project-type").disabled = creating;
  form.setAttribute("aria-busy", String(creating));
}

async function loadProjects() {
  loading = true;
  listError = "";
  render();
  try {
    const response = await fetch("/api/projects", {cache: "no-store"});
    if (!response.ok) throw new Error("error.request");
    const data = await response.json();
    if (data?.schema !== 1 || !Array.isArray(data.projects)) throw new Error("error.response");
    projects = data.projects.filter(project => typeof project?.name === "string" && projectPath(project));
  } catch (error) {
    listError = error instanceof TypeError ? "error.unavailable"
      : error.message === "error.request" ? "error.request" : "error.response";
  } finally {
    loading = false;
    render();
  }
}

form.addEventListener("submit", async event => {
  event.preventDefault();
  if (creating || loading || listError) return;
  const name = $("project-name").value.trim();
  if (!name || name.length > 100) {
    formMessage = "projects.badName";
    render();
    $("project-name").focus();
    return;
  }
  const kind = new FormData(form).get("kind");
  creating = true;
  formMessage = "";
  render();
  try {
    const response = await fetch("/api/projects", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({name, kind}),
    });
    if (!response.ok) {
      throw new Error(({400: "projects.rejected", 403: "error.denied", 409: "projects.conflict"})[response.status]
        ?? "error.request");
    }
    const {project} = await response.json();
    const href = projectPath(project);
    if (!href) throw new Error("error.response");
    window.location.assign(href + "assets.html");
  } catch (error) {
    formMessage = error instanceof TypeError ? "error.unavailable"
      : error instanceof SyntaxError ? "error.response" : error.message;
    creating = false;
    render();
  }
});

search.addEventListener("input", render);
$("retry-projects").addEventListener("click", loadProjects);
$("project-name").addEventListener("input", () => {
  if (formMessage) { formMessage = ""; render(); }
});
initializeLanguage(locale, render);
loadProjects();

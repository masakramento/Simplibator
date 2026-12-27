export const projectPrefix = location.pathname.match(/^\/p\/[a-f0-9]{32}(?=\/)/)?.[0] || "";

// Keep existing local preferences under their original keys for the legacy project.
export function projectKey(name) {
  return projectPrefix ? name + "." + projectPrefix.slice(3) : name;
}

export function inProjectMedia(url) {
  return url.origin === location.origin && url.pathname.startsWith(projectPrefix + "/media/");
}

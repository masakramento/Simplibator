// Defer to a user who has already interacted with Projects during a slow startup.
let interacted = false;
for (const event of ["pointerdown", "keydown", "input"]) {
  window.addEventListener(event, () => { interacted = true; }, {once: true});
}
if (!location.search && !location.hash) {
  fetch("/api/studio-setup", {method:"POST", headers:{"Content-Type":"application/json"},
    body:JSON.stringify({action:"state",projectId:"legacy"}), redirect:"error", cache:"no-store", referrerPolicy:"same-origin"})
    .then(r => r.ok ? r.json() : null)
    .then(data => {
      if (data?.complete === false && !interacted) location.replace("/workflows.html#setup");
    }).catch(() => {}); // The workspace remains usable if setup is unavailable.
}

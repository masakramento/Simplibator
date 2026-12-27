// Simplibator Studio native LTX workflow bridge. Local popup protocol v1.
import { app } from "/scripts/app.js";

const query = new URL(location.href).searchParams;
const token = query.get("studioBridge");
const origin = query.get("studioOrigin");
const isStudio = /^http:\/\/(?:localhost|127\.0\.0\.1):[1-9]\d{0,4}$/.test(origin || "");
const owner = window.opener;
if (owner && isStudio && /^[0-9a-f]{32}$/.test(token || "")) {
  app.registerExtension({
    name: "Simplibator.NativeFilmWorkflow",
    async setup() {
      let loaded = false, booting = false, rootId = null, initial = null, sent = "", original = null, locale = "en", music = false;
      let snapshotPending = Promise.resolve();
      const post = (event, fields = {}) => owner.postMessage({bridge:"simplibator-ltx-v1", token, event, ...fields}, origin);
      const panel = document.createElement("aside");
      Object.assign(panel.style, {position:"fixed", right:"18px", bottom:"22px", zIndex:100,
        padding:"8px 12px", background:"#162237", color:"#fff", borderRadius:"6px", font:"14px system-ui",
        display:"flex", alignItems:"center", gap:"10px", maxWidth:"min(42rem, 88vw)"});
      const info = document.createElement("span"), back = document.createElement("button");
      back.type = "button";
      Object.assign(back.style, {border:"1px solid #8292ae", borderRadius:"4px", padding:"4px 8px", cursor:"pointer", color:"white"});
      panel.append(info,back);
      const tr = (en, uk) => locale === "uk" ? uk : en;
      function ordered(object) {
        if (Array.isArray(object)) return object.map(ordered);
        if (object && typeof object === "object")
          return Object.fromEntries(Object.keys(object).sort().map(k => [k, ordered(object[k])]));
        return object;
      }
      const equal = (a, b) => JSON.stringify(ordered(a)) === JSON.stringify(ordered(b));
      async function nativeSnapshot() {
        const {output, workflow} = await app.graphToPrompt();
        return {graph:Object.fromEntries(Object.entries(output).map(([id, n]) =>
          [id, {class_type:n.class_type, inputs:n.inputs}])),
          layout:Object.fromEntries(workflow.nodes.map(n=>[String(n.id), [Number(n.pos[0]), Number(n.pos[1])]]))};
      }
      function editedSnapshot(current) {
        const graph = structuredClone(current.graph);
        for (const [id, node] of Object.entries(graph)) {
          const old = initial.graph[id], source = original[id];
          if (!source || !old || node.class_type !== old.class_type) continue;
          for (const [k, v] of Object.entries(node.inputs)) {
            if (equal(v, old.inputs[k])) {
              if (Object.hasOwn(source.inputs, k)) node.inputs[k] = structuredClone(source.inputs[k]);
              else delete node.inputs[k];
            }
          }
        }
        return {graph, layout:current.layout};
      }
      async function snapshot(request = null) {
        if (!loaded) return;
        if (app.rootGraph.id !== rootId) {
          if (request) post("error", {message:tr("Return to the Studio graph tab in ComfyUI.", "Повернись до графа Studio у вкладці ComfyUI."), request});
          return;
        }
        const current = editedSnapshot(await nativeSnapshot());
        const signature = JSON.stringify(ordered(current));
        if (signature !== sent || request) {
          const dirty = !equal(current.graph, original) || !equal(current.layout, initial.layout);
          post("snapshot", {...current, dirty, request});
          sent = signature;
          info.textContent = dirty ? tr("Edited · return to Studio to save", "Відредаговано · збережи у Studio")
            : music ? tr("Studio workflow · Film soundtrack", "Граф Studio · саундтрек фільму")
                    : tr("Studio workflow · changes return to the selected shot", "Граф Studio · зміни повернуться в обраний шматок");
        }
      }
      function schedule(request = null) {
        snapshotPending = snapshotPending.then(()=>snapshot(request)).catch(() => {
          if (request) post("error", {message:tr("ComfyUI could not read this graph.", "ComfyUI не вдалося прочитати граф."), request});
        });
        return snapshotPending;
      }
      back.onclick = async () => { await schedule(); owner.focus(); };
      window.addEventListener("message", async ({source,origin:from,data}) => {
        if (source !== owner || from !== origin || data?.bridge !== "simplibator-ltx-v1" || data.token !== token) return;
        if (data.event === "snapshot") { void schedule(data.request); return; }
        if (data.event !== "load" || loaded || booting) return;
        booting = true;
        try {
          locale = data.locale === "uk" ? "uk" : "en";
          music = data.stage === "music";
          original = structuredClone(data.graph);
          await app.loadApiJson(data.graph, "Simplibator-" + token.slice(0,8) + ".json");
          for (const [id,pos] of Object.entries(data.layout || {})) {
            const node = app.rootGraph.getNodeById(Number(id));
            if (node) node.pos = [...pos];
          }
          rootId = app.rootGraph.id;
          app.canvas.setDirty(true, true);
          initial = await nativeSnapshot();
          if (Object.keys(initial.graph).length !== Object.keys(original).length) throw Error("nodes");
          back.textContent = tr("Return to Studio", "Повернутись у Studio");
          document.body.append(panel);
          loaded = true;
          await schedule();
          post("loaded");
          setInterval(() => { if (!owner.closed && !document.hidden) void schedule(); }, 850);
          document.addEventListener("visibilitychange", () => { if (document.hidden) void schedule(); });
          document.addEventListener("change", () => { void schedule(); }, true);
        } catch {
          post("error", {message:tr("The installed ComfyUI frontend could not open the native graph.", "Встановлений інтерфейс ComfyUI не зміг відкрити граф.")});
        } finally { booting = false; }
      });
      post("ready");
    }
  });
}

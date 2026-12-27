import {createLocalizer} from "./projects-i18n.mjs";

export const catalog = {
  en: {
    title: "Unreal Engine 5.9 · Experimental",
    playable: "Playable character · requires a C++ build",
    settings: "Player settings for this export",
    walk_speed: "Move (cm/s)", sprint_speed: "Sprint (cm/s)", jump_speed: "Jump (cm/s)",
    camera_distance: "Camera (cm)", mesh_yaw: "Mesh yaw (°)", mesh_scale: "Mesh scale",
    unreal_invalid_settings: "Check player settings. Sprint speed must be at least the movement speed.",
    help: "Export this saved motion with its character, skeleton and editor plugin. Extract the ZIP and use Tools → Import Studio character in Unreal Editor.",
    desktop: "Desktop project · ZIP", mobile: "Mobile project · ZIP",
    working: "Preparing character…", ready: "Downloaded · {joints} joints · {seconds} s",
    unreal_invalid_selection: "Select a saved clip in this game project.",
    unreal_stale_rig: "The selected skeleton changed. Reopen this clip before exporting.",
    unreal_invalid_skin: "Check the character’s joint indices, weights and embedded mesh.",
    unreal_missing_model: "The saved character file is missing.",
    unreal_no_joint_motion: "Add keyframes to a joint on this character first.",
    unreal_single_skin: "Choose an animated character with one bound skeleton and a skinned mesh.",
    unreal_busy: "Another Studio task is running. Try again when it finishes.",
    failed: "Could not export this version. Check the saved mesh and animation."
  },
  uk: {
    title: "Unreal Engine 5.9 · Експериментально",
    playable: "Керований персонаж · потрібна збірка C++",
    settings: "Налаштування гравця для цього експорту",
    walk_speed: "Рух (см/с)", sprint_speed: "Біг (см/с)", jump_speed: "Стрибок (см/с)",
    camera_distance: "Камера (см)", mesh_yaw: "Поворот моделі (°)", mesh_scale: "Масштаб моделі",
    unreal_invalid_settings: "Перевір налаштування гравця. Біг має бути не повільніший за звичайний рух.",
    help: "Експортуй збережений рух, персонажа, скелет і плагін. Розпакуй ZIP і в редакторі Unreal вибери Tools → Import Studio character.",
    desktop: "Проєкт для ПК · ZIP", mobile: "Мобільний проєкт · ZIP",
    working: "Підготовка персонажа…", ready: "Завантажено · суглобів {joints} · {seconds} с",
    unreal_invalid_selection: "Вибери збережений кліп у цьому ігровому проєкті.",
    unreal_stale_rig: "Скелет змінився. Відкрий кліп ще раз перед експортом.",
    unreal_invalid_skin: "Перевір індекси суглобів, ваги й вбудовану сітку персонажа.",
    unreal_missing_model: "Файл збереженого персонажа відсутній.",
    unreal_no_joint_motion: "Спершу додай ключові кадри для суглоба персонажа.",
    unreal_single_skin: "Вибери анімованого персонажа із сіткою, прив’язаною до одного скелета.",
    unreal_busy: "Студія виконує іншу задачу. Дочекайся її завершення.",
    failed: "Не вдалося експортувати цю версію. Перевір збережену сітку й анімацію."
  }
};

export function selection(prefix, current, profile) {
  const {rig, asset, version} = current;
  const model = rig?.model?.match(/^\/p\/([0-9a-f]{32})\/media\/([0-9a-f]{32})\/rest\.glb$/);
  if (!model || prefix !== "/p/" + model[1] || ![asset, version, rig.id].every(x => /^[0-9a-f]{32}$/.test(x)) ||
      !["desktop","mobile"].includes(profile)) throw Error("unreal_invalid_selection");
  if (!rig.mesh || !rig.skin) throw Error("unreal_single_skin");
  return {projectId:model[1], asset, version, rig:rig.id, rigVersion:model[2], profile};
}

export async function showUnrealExport(host, prefix, api, current, download) {
  if (!prefix) return;
  const anchor = document.createElement("section");
  anchor.className = "unreal-export";
  host.append(anchor);
  const {project,unrealGameExport} = await api("project");
  if (!anchor.isConnected || !unrealGameExport || project.kind !== "game" || prefix !== "/p/" + project.id) {
    anchor.remove();
    return;
  }
  const {text} = createLocalizer(catalog);
  const title = document.createElement("h3"), note = document.createElement("p");
  title.textContent = text("title");
  note.className = "dialog-hint";
  note.setAttribute("role","status");
  note.textContent = text("help");
  const playable = document.createElement("input"), label = document.createElement("label");
  playable.type = "checkbox";
  label.append(playable, " ", text("playable"));
  const controls = document.createElement("details"), summary = document.createElement("summary");
  summary.textContent = text("settings");
  controls.append(summary);
  controls.hidden = true;
  playable.onchange = () => controls.hidden = !playable.checked;
  const inputs = {};
  for (const [key, min, max, initial] of [
    ["walk_speed",100,800,450],["sprint_speed",100,1600,720],["jump_speed",100,1200,545],
    ["camera_distance",100,1000,355],["mesh_yaw",-180,180,-90],["mesh_scale",0.01,100,1]
  ]) {
    const row = document.createElement("label"), field = document.createElement("input");
    Object.assign(field,{type:"number",min,max,step:"any",required:true,value:initial});
    inputs[key] = field;
    row.append(text(key),field);
    controls.append(row);
  }
  anchor.append(title, note, label, controls);
  const buttons = ["desktop","mobile"].map(profile => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = text(profile);
    btn.onclick = async () => {
      buttons.forEach(b => b.disabled = true);
      note.textContent = text("working");
      try {
        const enabled = playable.checked;
        const settings = {};
        if (enabled) {
          for (const [name,input] of Object.entries(inputs)) {
            if (!input.checkValidity()) throw Error("unreal_invalid_settings");
            settings[name] = input.valueAsNumber;
          }
          if (settings.walk_speed > settings.sprint_speed) throw Error("unreal_invalid_settings");
        }
        const saved = await current();
        if (!saved) { note.textContent = text("failed"); return; }
        const payload = selection(prefix, saved, profile);
        const result = await api("unreal-game", {...payload,playable:enabled,settings});
        if (!anchor.isConnected) return;
        download(result.url);
        note.textContent = text("ready", {joints:result.character.joints, seconds:+result.character.seconds.toFixed(3)}) +
          " · " + text("help");
      } catch (error) {
        note.textContent = Object.hasOwn(catalog.en,error.message) ? text(error.message) : text("failed");
      } finally { buttons.forEach(b => b.disabled = false); }
    };
    anchor.append(btn);
    return btn;
  });
}

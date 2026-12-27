// Trusted local catalog. A saved workflow never contains executable instructions.
function item(id, group, title, uk, description, descriptionUk, target, requirements = [], slots = []) {
  return {id, group, title:[title,uk], detail:[description,descriptionUk], target, requirements, slots};
}
const ff = ["ffmpeg"];
const video = ["video"];
export const catalog = [
  item("sequence","audio","Music sequencer","Музичний секвенсор",
    "Arrange editable MIDI with ChatGPT or audio with ACE-Step. Mix, replace selected beats and export.",
    "Створи MIDI через ChatGPT або аудіо через ACE-Step. Редагуй вибрані такти й експортуй мікс.","sequencer.html"),
  item("timeline","film","Break a script into shots","Розбити сценарій на сцени",
    "One line per shot. Add timings and send an editable draft to Director.",
    "Один рядок на кадр. Додай таймінги й передай чернетку в режисерський редактор.","director.html#timeline"),
  item("music-video","film","Music video from a track","Кліп під трек",
    "Choose a recording, align the lyrics or beats and keep the original master for assembly.",
    "Вибери запис, прив’яжи слова чи ритм і збережи оригінал для монтажу.","director.html#clip"),
  item("ltx-take","film","LTX · single take","LTX · окремий дубль",
    "Start from a saved plan. Select the shot and motion preset before rendering.",
    "У збереженому плані вибери сцену й пресет руху перед запуском.","director.html#ltx-take",["comfyui","ltx25"]),
  item("h3-take","film","MiniMax H3 · single take","MiniMax H3 · окремий дубль",
    "Choose one planned shot. Check territorial rights before using H3. Studio does not verify permissions.",
    "Вибери одну заплановану сцену. Перевір права для своєї країни до використання H3. Studio не перевіряє дозволів.","director.html#h3-take",["comfyui","h3"]),
  item("continuity","film","Continue a scene","Продовжити сцену",
    "Use the previous frame chain or pin a frame for the next shot.",
    "Обери продовження з останнього кадру чи зафіксуй свій кадр.","director.html#stage-continuity"),
  item("drafts","film","Compare takes","Вибрати дубль",
    "Open shot history, inspect a version and choose which one to keep in the cut.",
    "Відкрий історію сцени, переглянь версію та вибери дубль для монтажу.","director.html#drafts"),
  item("director-cut","film","Assemble saved takes","Зібрати збережені дублі",
    "Check the selected takes, soundtrack and export settings. No new generation required.",
    "Перевір вибрані дублі, музику й налаштування експорту. Генерація не потрібна.","director.html#export",ff),
  item("characters","film","Character references","Референси персонажа",
    "Build a versioned character sheet from local images and camera angles.",
    "Збери аркуш персонажа з локальних фото й ракурсів зі збереженням версій.","characters.html"),
  item("training","film","Train a character adapter","Навчити LoRA персонажа",
    "Pick a character, check reference coverage and training dependencies before a separate run.",
    "Вибери персонажа, перевір ракурси та компоненти навчання до окремого запуску.","characters.html#training",["ltx25"]),
  item("captions","film","Timed subtitles","Субтитри за таймкодами",
    "Choose an SRT track or embedded captions for your cut.",
    "Вибери файл SRT або вбудовані субтитри для свого монтажу.","director.html#stage-captions"),
  item("night","film","Night queue","Нічна черга",
    "Review the saved plan and delivery settings before starting the queue.",
    "Перевір збережений план і налаштування доставки перед запуском черги.","director.html#night-start"),
  item("delivery","film","Deliver a finished film","Доставити готовий фільм",
    "Check the paired Telegram chat and receipts in Director before sending.",
    "Перед відправкою перевір підключений чат і квитанції у режисерському редакторі.","director.html#owner-delivery-finish"),
  item("music","audio","Create a score","Створити музику",
    "Select a local score, ACE-Step or an existing track for the production.",
    "Обери локальну партитуру, ACE-Step чи готовий трек для проєкту.","director.html#stage-music"),
  item("voices","audio","Voice a scene","Озвучити сцену",
    "Assign dialogue voices to characters and review language and voice rights.",
    "Признач голоси персонажам, перевір мову й права на голос.","director.html#film-casting"),
  item("mix","audio","Mix existing stems","Звести готові стеми",
    "Mix the available music, speech and effects tracks for the cut.",
    "Зведи наявні доріжки музики, реплік і звукових ефектів.","director.html#stage-mix",ff),
  item("extract","audio","Extract audio","Витягнути звук",
    "Save the selected video's audio as a stereo 48 kHz WAV.",
    "Збережи звук вибраного відео як стерео WAV 48 кГц.",null,ff,video),
  item("track","audio","MP3 from a master","MP3 з майстра",
    "Keep the original. Make a separate 320 kbps listening copy.",
    "Створи окрему копію для прослуховування з бітрейтом 320 кбіт/с.",null,ff,["audio"]),
  item("game","game","Build a playable scene","Зібрати ігрову сцену",
    "Select an object, assemble the local game and test it in Godot.",
    "Вибери об’єкт, збери локальну гру й протестуй її в Godot.","./?stage=8",["godot"]),
  item("effects","game","Edit a game effect","Налаштувати ігровий ефект",
    "Choose an effect instance and save a separate revision.",
    "Вибери конкретний ефект і збережи окрему версію.","effects.html"),
  item("rig","game","Character rig","Скелет персонажа",
    "Fit a rig to the selected model and keep the source mesh.",
    "Підлаштуй скелет під вибрану модель зі збереженням оригіналу.","rig.html"),
  item("animation","game","Animation library","Анімації персонажа",
    "Select, adapt and export an animation for the current project.",
    "Вибери, адаптуй і експортуй анімацію поточного проєкту.","animations.html"),
  item("package","game","Check a game package","Перевірити збірку гри",
    "Inspect a game ZIP or Android APK and save a local report without launching the game.",
    "Перевір структуру ZIP гри або APK для Android і збережи локальний звіт без запуску гри.",null),
  item("assemble","edit","Join clips","Склеїти шматки",
    "Join 2–12 clips in order, fit to 720p at 24 fps and fill silent sections.",
    "З’єднай 2–12 фрагментів у потрібному порядку. 720p, 24 кадри/с, тиша для німих кадрів.",null,ff,["video","video"]),
  item("publisher-preview","edit","Silent gameplay preview for publishers","Відео гри без звуку для видавця",
    "Choose 2–6 recordings in order. Save a silent 720p MP4 at 30 fps using the first 8 seconds of the opening clip and 6 seconds of each later clip.",
    "Вибери 2–6 записів по черзі. В окремий MP4 без звуку (720p, 30 кадрів/с) увійдуть перші 8 секунд першого запису й по 6 секунд із початку кожного наступного.",null,ff,["video","video"]),
  item("publisher-preview-audio","edit","Gameplay preview with sound for publishers","Відео гри зі звуком для видавця",
    "Join 2–6 MP4 clips in order at their original speed. Save the full clips and their sound as a 720p MP4 at 30 fps with 48 kHz stereo audio.",
    "З’єднай 2–6 записів MP4 у вибраному порядку зі збереженням швидкості. Усі фрагменти зі звуком увійдуть до MP4 у 720p, 30 кадрів/с, стерео 48 кГц.",null,ff,["video","video"]),
  item("replace-ending","edit","Replace the ending and keep the opening","Замінити фінал зі збереженням початку",
    "Keep the opening frames and the entire master soundtrack. Save a separate MP4 without re-encoding.",
    "Збережи початкові кадри та всю звукову доріжку оригіналу в окремому MP4 без перекодування.",null,ff,["video","video"]),
  item("conform","edit","Conform to 24 fps","Привести до 24 кадрів/с",
    "Create a constant frame rate MP4 with sound for the timeline.",
    "Підготуй MP4 зі сталою частотою кадрів зі збереженням наявного звуку.",null,ff,video),
  item("soundtrack","edit","Replace a soundtrack","Замінити саундтрек",
    "Keep the video length. Trim the new audio or pad with silence.",
    "Залиш тривалість відео. Новий звук буде обрізано чи доповнено тишею.",null,ff,["video","audio"]),
  item("excerpt","edit","Cut an excerpt","Вирізати фрагмент",
    "Set the start and duration. Save a separate MP4 or WAV.",
    "Вкажи початок і тривалість. Збережи окремий MP4 чи WAV.",null,ff,["video audio"]),
  item("frame","edit","Save the last frame","Зберегти останній кадр",
    "Keep the final video frame as a separate PNG for the next shot.",
    "Збережи останній кадр відео як окремий PNG для наступної сцени.",null,ff,video),
  item("sheet","edit","Contact sheet","Огляд кадрів",
    "Lay out 16 sample frames in a 4 × 4 PNG for your own review.",
    "Розклади 16 кадрів у PNG 4 × 4 для власного перегляду.",null,ff,video),
  item("phone","edit","Mobile copy","Копія для телефона",
    "Save an H.264 MP4 with fast start, up to 1280 px on its longest side.",
    "Створи MP4 H.264 зі швидким стартом, до 1280 пікселів по довгій стороні.",null,ff,video),
  item("verify","edit","Check file integrity","Перевірити цілісність",
    "Check the saved hash and decode the file. No creative scoring.",
    "Звір контрольну суму й перевір декодування файлу без оцінки змісту.",null,ff,["video audio image"]),
];
export function forMachine(snapshot, extras = {}, picks = []) {
  const found = new Set([...snapshot.tools,...snapshot.models].filter(x=>x.present).map(x=>x.id));
  const order = [...picks, ...(snapshot.tier === "light" ? ["game","package","effects","timeline","assemble"] :
    snapshot.tier === "unknown" ? ["timeline","verify","excerpt","package"] : ["music-video","ltx-take","game","timeline"])];
  function rank(item) {
    const index = order.indexOf(item.id);
    return (item.missing.length ? 100 : 0) + (index < 0 ? 50 : index);
  }
  return catalog.filter(row=>!["night","delivery"].includes(row.id) || extras[row.id])
    .map(row=>({...row,missing:row.requirements.filter(key=>!found.has(key))})).sort((a,b)=>rank(a)-rank(b));
}
export function shotList(text, seconds) {
  const lines = text.split(/\r?\n/).map(x=>x.trim()).filter(Boolean);
  if (!Number.isInteger(seconds) || seconds<1 || seconds>8 || !lines.length || lines.length>144 ||
      lines.length*seconds>600 || lines.some(line=>line.length>2200)) throw Error("timeline");
  const stamp = n => [Math.floor(n/60),n%60].map(x=>String(x).padStart(2,"0")).join(":");
  const script = lines.map((line,i)=>stamp(i*seconds)+"-"+stamp((i+1)*seconds)+" | "+line).join("\n");
  if (script.length>200000) throw Error("timeline");
  return script;
}
export function projectPath(project) {
  if (project?.id==="legacy" && project.kind==="legacy") return "/";
  return ["film","game"].includes(project?.kind) && /^[a-f0-9]{32}$/.test(project.id)
    ? "/p/"+project.id+"/" : null;
}
export function fits(item, project) {
  return !!projectPath(project) && (item.group==="edit" || item.id==="sequence" || (item.group==="audio"&&!item.target)
    || (item.group==="game" ? project.kind==="game" : project.kind==="film"));
}

"""Opt-in local news digest. One daily receipt per workspace, no agent or job queue.

handle(workspace, payload) accepts status, enable, disable and preview for legacy
scope. Only preview fetches public news. The caller schedules tick(workspace).
Neither function starts a timer. Both return the same public status fields.
"""
from contextlib import closing, contextmanager
from datetime import date, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import unicodedata

from project_core import WorkspaceError
import telegram_setup
import workstation_profile


SOURCES = ("ComfyUI", "Blender", "Unreal Engine")
WINDOW = 30
DATABASE = ".studio-news-v1.sqlite3"


def _today():
    return date.today()


def _unavailable():
    return WorkspaceError("Local news preferences are unavailable.", "news_storage", 409)


def _checked_root(workspace):
    root = Path(workspace)
    try:
        if (not root.is_absolute() or root.drive.startswith("\\\\")
                or not root.is_dir() or root.resolve(strict=True) != root
                or os.path.lexists(root / "recovery.json")):
            raise _unavailable()
    except (OSError, RuntimeError):
        raise _unavailable() from None
    return root


def _pair(workspace):
    try:
        owner = telegram_setup.owner_vault(workspace).read()["accounts"]["owner"]
        token, bot, chat = owner["token"], owner["bot"], owner["chat"]
        if (type(bot) is not int or type(chat) is not int or chat <= 0 or not isinstance(token, str)
                or not telegram_setup.TOKEN.fullmatch(token) or token.partition(":")[0] != str(bot)):
            return None, None
        # A change of Windows workspace, bot or recipient needs fresh consent.
        key = f"{os.path.normcase(str(workspace))}\0{bot}\0{chat}"
        return sha256(key.encode()).hexdigest(), {"token": token, "chat": chat}
    except (WorkspaceError, KeyError, TypeError, OSError, RuntimeError, ValueError):
        return None, None


@contextmanager
def _store(workspace, create=False):
    """Only enable creates the store. A missing or unreadable store never grants consent."""
    path = workspace / DATABASE
    try:
        if os.path.lexists(path):
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or path.resolve(strict=True) != path
                    or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise _unavailable()
        elif not create:
            yield None
            return
        uri = path.as_uri() + ("?mode=rwc" if create else "?mode=rw")
        with closing(sqlite3.connect(uri, uri=True, timeout=12)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA synchronous=FULL")
            if create:
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS settings(
                      id INTEGER PRIMARY KEY CHECK(id=1), target TEXT, locale TEXT, revision TEXT);
                    CREATE TABLE IF NOT EXISTS daily(
                      day TEXT PRIMARY KEY, target TEXT NOT NULL, state TEXT NOT NULL,
                      text TEXT NOT NULL DEFAULT '', failed TEXT NOT NULL DEFAULT '[]', receipt INTEGER);
                """)
            yield db
    except (sqlite3.Error, OSError, RuntimeError):
        raise _unavailable() from None


def _settings(db):
    return db.execute("SELECT * FROM settings WHERE id=1").fetchone() if db else None


def _status(db, target):
    settings = _settings(db)
    active = settings["target"] if settings else None
    enabled = bool(active and active == target)
    last, history = None, []
    if db and target:
        last = db.execute("SELECT * FROM daily WHERE target=? ORDER BY day DESC LIMIT 1", (target,)).fetchone()
        today = _today()
        history = [dict(date=r["day"], text=r["text"]) for r in db.execute(
            "SELECT day,text FROM daily WHERE target=? AND state='sent' AND day BETWEEN ? AND ? ORDER BY day DESC",
            (target, (today - timedelta(days=6)).isoformat(), today.isoformat()))]
    state = "unpaired" if active and not enabled else "off"
    if enabled:
        state = last["state"] if last else "ready"
    return dict(enabled=enabled, paired=bool(target), lastDate=last["day"] if last else None,
                locale=settings["locale"] if settings else "uk", state=state,
                text=last["text"] if last else "", failed=json.loads(last["failed"]) if last else [],
                history=history)


def _ideas(profile, uk, today):
    """Select fixed advice locally. The message contains no inventory or hardware values."""
    installed = {item["id"] for item in profile.get("tools", []) + profile.get("models", [])
                 if item.get("present") is True}
    tier = profile.get("tier")
    light = tier in ("light", "unknown", None)
    alternate = today.toordinal() % 2

    def choose(en, ua):
        return ua if uk else en

    if "comfyui" not in installed:
        graph = choose("Sketch a reusable graph with separate inputs for the reference image and prompt.",
                       "Сплануйте граф з окремими входами для референсу й текстового опису.")
    elif profile.get("settings", {}).get("video") == "hybrid":
        graph = choose("For an LTX test, keep text encoding on the CPU and compare memory use on one short shot.",
                       "Для тесту LTX залиште кодування тексту на CPU й порівняйте витрати пам’яті на короткому плані.")
    elif light:
        graph = choose("Test one image at a time with a fixed seed before queuing a batch.",
                       "Перед пакетною обробкою перевірте один кадр із фіксованим seed.")
    elif "h3" in installed and (alternate or "ltx25" not in installed):
        graph = choose("Try a first and last frame pair for one short H3 transition. Keep the approved shots intact.",
                       "Для короткого переходу H3 підготуйте перший і останній кадри. Затверджені дублі збережіть окремо.")
    elif "ltx25" in installed:
        graph = choose("Save a copy of the LTX graph with a switch between two camera motions for one shot.",
                       "Збережіть копію графа LTX з перемикачем між двома рухами камери для одного плану.")
    else:
        graph = choose("Save a reusable graph with separate outputs for a contact sheet and a full-size frame.",
                       "Збережіть граф з окремими виходами для контактного аркуша й повнорозмірного кадру.")

    if "blender" not in installed:
        blend = choose("Prepare a shot list with camera angles and object names for a future Blender scene.",
                       "Підготуйте список ракурсів камери й об’єктів для майбутньої сцени Blender.")
    elif light:
        blend = choose("Block the camera in Solid view, then render only a region around the subject.",
                       "Налаштуйте камеру в режимі Solid, потім відрендерте лише ділянку навколо об’єкта.")
    elif tier == "high" and alternate:
        blend = choose("Separate shadows and reflections into render passes and test the composite on one frame.",
                       "Виведіть тіні й відбиття окремими проходами та перевірте композицію на одному кадрі.")
    else:
        blend = choose("Use collection instances for repeated props. Check one camera move before rendering.",
                       "Повторюваний реквізит додайте як екземпляри колекції. Перевірте один рух камери перед рендером.")

    if "unreal" not in installed:
        unreal = choose("Plan the first playable room on paper. Mark the spawn point, obstacle and goal.",
                        "Накресліть першу ігрову кімнату. Позначте точку появи, перешкоду й ціль.")
    elif light:
        unreal = choose("Try a small test map with simple lighting. Measure frame time before adding effects.",
                        "На невеликій тестовій карті з простим світлом виміряйте час кадру до додавання ефектів.")
    elif alternate:
        unreal = choose("In Sequencer, block two camera cuts and check continuity in a viewport preview.",
                        "У Sequencer змонтуйте два ракурси й перевірте безперервність руху у вікні перегляду.")
    else:
        unreal = choose("Profile a repeated prop as instanced meshes in a copy of the level.",
                        "У копії рівня порівняйте продуктивність повторюваних об’єктів з екземплярами мешів.")
    return dict(zip(SOURCES, (graph, blend, unreal)))


# Match the headline before the summary. Only curated actions can become suggestions.
TOPICS = (
    (r"\b(?:tatami|comfy for unreal|comfyui for unreal)\b",
     ("Test one prop in a separate Unreal level before exporting a whole environment.",
      "Перевірте один об’єкт в окремому рівні Unreal перед перенесенням усього оточення."),
     ("Preview a ComfyUI asset in a copy of the active Unreal level.",
      "Попередній перегляд об’єкта з ComfyUI у копії поточного рівня Unreal.")),
    (r"\bmetahuman\w*\b",
     ("Check a facial take on a duplicate character in Sequencer.",
      "Перевірте міміку на копії персонажа в Sequencer."),
     ("Check the skeleton and engine version before importing a facial take.",
      "Перевірка скелета й версії рушія перед імпортом міміки.")),
    (r"\b(?:rig(?:s|ging)?|bones?|skeleton|armature|retarget\w*)\b",
     ("Check shoulder and knee deformation on a bent pose.", "Перевірте плечі й коліна в зігнутій позі."),
     ("A rig check sheet with three poses and joint warnings.", "Аркуш перевірки рига з трьома позами й попередженнями про суглоби.")),
    (r"\b(?:audio|sounds?|speech|voice\w*|music|beat|lip.sync)\b",
     ("Check a dialogue cut against the waveform.", "Звірте монтаж репліки з формою звукової хвилі."),
     ("Snap a cut to the nearest beat without moving the audio.", "Прив’язка склейки до найближчого біта без зміщення звуку.")),
    (r"\b(?:gpu|cuda|vram|memory|performance|optimization|optimisation|speedup)\b",
     ("Measure peak memory on the same scene before and after the change.", "Виміряйте пікову пам’ять на тій самій сцені до і після зміни."),
     ("Record peak memory and render time per workflow step.", "Журнал пікової пам’яті й часу рендеру для кожного кроку процесу.")),
    (r"\b(?:integrat\w*|export\w*|import\w*|bridge|plugin\w*|api|gltf|usd|fbx)\b",
     ("Round-trip one asset and check scale and materials.", "Перевірте масштаб і матеріали після експорту й повторного імпорту одного об’єкта."),
     ("A pre-export check for units, textures and missing asset links.", "Перевірка одиниць, текстур і втрачених посилань перед експортом.")),
    (r"\b(?:animation\w*|motion|keyframe\w*|sequencer|mocap)\b",
     ("Check the first and last poses of a loop for a jump.", "Порівняйте початкову й кінцеву пози циклу, щоб знайти стрибок."),
     ("Overlay the last pose on the first to inspect loops.", "Накладання останньої пози на першу для перевірки циклу.")),
    (r"\b(?:videos?|frames?|footage|cinematic\w*|i2v|t2v|ltx\w*)\b",
     ("Compare the last frame of one shot with the first of the next.", "Зіставте останній кадр плану з першим кадром наступного."),
     ("A two-frame continuity card at each edit point.", "Парні мініатюри на стиках планів для перевірки монтажу.")),
    (r"\b(?:materials?|textures?|shader\w*|lighting|render\w*|cycles|eevee|lumen)\b",
     ("Compare a matte and glossy surface under the same light.", "Зіставте матову й глянцеву поверхні під однаковим світлом."),
     ("A fixed light rig for comparing material revisions.", "Однакова схема освітлення для порівняння версій матеріалу.")),
)


def _topic(title, summary, uk):
    for text in (title, summary):
        if isinstance(text, str):
            for pattern, idea, feature in TOPICS:
                if re.search(pattern, text[:512], re.I):
                    return idea[uk], feature[uk]
    return None


def _headline(raw):
    if not isinstance(raw, str) or not 1 <= len(raw) <= 512:
        return None
    title = " ".join(unicodedata.normalize("NFKC", raw).split())
    # No extra clickable destinations, handles, markup or invisible direction changes.
    if (not title or re.search(r"[@#<>/\\]|\.[^\W\d_]|\d{7}|://", title)
            or any(unicodedata.category(c).startswith("C") for c in title)):
        return None
    return title if len(title) <= 136 else title[:135].rstrip() + "…"


def _digest(db, target, locale, today):
    from studio_news_sources import allowed_url, fetch_news

    uk = locale == "uk"
    cutoff = today - timedelta(days=WINDOW)
    seen = set()
    if db and target:
        for row in db.execute("SELECT text FROM daily WHERE target=? AND day>=? AND state IN ('sent','uncertain')",
                              (target, cutoff.isoformat())):
            seen.update(row["text"].splitlines())
    try:
        entries, errors = fetch_news()
    except Exception:
        entries, errors = [], list(SOURCES)
    latest, available = {}, set()
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("source") not in SOURCES:
            continue
        name, url = entry["source"], entry.get("url")
        if not isinstance(url, str) or len(url) > 280 or not allowed_url(name, url):
            continue
        title = _headline(entry.get("title"))
        try:
            published = date.fromisoformat(entry.get("date"))
        except (ValueError, TypeError):
            continue
        if (not title or published > today or
                re.search(r"\b(?:fundrais\w*|donat\w*|survey|hiring|job vacancies|sponsors?)\b", title, re.I)):
            continue
        available.add(name)
        if published < cutoff or url in seen:
            continue
        if name not in latest or published > latest[name][0]:
            latest[name] = (published, title, url, _topic(title, entry.get("summary"), uk))
    failed = [s for s in SOURCES if s in errors and s not in available]
    try:
        profile = workstation_profile.profile()
    except (ImportError, OSError, RuntimeError, ValueError):
        profile = {}
    ideas = _ideas(profile, uk, today)
    parts = [("Studio · Огляд за " if uk else "Studio · Daily digest · ") + today.isoformat()]
    features = []
    for name in SOURCES:
        if name in latest:
            published, title, url, topic = latest[name]
            news = f"{published} · {title}\n{url}"
            if topic:
                ideas[name], feature = topic
                features.append((published, name, feature))
        elif name in failed:
            news = "Джерело недоступне." if uk else "Source unavailable."
        else:
            news = "Нових записів в огляді немає." if uk else "No new posts for this digest."
        label = "Ідея для ПК" if uk else "PC tip"
        parts.append(f"{name}\n{news}\n{label} · {ideas[name]}")
    if features:
        _, engine, feature = max(features)
    else:
        engine = max(latest, key=lambda source: latest[source][0]) if latest else ""
        feature = ("Картка сумісності версій рушія з локальними процесами на прикладі тестової сцени."
                   if uk else "A compatibility card for engine versions and local workflows using a test scene.")
    scale = ("Почніть з малої тестової сцени." if uk else "Start with a small test scene.")
    if profile.get("tier") == "balanced":
        scale = ("Перевірте на одному об’єкті, перш ніж обробляти всю сцену." if uk else
                 "Check one object before processing the entire scene.")
    if profile.get("tier") == "high":
        scale = ("Зіставте дві версії сцени поруч." if uk else "Compare two scene versions side by side.")
    heading = "Ідея для Studio" if uk else "Studio feature idea"
    parts.append(heading + (f" · {engine}" if engine else "") + f"\n{feature} {scale}")
    return "\n\n".join(parts), failed


def handle(workspace, payload):
    if not isinstance(payload, dict) or payload.get("projectId") != "legacy":
        raise WorkspaceError("Open Studio home.", "invalid_scope", 403)
    action = payload.get("action")
    localized = action in ("enable", "preview")
    expected = {"projectId", "action", "locale"} if localized else {"projectId", "action"}
    if (action not in ("enable", "disable", "status", "preview") or set(payload) != expected
            or localized and payload["locale"] not in ("uk", "en")):
        raise WorkspaceError("Invalid news settings.", "news_input", 422)
    workspace = _checked_root(workspace)
    target, _ = _pair(workspace)
    with _store(workspace, create=action == "enable" and bool(target)) as db:
        if action == "enable" and not target:
            return dict(_status(db, target), state="unpaired")
        if action in ("enable", "disable") and db:
            with db:
                db.execute("BEGIN IMMEDIATE")
                if action == "enable":
                    db.execute("INSERT OR REPLACE INTO settings VALUES(1,?,?,?)",
                               (target, payload["locale"], secrets.token_hex(16)))
                else:
                    db.execute("UPDATE settings SET target=NULL,revision=NULL WHERE id=1")
        result = _status(db, target)
        if action == "preview":
            text, failed = _digest(db, target, payload["locale"], _today())
            result.update(state="preview", text=text, locale=payload["locale"], failed=failed)
        return result


def tick(workspace):
    """The local scheduler may call repeatedly. Never retry a reserved date."""
    workspace = _checked_root(workspace)
    today = _today()
    day = today.isoformat()
    target, _ = _pair(workspace)
    with _store(workspace) as db:
        status = _status(db, target)
        if not status["enabled"] or (status["lastDate"] and status["lastDate"] >= day):
            return status
        with db:
            db.execute("BEGIN IMMEDIATE")
            settings = _settings(db)
            if settings["target"] != target:
                return _status(db, target)
            reserved = db.execute("INSERT OR IGNORE INTO daily(day,target,state) VALUES(?,?,'unavailable')",
                                  (day, target))
            if not reserved.rowcount:
                return _status(db, target)
        text, failed = _digest(db, target, settings["locale"], today)
        # Commit before the Telegram call. A crash or lost receipt leaves an
        # uncertain row and another process must never submit it again.
        with db:
            db.execute("BEGIN IMMEDIATE")
            current = _settings(db)
            active, _ = _pair(workspace)
            send = (target == active and current["revision"] == settings["revision"] and _today() == today
                    and len(failed) < len(SOURCES))
            db.execute("UPDATE daily SET state=?,text=?,failed=? WHERE day=?",
                       ("uncertain" if send else "unavailable", text, json.dumps(failed), day))
        if send:
            with db:
                db.execute("BEGIN IMMEDIATE")
                active, owner = _pair(workspace)
                if (active != target or _today() != today
                        or _settings(db)["revision"] != settings["revision"]):
                    db.execute("UPDATE daily SET state='unavailable' WHERE day=?", (day,))
                    return _status(db, active)
                try:
                    reply = telegram_setup.telegram(owner["token"], "sendMessage", {
                        "chat_id": owner["chat"], "text": text, "link_preview_options": {"is_disabled": True}})
                    if (type(reply["chat"]["id"]) is int and reply["chat"]["id"] == owner["chat"]
                            and reply["chat"]["type"] == "private"
                            and type(reply["message_id"]) is int and 0 < reply["message_id"] < 2**63):
                        db.execute("UPDATE daily SET state='sent',receipt=? WHERE day=?",
                                   (reply["message_id"], day))
                except Exception:
                    pass
        return _status(db, active)

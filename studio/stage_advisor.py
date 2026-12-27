"""Translate a stage request into a reviewed template and bounded parameter changes."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from film_core import film_error
from stage_advisor_install import install_tool, tool_catalog
from stage_api import INPUTS

ADVISOR_LOCK = threading.Lock()
DISABLED_FEATURES = ("apps", "hooks", "plugins", "shell_tool", "unified_exec", "computer_use",
                     "browser_use", "in_app_browser", "multi_agent", "code_mode", "memories",
                     "skill_search", "skill_mcp_dependency_install", "remote_plugin", "view_image", "image_generation")
TOKEN = re.compile(r"[a-z][a-z0-9_-]{0,63}\Z")


def issue(message, status=400):
    return film_error(message, "stage_advisor", status)


def codex_cli():
    path = shutil.which("codex.exe" if os.name == "nt" else "codex")
    if path and Path(path).resolve().parent != Path.cwd().resolve():
        return path
    # A Studio desktop shortcut can inherit a PATH without the Desktop CLI.
    if os.name == "nt":
        root = Path(os.getenv("ProgramFiles") or "C:/Program Files") / "WindowsApps"
        try:
            matches = sorted(root.glob("OpenAI.Codex_*__2p2nqsd0c76g0/app/resources/codex.exe"),
                             key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            matches = []
        if matches:
            return str(matches[0])
    return None


def cli_env():
    # The official client reads its own interactive sign-in from the user's normal profile.
    keep = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
            "PROGRAMDATA", "PROGRAMFILES", "HOME", "LANG", "TMP", "TEMP", "TMPDIR", "SYSTEMDRIVE",
            "HOMEDRIVE", "HOMEPATH", "XDG_CONFIG_HOME", "XDG_DATA_HOME"}
    return {k: v for k, v in os.environ.items() if k.upper() in keep}


def advisor_status():
    binary = codex_cli()
    return {"codex": bool(binary), "local": True, "codexRequiresConsent": True,
            "client": "Codex CLI" if binary else None}


def plain(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or "\x00" in value:
        raise issue("Invalid stage advisor text.")
    return value.strip()


def catalog_entries(templates):
    if not isinstance(templates, list) or not 1 <= len(templates) <= 12:
        raise issue("This stage has no catalog to review.")
    result = {}
    for item in templates:
        if not isinstance(item, dict):
            raise issue("Invalid advisor template.")
        ident = item.get("id")
        if (not isinstance(ident, str) or not TOKEN.fullmatch(ident) or ident in result
                or item.get("mode") not in {"api", "local"}):
            raise issue("Invalid advisor template.")
        options = item.get("options") or {}
        if not isinstance(options, dict) or len(options) > 16:
            raise issue("Invalid advisor options.")
        for key, values in options.items():
            if (not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,39}", key)
                    or not isinstance(values, (list, tuple)) or not 1 <= len(values) <= 100
                    or any(type(value) not in (int, float, str, bool) or len(str(value)) > 80 for value in values)):
                raise issue("Invalid advisor option choices.")
        result[ident] = {"name": plain(item["name"], 140), "description": str(item.get("description") or "")[:500],
                         "mode": item["mode"], "options": options,
                         "toolId": item.get("toolId") if item.get("toolId") in {"piper-serhiy", "holos-uk-int8", "supertonic-3"} else None}
    return result


def choice_index(entries):
    return {f"{ident}/{key}/{i}": (ident, key, value)
            for ident, item in entries.items() for key, choices in item["options"].items()
            for i, value in enumerate(choices)}


def codex_command(binary, schema, reply, work):
    cmd = [binary, "-a", "never"]
    for feature in DISABLED_FEATURES:
        cmd.extend(["--disable", feature])
    cmd.extend(["--enable", "skip_host_skill_discovery", "-c", 'web_search="disabled"',
                "-c", 'shell_environment_policy.inherit="none"', "-c", "project_doc_max_bytes=0",
                "-c", "mcp_servers={}", "-c", "skills.include_instructions=false", "-c", "include_environment_context=false",
                "-c", "include_environment_context_time=false", "-c", 'history.persistence="none"',
                "-c", 'model_provider="openai"', "-c", 'forced_login_method="chatgpt"',
                "exec", "--ignore-user-config", "--ignore-rules", "--ephemeral", "--skip-git-repo-check",
                "--sandbox", "read-only", "--color", "never", "--cd", str(work),
                "--output-schema", str(schema), "--output-last-message", str(reply), "-"])
    return cmd


def codex_choice(stage, prompt, entries, codes, locale):
    from assistant_policy import guided
    binary = codex_cli()
    if not binary:
        raise issue("Install the official Codex CLI and sign in with ChatGPT, or select the local planner.", 503)
    enum = list(codes) or ["none"]
    properties = {"templateId": {"type": "string", "enum": list(entries)},
                  "choices": {"type": "array", "items": {"type": "string", "enum": enum}},
                  "reason": {"type": "string"}}
    schema = {"type": "object", "required": list(properties), "properties": properties, "additionalProperties": False}
    request_catalog = [{"id": k, "name": v["name"], "mode": v["mode"], "description": v["description"],
                        "choices": {code: [name, val] for code, (ident, name, val) in codes.items() if ident == k}}
                       for k, v in entries.items()]
    message = ("You are selecting settings for one Film Studio stage. Choose only one listed template "
               "and zero or more available option codes for it. Honor local-only requests. Say briefly "
               "what will change and any quality or capability limit. Do not claim downloads or quality "
               "parity. Return only the requested JSON. Do not use tools or read files. Respond in "
               + ("Ukrainian." if locale == "uk" else "English.") + "\n"
               + json.dumps({"stage": stage, "templates": request_catalog, "userInstruction": prompt}, ensure_ascii=False))
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with tempfile.TemporaryDirectory(prefix="studio-stage-advisor-") as scratch:
        work = Path(scratch)
        schema_file, reply = work / "schema.json", work / "answer.json"
        schema_file.write_text(json.dumps(schema), encoding="utf-8")
        try:
            result = subprocess.run(codex_command(binary, schema_file, reply, work), cwd=work, env=cli_env(),
                                    input=guided(message).encode("utf-8"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    timeout=150, creationflags=flags)
            if result.returncode or not reply.is_file() or reply.stat().st_size > 16384:
                raise issue("Codex could not produce a proposal. Check CLI sign-in and network, or choose the local planner.", 503)
            return json.loads(reply.read_text(encoding="utf-8-sig"))
        except subprocess.TimeoutExpired:
            raise issue("The Codex planner timed out. The stage was not changed.", 504) from None
        except (OSError, UnicodeError, json.JSONDecodeError):
            raise issue("The Codex CLI returned an unreadable proposal.", 502) from None


LANG_WORDS = {"supertonic": ("supertonic", "laugh", "breath", "sigh", "сміх", "зітх", "багатомов", "multilingual"),
              "holos": ("holos", "голосом холос", "виразн", "expressive"),
              "piper": ("голос", "озвуч", "voice", "piper", "елевен", "express", "eleven"),
              "ollama": ("сценар", "сюжет", "story", "оллама", "draft"),
              "mix-stems": ("мп3", "mp3", "мікс", "stems", "звести"),
              "full-decode": ("all frames", "кожен кадр", "усі кадр", "всі кадр", "повн"),
              "original-score": ("музик", "music", "темп", "score"),
              "synth-foley": ("фолі", "foley", "дзвін", "крок"),
              "mp4-hq": ("1080", "full hd", "висок", "якіс", "quality"),
              "timed": ("таймкод", "timecode")}
CHOICE_WORDS = {"serhiy": ("сергі", "serhiy"), "mykyta": ("микит", "mykyta"),
                "tetiana": ("тетян", "tetiana"), "lada": ("лада", "ладу", "lada"),
                "laugh": ("laugh", "сміх", "сміш", "сміється", "сміюч"), "sigh": ("sigh", "зітх"),
                "breath": ("breath", "вдих", "подих"), "natural": ("natural", "природн"),
                "upbeat": ("жвав", "весел", "upbeat", "бадьор", "енергі"),
                "gentle": ("ніжн", "лагід", "gentle", "тих"), "curious": ("цікав", "curious"),
                "steps": ("крок", "step"), "chime": ("дзв", "chime"), "mp3": ("мп3", "mp3")}


def local_choice(stage, prompt, entries, codes, locale):
    text = prompt.casefold()
    local_only = any(word in text for word in ("локаль", "local", "офлайн", "offline"))
    candidates = [k for k in entries if not local_only or entries[k]["mode"] == "local"]
    if not candidates:
        raise issue("This stage has no local template.", 409)

    def rank(ident):
        item = entries[ident]
        exact = (5 if ident.casefold() in text and len(ident) >= 3 else 0)
        matched = sum(word in text for word in LANG_WORDS.get(ident, ()))
        named = sum(str(v).casefold() in text for choices in item["options"].values() for v in choices
                    if isinstance(v, str) and len(v) > 2)
        return exact + matched * 2 + named + (0.5 if item["mode"] == "local" else 0)

    selected = max(candidates, key=rank)
    opts = {}
    for key, values in entries[selected]["options"].items():
        for value in values:
            word = str(value).casefold()
            if any(re.search(r"(?<!\w)" + re.escape(term), text) for term in CHOICE_WORDS.get(word, (word,))):
                opts[key] = value
                break
        if key not in opts and key in {"pace", "tempo"} and all(type(v) in (int, float) for v in values):
            if any(v in text for v in ("faster", "quick", "швидш", "жвав", "бадьор", "енергій")):
                opts[key] = sorted(values)[min(len(values) - 1, (len(values) * 3) // 4)]
            elif any(v in text for v in ("slower", "повільн", "slow")):
                opts[key] = sorted(values)[len(values) // 4]
    options = [code for code, (who, key, v) in codes.items() if who == selected and key in opts and opts[key] == v]
    reason = (f"Локальні правила обрали {entries[selected]['name']}. Перевір параметри та результат на зразку."
              if locale == "uk" else f"Local rules selected {entries[selected]['name']}. Review the options and audition a sample.")
    return {"templateId": selected, "choices": options, "reason": reason}


def propose(stage, prompt, templates, *, provider="codex", consent=False, locale="uk"):
    if stage not in INPUTS or provider not in {"codex", "local"}:
        raise issue("Select a supported stage and planner.")
    if provider == "codex" and consent is not True:
        raise issue("Approve sending this stage instruction and its public template choices to Codex.", 403)
    text = plain(prompt, 2000)
    entries = catalog_entries(templates)
    codes = choice_index(entries)
    if provider == "codex":
        if not ADVISOR_LOCK.acquire(blocking=False):
            raise issue("A Codex proposal is already in progress.", 409)
        try:
            result = codex_choice(stage, text, entries, codes, locale)
        finally:
            ADVISOR_LOCK.release()
    else:
        result = local_choice(stage, text, entries, codes, locale)
    if not isinstance(result, dict) or set(result) != {"templateId", "choices", "reason"}:
        raise issue("The planner proposed an unsupported change.", 422)
    ident, choices = result.get("templateId"), result.get("choices")
    if (not isinstance(ident, str) or ident not in entries or not isinstance(choices, list)
            or len(choices) > 16 or any(not isinstance(code, str) or code not in codes for code in choices)):
        raise issue("The planner proposed settings outside the template.", 422)
    opts = {}
    for code in choices:
        who, key, value = codes[code]
        if who != ident or key in opts:
            raise issue("The planner returned conflicting stage settings.", 422)
        opts[key] = value
    tool = "piper-serhiy" if (ident == "piper-serhiy" or opts.get("speaker") == "serhiy") else None
    if ident in {"holos", "supertonic"}:
        tool = {"holos": "holos-uk-int8", "supertonic": "supertonic-3"}[ident]
    return {"provider": provider, "templateId": ident, "options": opts, "toolId": tool,
            "instruction": text, "reason": plain(result.get("reason"), 1400)}

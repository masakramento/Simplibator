"""Project-scoped native editing of the fixed ACE-Step soundtrack graph."""
import hashlib
import json
import re
from time import time
from uuid import uuid4

import bridges
from director_core import Plan, stable_hash
from film_core import film_error, identifier, integer
from project_core import text
from stage_graph import ensure_native_bridge
from stage_graph_rules import clean_layout
import stage_music_ace as ace
from store import Conflict, now


class MusicVersions:
    def __init__(self, repo):
        self.repo = repo
        with repo.store.connection() as con:
            con.execute("""CREATE TABLE IF NOT EXISTS ace_workflow_versions (
                id TEXT PRIMARY KEY, family TEXT NOT NULL, parent TEXT, name TEXT NOT NULL,
                digest TEXT, body TEXT NOT NULL, created TEXT NOT NULL)""")

    def list(self):
        with self.repo.store.connection() as con:
            return [dict(row) for row in con.execute(
                "SELECT id, family, parent, name, created FROM ace_workflow_versions ORDER BY rowid DESC")]

    def revision(self, key):
        identifier(key, "Choose a saved music workflow.")
        with self.repo.store.connection() as con:
            row = con.execute("SELECT * FROM ace_workflow_versions WHERE id=?", (key,)).fetchone()
        if not row:
            raise film_error("This music workflow does not belong to the selected Film.", "workflow_missing", 404)
        record = dict(row)
        record.update(json.loads(record.pop("body")))
        return record


def resolved_options(repo, row):
    options = dict(row["options"])
    if row.get("workflow"):
        version = MusicVersions(repo).revision(row["workflow"])
        options["workflowSettings"] = ace.clean_settings(version["patch"])
    return options


def selected(director, payload):
    state, _ = director.repo.snapshot()
    stage_revision, settings = director.stages.store.read()
    if not state["revision"] or payload.get("planRevision") != state["revision"]:
        raise Conflict("Save or reload the Film plan before editing its soundtrack.")
    if not stage_revision or payload.get("expectedRevision") != stage_revision:
        raise Conflict("The production stages changed. Reopen the music workflow.")
    row = settings.get("music", {})
    if row.get("template") != "ace-step":
        raise film_error("Save ACE-Step as this Film's music template before opening its graph.", "workflow_source", 409)
    return state, row, stage_revision


def music_graph_library(director):
    store = MusicVersions(director.repo)
    data = {"workflows": store.list(), "nextSections": 1}
    state, _ = director.repo.snapshot()
    row = director.stages.store.read()[1].get("music", {})
    if state.get("plan") and row.get("template") == "ace-step":
        seconds = sum(shot.seconds for shot in Plan.parse(state["plan"]).shots)
        tempo = ace.music_options(row["options"])[1]
        data["nextSections"] = len(ace.segment_plan(seconds, tempo))
    return data


def historic(state, export_id, section):
    receipt = state.get("export") or {}
    if receipt.get("id") != identifier(export_id, "Choose the recorded soundtrack export."):
        raise film_error("The recorded music export is unavailable in this Film.", "workflow_source", 404)
    music = receipt.get("stageReceipts", {}).get("music", {})
    parts = music.get("sections") or []
    if music.get("template") != "ace-step" or not parts:
        raise film_error("This export has no native ACE-Step workflow.", "workflow_source", 409)
    part = parts[integer(section, 0, len(parts)-1, "Select a recorded score section.")]
    graph = part["workflow"]
    digest = hashlib.sha256(json.dumps(graph, sort_keys=True).encode()).hexdigest()
    if digest != part.get("graphSha256"):
        raise film_error("The recorded music workflow failed verification.", "workflow_source", 422)
    try:
        checkpoint = graph["1"]["inputs"]["ckpt_name"]
        prefix = graph["8"]["inputs"]["filename_prefix"]
        safe = checkpoint.replace("\\", "/") == ace.package.COMFY_NAME and re.fullmatch(r"audio/Studio-ACE-[0-9a-f]{32}", prefix)
    except (KeyError, TypeError, AttributeError):
        safe = False
    if not safe:
        raise film_error("The recorded project music graph has an unsupported source or output.", "workflow_source", 422)
    mood, tempo, _, prompt = ace.music_options(music)
    seed = integer(part["seed"], 0, 2**31-1, "Invalid recorded music seed.")
    seconds = integer(part["generatedSeconds"], 10, 60, "Invalid recorded music duration.")
    base = ace.workflow(checkpoint, mood, tempo, prompt, seed, seconds, prefix.removeprefix("audio/"))
    ace.editable_fields(base, graph)
    return base, graph, (music.get("studioWorkflow") or {}).get("revision")


def open_graph(director, payload, state, row, stage_revision, versions):
    section = payload.get("section", 0)
    export = payload.get("export")
    # Do not queue Comfy or load any model into VRAM to open the editor.
    supported = ace.comfy_json("/object_info/TextEncodeAceStepAudio1.5")
    if "TextEncodeAceStepAudio1.5" not in supported:
        raise film_error("The installed ComfyUI does not provide its native ACE-Step nodes.", "workflow_comfy", 503)
    ensure_native_bridge()
    if export is not None:
        base, graph, origin_id = historic(state, export, section)
    else:
        seconds = sum(shot.seconds for shot in Plan.parse(state["plan"]).shots)
        checkpoint = ace.checkpoint_name() if ace.package.available() else ace.package.COMFY_NAME
        # Use the same effective variant seed as the next export, while retaining a stock baseline for edits.
        options = dict(director.stages.localized()["music"]["options"])
        patch = options.pop("workflowSettings", {})
        base = ace.build_graph(options, seconds, section=section, checkpoint=checkpoint)
        graph = ace.apply(base, patch)
        origin_id = row.get("workflow")
    origin = versions.revision(origin_id) if origin_id else None
    session = director.repo.workflows.open({"stage": "music", "shot": "music", "revision": stage_revision,
                                            "plan": state["revision"], "origin": origin_id, "base": base})
    return {"session": session, "graph": graph, "layout": origin["layout"] if origin else {},
            "name": origin["name"] if origin else "ACE-Step 1.5", "origin": origin_id,
            "comfy": bridges.COMFY, "source": "export" if export else "next", "section": section}


def edit_session(director, versions, payload, plan_id, stage_revision):
    key = payload.get("session")
    session = director.repo.workflows.session(key)
    if (session.get("stage"), session.get("plan"), session.get("revision")) != ("music", plan_id, stage_revision):
        raise film_error("Reopen the music graph for this Film and stage revision.", "workflow_session", 409)
    mode = payload.get("mode")
    if mode not in ("save", "copy"):
        raise film_error("Choose Save or Save as new music workflow.", "workflow_edit", 422)
    origin = versions.revision(session["origin"]) if session["origin"] else None
    graph, base = payload.get("graph"), session["base"]
    values = ace.editable_fields(base, graph)
    # Persist only the edits. Mood, tempo, prompt, per-section seed, length and output remain live.
    patch = {node: {field: value for field, value in fields.items() if base[node]["inputs"][field] != value}
             for node, fields in values.items()}
    patch = {node: fields for node, fields in patch.items() if fields}
    layout = clean_layout(payload.get("layout", {}), graph.keys())
    name = text(payload.get("name"), 80) if mode == "copy" else origin["name"] if origin else "ACE-Step 1.5 · Studio"
    if mode == "copy" and not name:
        raise film_error("Enter a name for this new music workflow.", "workflow_edit", 422)
    return {"session": key, "family": origin["family"] if mode == "save" and origin else None,
            "parent": origin["id"] if origin else None, "name": name, "patch": patch, "layout": layout}


def attach(director, plan_id, expected, version, choice):
    repo = director.repo
    with repo.store.connection() as con:
        con.execute("BEGIN IMMEDIATE")
        repo.check_idle(con)
        stage_revision, settings = director.stages.store.latest(con)
        if repo.load(con)["revision"] != plan_id or expected != stage_revision:
            raise Conflict("The Film or its stages changed while saving the music workflow.")
        row = dict(settings["music"])
        if version:
            if not con.execute("DELETE FROM ltx_editor_sessions WHERE id=? AND expires>=?", (version["session"], time())).rowcount:
                raise Conflict("The editor session was already saved or expired.")
            family, parent = version["family"], version["parent"]
            if family:
                latest = con.execute("SELECT id FROM ace_workflow_versions WHERE family=? ORDER BY rowid DESC LIMIT 1",
                                     (family,)).fetchone()
                if not latest or latest[0] != parent:
                    raise Conflict("A newer music workflow revision exists. Reopen it, or use Save as new.")
            choice = uuid4().hex
            patch = version["patch"]
            con.execute("INSERT INTO ace_workflow_versions VALUES (?,?,?,?,?,?,?)", (
                choice, family or choice, parent, version["name"], stable_hash(patch) if patch else None,
                json.dumps({"patch": patch, "layout": version["layout"]}), now()))
        if choice:
            found = con.execute("SELECT digest FROM ace_workflow_versions WHERE id=?", (choice,)).fetchone()
            if not found:
                raise film_error("This music workflow belongs to another Film.", "workflow_missing", 404)
            row["workflow"] = choice
            row["workflowDigest"] = found[0]
        else:
            row.pop("workflow", None)
            row.pop("workflowDigest", None)
        if row != settings["music"]:
            revision = uuid4().hex
            con.execute("INSERT INTO film_stage_revisions VALUES (?,?)",
                        (revision, json.dumps({**settings, "music": row}, ensure_ascii=False)))
        else:
            revision = stage_revision
    return choice, revision


def music_graph_action(director, action, payload):
    versions = MusicVersions(director.repo)
    state, row, stage_revision = selected(director, payload)
    if action == "open":
        return open_graph(director, payload, state, row, stage_revision, versions)
    if action == "save":
        version = edit_session(director, versions, payload, state["revision"], stage_revision)
        key, revision = attach(director, state["revision"], stage_revision, version, None)
    elif action == "select":
        key = payload.get("workflow")
        if key is not None:
            identifier(key, "Choose a saved music workflow.")
        key, revision = attach(director, state["revision"], stage_revision, None, key)
    else:
        raise film_error("Unknown native music workflow action.", "workflow_action", 404)
    return {"workflow": key, "state": {"revision": revision}, **music_graph_library(director)}

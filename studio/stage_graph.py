"""Open and version the graph used by the selected shot on the local ComfyUI service."""
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

import bridges
from director import revision
from director_core import PROFILE, Plan, required_text, stable_hash
from director_engine import directed_graph
from film_core import film_error, identifier, integer
from project_core import text
from stage_graph_rules import EMPTY, clean_layout, derive


def ensure_native_bridge():
    # Packaged ComfyUI enumerates this web root on each GET /extensions. The bridge
    # only activates on an explicitly opened Studio editor popup; no Python node is installed.
    try:
        online = bool(bridges.read_json(bridges.COMFY + "/system_stats", timeout=2).get("system"))
    except (OSError, ValueError):
        online = False
    if not online:
        raise film_error("Start the local ComfyUI service to open the native editor.", "workflow_comfy", 503)
    static = bridges.MODEL_DIR.parents[1] / "python_embeded/Lib/site-packages/comfyui_frontend_package/static"
    if not (static / "scripts/app.js").is_file():
        raise film_error("The installed ComfyUI frontend could not be found.", "workflow_comfy", 503)
    directory = static / "extensions/simplibator"
    directory.mkdir(exist_ok=True)
    if directory.resolve().parent != (static / "extensions").resolve():
        raise film_error("The local extension directory could not be verified.", "workflow_comfy", 503)
    source = bridges.PACKAGE / "bridges/comfy-stage-editor.js"
    target = directory / "stage-editor.js"
    content = source.read_bytes()
    if target.is_symlink():
        raise film_error("The ComfyUI editor extension path is already in use.", "workflow_comfy", 409)
    if target.exists():
        existing = target.read_bytes()
        if content == existing:
            return
        if not existing.startswith(b"// Simplibator Studio native LTX workflow bridge"):
            raise film_error("Another local extension owns this file. Resolve the name before connecting.", "workflow_comfy", 409)
    with NamedTemporaryFile(dir=directory, suffix=".tmp", delete=False) as output:
        output.write(content)
    Path(output.name).replace(target)


def graph_library(director):
    return {"workflows": director.repo.workflows.list()}


def selected(director, payload):
    state, _ = director.lane.recover(director.scope, director.repo)
    expected = revision(payload)
    if state["revision"] != expected:
        raise film_error("Save or reload the Director plan before opening the workflow.", "revision_conflict", 409)
    shot = identifier(payload.get("shot"), "Select a saved shot.")
    plan = Plan.parse(state["plan"])
    for index, item in enumerate(plan.shots):
        if item.id == shot:
            return state, plan, index, expected
    raise film_error("This shot does not belong to the current Film.", "director_shot", 404)


def open_graph(director, payload):
    state, plan, index, expected = selected(director, payload)
    shot = plan.shots[index]
    editor = director.repo.workflows
    take_id = payload.get("take")
    if take_id is None:
        director.engine.available()
    ensure_native_bridge()
    current = director.repo.graph_revision(shot.workflow) if shot.workflow else None
    origin = current
    deferred_first = False
    if take_id is not None:
        take = director.repo.take(identifier(take_id, "Invalid source take."))
        if take["shotId"] != shot.id:
            raise film_error("The selected take belongs to another shot.", "director_take", 404)
        engine = take.get("engine", {})
        if engine.get("profile") != PROFILE or not engine.get("workflow"):
            raise film_error("This take has no local LTX workflow receipt.", "workflow_source", 409)
        graph = engine["workflow"]
        for side in ("start", "end"):
            file = engine["inputs"].get("captured", {}).get(side)
            if file:
                path = director.repo.verified(file["sha256"], file["url"])
                bridges.upload_reference(path, file["sha256"], filename=engine["inputs"][side])
        origin_id = engine.get("studioWorkflow", {}).get("revision")
        origin = director.repo.graph_revision(origin_id) if origin_id else None
        # Rebuild against the immutable take even if a different model is selected or installed today.
        weights = {role: graph[node]["inputs"][key] for role, node, key in (
            ("transformer", "384", "unet_name"), ("video_vae", "385", "vae_name"),
            ("audio_vae", "386", "vae_name"), ("encoder", "387", "clip_name"), ("upscaler", "371", "model_name"))}
        base = directed_graph(graph["364"]["inputs"]["text"], graph["339"]["inputs"]["noise_seed"],
                              graph["75"]["inputs"]["filename_prefix"], graph["356"]["inputs"]["length"] - 1,
                              engine["inputs"]["start"], engine["inputs"]["end"], weights=weights,
                              allow_end_only=bool(engine["inputs"].get("clipAudio")), treatment=engine.get("treatment"),
                              end_frame_index=graph["521"]["inputs"]["frame_idx"] if "521" in graph else -1)
        if audio := engine["inputs"].get("clipAudio"):
            from film_clip_engine import condition, restore
            restored = restore(director.repo, audio)
            base = condition(base, restored)
            graph["601"]["inputs"]["audio"] = restored["masterUpload"]
            if "605" in graph:
                graph["605"]["inputs"]["audio"] = restored["conditioningUpload"]
        base["338"]["inputs"]["noise_seed"] = graph["338"]["inputs"]["noise_seed"]
        if engine.get("characterAdapter"):
            from director_core import CharacterAdapter
            from film_shot_lora import apply, editor_alias
            source = engine["characterAdapter"]
            binding = CharacterAdapter.parse({key: source[key] for key in ("id","characterId","sha256","strength")})
            base = apply(base, editor_alias(director.repo, binding))
        # Immutable historical loader choices remain visible even if today's installed model changed.
        for n in ("384", "385", "386", "387", "371"):
            base[n] = graph[n]
    else:
        keep = payload.get("keepEnd", False)
        if type(keep) is not bool:
            raise film_error("Choose whether to keep the selected ending.")
        deferred_first = bool(index and not shot.first and plan.shots[index-1].id not in state["takes"])
        if deferred_first:
            first, start = None, {"type": "previous"}
            last = director.pin(shot.last, "last")[0] if shot.last else None
        else:
            first, start, last, _ = director.shot_guides(plan, index, state, keep, apply_stages=False)
        if director.stages and director.stages.native_first_pending(shot, index == 0, start):
            first, deferred_first = None, True
        with bridges.GPU_LOCK:
            base, graph, _, _, _ = director.engine.prepare_graph(
                uuid4().hex, shot, plan.style, first, last, current, deferred_first=deferred_first)
    session = editor.open({"shot": shot.id, "revision": expected, "base": base, "displayed": graph,
                           "origin": origin["id"] if origin else None})
    return {"session": session, "graph": graph, "layout": origin["layout"] if origin else {},
            "name": origin["name"] if origin else "LTX 2.5", "origin": origin["id"] if origin else None,
            "comfy": bridges.COMFY, "deferredFirst": deferred_first, "source": "take" if take_id else "next"}


def shot_inputs(plan, shot, displayed, graph):
    positive = required_text(graph["364"]["inputs"]["text"], 12000)
    update = {}
    if "480" in displayed:
        from director_core import CharacterAdapter
        old = displayed["480"]["inputs"]
        strength = graph["480"]["inputs"]["strength_model"]
        if type(strength) not in (int, float) or not .05 <= strength <= 2:
            raise film_error("Set the character adapter strength between 0.05 and 2.00.", "workflow_edit", 422)
        if strength != old["strength_model"]:
            if not shot.adapter or not old["lora_name"].endswith(shot.adapter.sha256 + ".safetensors"):
                raise film_error("Assign this take's character adapter to the current shot before changing its strength.",
                                 "workflow_edit", 409)
            update["characterAdapter"] = CharacterAdapter.parse({**shot.adapter.dto(),"strength":strength}).dto()
    if positive != displayed["364"]["inputs"]["text"]:
        if "480" in displayed:
            generated = re.search(r"\nCharacter reference: [A-Za-z0-9_]{3,40}\.$", displayed["364"]["inputs"]["text"])
            authored = shot.bound_prompt(plan.style) or (plan.style + "\n\n" + shot.prompt).strip()
            if generated and not authored.endswith(generated[0]) and positive.endswith(generated[0]):
                positive = positive[:-len(generated[0])].rstrip()
        # The shot editor remains useful after a native widget edit. Preserve the exact
        # edited English conditioning until the scene, its duration or style changes.
        action = re.sub(r"^One continuous \d+-second animated shot\.\s*", "", positive)
        if plan.style and action.startswith(plan.style + "\n\n"):
            action = action[len(plan.style)+2:]
        if shot.treatment or shot.direction:
            update["promptOverride"] = [shot.prompt_key(plan.style), positive]
        else:
            action = required_text(action, 2200)
            update.update(prompt=action, promptOverride=[shot.prompt_key(plan.style,action), positive])
    seeds = [integer(graph[n]["inputs"]["noise_seed"], 0, (1 << 48)-1, "Use up to 48 bits per sampler seed.")
             for n in ("339", "338")]
    if seeds != [displayed[n]["inputs"]["noise_seed"] for n in ("339", "338")]:
        update.update(seed=seeds[0], secondarySeed=seeds[1] if seeds[1] != seeds[0] else None)
    return update


def graph_action(director, action, payload):
    if action == "open":
        return open_graph(director, payload)
    if action not in {"save", "select"}:
        raise film_error("Unknown workflow action.", "workflow_action", 404)
    state, plan, index, expected = selected(director, payload)
    shot = plan.shots[index]
    library = director.repo.workflows
    if action == "select":
        choice = payload.get("workflow")
        if choice is not None:
            identifier(choice, "Invalid workflow revision.")
        key = library.attach(director.repo, shot.id, expected, {}, chosen=choice)
    else:
        session_id = payload.get("session")
        session = library.session(session_id)
        if session["shot"] != shot.id or session["revision"] != expected:
            raise film_error("The editor session refers to a different shot or plan revision.", "workflow_session", 409)
        origin = director.repo.graph_revision(session["origin"]) if session["origin"] else None
        graph = payload.get("graph")
        patch = derive(session["base"], graph, origin["patch"] if origin else EMPTY)
        layout = clean_layout(payload.get("layout", {}), graph.keys())
        update = shot_inputs(plan, shot, session["displayed"], graph)
        mode = payload.get("mode")
        if mode not in {"save", "copy"}:
            raise film_error("Choose Save or Save as new workflow.", "workflow_edit")
        name = text(payload.get("name"), 80) if mode == "copy" else (origin["name"] if origin else "LTX 2.5 · Studio")
        family = origin["family"] if mode == "save" and origin else None
        version = (family, origin["id"] if origin else None, name, patch, layout)
        key = library.attach(director.repo, shot.id, expected, update, version=version, session=session_id)
    return {"workflow": key, "state": director.read(), **graph_library(director)}

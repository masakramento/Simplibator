"""Verified per-shot LTX character adapters and temporary model aliases for native ComfyUI."""

from contextlib import contextmanager
from dataclasses import replace
import atexit
import hashlib
import os
from pathlib import Path
import re
import shutil
import threading
import time
from uuid import uuid4
import json

import bridges
from director_core import CharacterAdapter, Plan
from film_core import film_error, identifier
from film_profile_assets import host_dir, root as models_root
from store import Conflict

NODE = "480"
EDITOR_SECONDS = 7200
EDITORS = {}
EDITOR_LOCK = threading.RLock()
_next_cleanup = 0


def verified(repo, binding):
    if repo is None:
        raise film_error("Open this shot inside its Film project.", "film_shot_adapter", 409)
    try:
        from film_training import resolve_adapter
    except ModuleNotFoundError as exc:
        if exc.name != "film_training":
            raise
        raise film_error("The local LTX training registry is unavailable.", "film_shot_adapter", 503) from None
    item = resolve_adapter(repo, binding.id, "ltx25", character_id=binding.character)
    if item.get("model") != "ltx25" or item["sha256"] != binding.sha256:
        raise film_error(
            "The saved LTX adapter no longer matches its verified Film revision.", "film_shot_adapter", 409
        )
    return item


def options(director):
    state, _ = director.repo.snapshot()
    plan = (state.get("plan") or {}).get("shots", [])
    # Films without training jobs can render and edit normally.
    with director.repo.store.connection() as db:
        table = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='film_trained_adapters'"
        ).fetchone()
        rows = db.execute("SELECT body FROM film_trained_adapters ORDER BY rowid DESC").fetchall() if table else []
    entries = []
    for row in rows:
        item = json.loads(row["body"])
        if item.get("model") == "ltx25":
            entries.append(
                {
                    key: item.get(key)
                    for key in ("id", "characterId", "name", "revision", "trigger", "sha256", "baseSha256")
                }
            )
    return {
        "planRevision": state["revision"],
        "shots": [{"id": s["id"], "prompt": s["prompt"], "binding": s.get("characterAdapter")} for s in plan],
        "adapters": entries,
    }


def save(director, data):
    expected = data.get("expectedPlanRevision")
    if not expected or "binding" not in data:
        raise Conflict("Save and reload the Film plan before assigning a character adapter.")
    shot_id = identifier(data.get("shot"), "Select the shot for this adapter.")
    binding = CharacterAdapter.parse(data["binding"])
    if binding:
        verified(director.repo, binding)
    with director.repo.store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        director.repo.check_idle(db)
        state = director.repo.load(db)
        if state["revision"] != expected:
            raise Conflict("The Film plan changed. Reopen the shot before assigning its adapter.")
        plan = Plan.parse(state["plan"])
        if not any(s.id == shot_id for s in plan.shots):
            raise film_error("This shot belongs to a different Film.", "film_shot_adapter", 404)
        shots = tuple(replace(s, adapter=binding) if s.id == shot_id else s for s in plan.shots)
        director.repo.write_plan(db, state, replace(plan, shots=shots))
    return options(director)


def safe_folder(base, name):
    target = base / name
    target.mkdir(exist_ok=True)
    if target.resolve() != base.resolve() / name or target.is_symlink():
        raise film_error("The local character adapter cache points outside its scope.", "film_shot_adapter", 409)
    return target


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def create_alias(item, destination):
    if not destination.exists():
        staged = destination.with_name("." + uuid4().hex + ".partial")
        try:
            with Path(item["path"]).open("rb") as source, staged.open("xb") as output:
                shutil.copyfileobj(source, output, 1024 * 1024)
            if checksum(staged) != item["sha256"]:
                raise film_error(
                    "The registered LTX adapter changed while it was copied.", "film_shot_adapter", 422
                )
            if os.name == "nt":
                os.rename(staged, destination)
            else:
                os.link(staged, destination)
        finally:
            staged.unlink(missing_ok=True)
    if destination.is_symlink() or destination.resolve() != destination or checksum(destination) != item["sha256"]:
        raise film_error("The native LTX adapter cache failed verification.", "film_shot_adapter", 422)


def remove_if_idle(folder, destination, digest):
    from filelock import FileLock, Timeout

    # A crashed process releases its OS locks. Other Studio processes can still hold this Film's alias.
    for file in folder.glob("*.lease"):
        if file.is_symlink() or file.resolve() != file or not re.fullmatch(r"[a-f0-9]{32}\.lease", file.name):
            return
        try:
            with FileLock(file).acquire(timeout=0):
                pass
            file.unlink(missing_ok=True)
        except Timeout:
            return
    if destination.resolve() == destination and destination.is_file() and checksum(destination) == digest:
        destination.unlink(missing_ok=True)


def reap_abandoned():
    global _next_cleanup

    with EDITOR_LOCK:
        if time.monotonic() < _next_cleanup:
            return
        _next_cleanup = time.monotonic() + 60
    leases = host_dir() / "native-leases"
    if not leases.is_dir() or leases.resolve() != leases:
        return
    from filelock import FileLock, Timeout

    for folder in leases.glob("*/*"):
        scope, digest = folder.parent.name, folder.name
        if (
            not re.fullmatch(r"[0-9a-f]{24}", scope)
            or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or folder.resolve() != folder
            or not folder.is_dir()
        ):
            continue
        dest = models_root() / "loras/Simplibator-Shot-LoRA" / scope / (digest + ".safetensors")
        try:
            with FileLock(folder / "publish.lock", timeout=0):
                remove_if_idle(folder, dest, digest)
        except (OSError, Timeout):
            continue


@contextmanager
def alias(repo, binding):
    from filelock import FileLock

    reap_abandoned()
    item = verified(repo, binding)
    scope = hashlib.sha256(str(repo.store.root.resolve()).encode()).hexdigest()[:24]
    model_folder = models_root() / "loras"
    model_folder.mkdir(exist_ok=True, parents=True)
    group = safe_folder(model_folder, "Simplibator-Shot-LoRA")
    parent = safe_folder(group, scope)
    dest = parent / (binding.sha256 + ".safetensors")
    leases = host_dir() / "native-leases"
    leases.mkdir(exist_ok=True, parents=True)
    scope_dir = safe_folder(leases, scope)
    folder = safe_folder(scope_dir, binding.sha256)
    guard = FileLock(folder / "publish.lock", timeout=30)
    claim = FileLock(folder / (uuid4().hex + ".lease"), thread_local=False)
    with guard:
        create_alias(item, dest)
        claim.acquire()
    try:
        yield {
            **binding.dto(),
            "family": "ltx25",
            "baseSha256": item["baseSha256"],
            "trainingRevision": item["revision"],
            "trigger": item.get("trigger", ""),
            "name": item.get("name", ""),
            "comfyName": str(dest.relative_to(model_folder)),
        }
    finally:
        with guard:
            claim.release()
            Path(claim.lock_file).unlink(missing_ok=True)
            remove_if_idle(folder, dest, binding.sha256)


def editor_alias(repo, binding):
    # Native tabs remain usable for the same two hours as the Studio editor session. Reopening shares the same alias.
    key = (str(repo.store.root.resolve()), binding.id)
    with EDITOR_LOCK:
        old = EDITORS.get(key)
        if old:
            verified(repo, binding)
            _, ctx, info = old
            disk = models_root() / "loras" / info["comfyName"]
            if disk.resolve() != disk or not disk.is_file() or checksum(disk) != binding.sha256:
                raise film_error(
                    "Reopen the verified character adapter after restoring its native cache.",
                    "film_shot_adapter",
                    422,
                )
            old[0].cancel()
        else:
            ctx = alias(repo, binding)
            info = ctx.__enter__()

        def finish():
            with EDITOR_LOCK:
                if EDITORS.get(key, (None,))[0] is timer:
                    EDITORS.pop(key, None)
                    ctx.__exit__(None, None, None)

        timer = threading.Timer(EDITOR_SECONDS, finish)
        timer.daemon = True
        EDITORS[key] = (timer, ctx, info)
        timer.start()
        return {**info, "strength": binding.strength}


@atexit.register
def close_editors():
    with EDITOR_LOCK:
        for timer, ctx, _ in list(EDITORS.values()):
            timer.cancel()
            try:
                ctx.__exit__(None, None, None)
            except OSError:
                # A later startup can remove any remaining alias once its OS lease is released.
                continue
        EDITORS.clear()


def with_trigger(prompt, adapter):
    trigger = adapter.get("trigger", "")
    if not re.fullmatch(r"[A-Za-z0-9_]{3,40}", trigger):
        raise film_error("This trained character has an invalid trigger token.", "film_shot_adapter", 422)
    return (
        prompt
        if re.search(r"(?<!\w)" + re.escape(trigger) + r"(?!\w)", prompt)
        else prompt + "\nCharacter reference: " + trigger + "."
    )


def apply(graph, adapter):
    if not adapter:
        return graph
    if NODE in graph:
        raise film_error("The LTX character adapter node is already occupied.", "film_shot_adapter", 422)
    # Both sampling passes use LTXVDualCFGGuider, including separate guiders in the two-boundary variant.
    for node in graph.values():
        if node["class_type"] == "LTXVDualCFGGuider" and node["inputs"]["model"] == ["384", 0]:
            node["inputs"]["model"] = [NODE, 0]
    graph[NODE] = bridges.node(
        "LoraLoaderModelOnly", model=["384", 0], lora_name=adapter["comfyName"], strength_model=adapter["strength"]
    )
    return graph

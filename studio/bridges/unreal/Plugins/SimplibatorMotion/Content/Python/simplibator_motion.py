"""Editor-only import for an extracted StudioGame project. No network or process APIs."""
import hashlib
import json
from pathlib import Path
import re
import unreal as ue


def _read_bundle():
    root = Path(ue.Paths.convert_relative_path_to_full(ue.Paths.project_dir())).resolve()
    src = root / "Studio" / "Character.glb"
    doc = root / "Studio" / "manifest.json"
    if src.resolve() != src or doc.resolve() != doc or doc.stat().st_size > 8192:
        raise ValueError("Invalid Studio project paths.")
    data = json.loads(doc.read_bytes())
    for name in ("projectId", "asset", "version", "rig", "rigVersion"):
        if not re.fullmatch("[0-9a-f]{32}", data[name]):
            raise ValueError("Invalid Studio revision.")
    if (type(data["schema"]) is not int or data["schema"] != 1 or data["engine"] != "5.9"
            or type(data["loop"]) is not bool or type(data["playable"]) is not bool):
        raise ValueError("Unsupported Studio manifest.")
    digest = hashlib.sha256()
    with src.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    if data["sha256"] != digest.hexdigest():
        raise ValueError("Character bytes differ from the selected Studio revision.")
    folder = "/Game/Simplibator/P" + data["projectId"] + "/V" + data["version"] + "_" + data["sha256"][:12]
    content = root / "Content" / folder.removeprefix("/Game/")
    if content.resolve() != content:
        raise ValueError("The destination is outside this game's content tree.")
    return root, src, data, folder


def _pair(objects):
    meshes = [a for a in objects if isinstance(a, ue.SkeletalMesh)]
    clips = [a for a in objects if isinstance(a, ue.AnimSequence)]
    if len(meshes) != 1 or len(clips) != 1:
        raise RuntimeError("Expected one Skeletal Mesh and one Animation Sequence. Check the Interchange import log.")
    mesh, clip = meshes[0], clips[0]
    skeleton = mesh.get_editor_property("skeleton")
    if not skeleton or skeleton != clip.get_editor_property("skeleton") or clip.get_play_length() <= 0:
        raise RuntimeError("The mesh and animation must share a skeleton and have nonzero duration.")
    return mesh, clip


def _receipt(root):
    path = root / "Saved" / "Simplibator" / "Imported.json"
    if path.resolve() != path or (path.exists() and path.stat().st_size > 16384):
        raise ValueError("Invalid local receipt.")
    return path


def _existing():
    root, _, data, folder = _read_bundle()
    path = _receipt(root)
    if not path.is_file():
        raise RuntimeError("Use Tools > Import Studio character first.")
    record = json.loads(path.read_bytes())
    paths = [record["mesh"], record["clip"]]
    if record["source"] != data or not all(p.startswith(folder + "/") and
            re.fullmatch(r"/Game/[A-Za-z0-9_./]+", p) and ".." not in p for p in paths):
        raise RuntimeError("The import record belongs to a different project or revision.")
    mesh, clip = _pair([ue.load_asset(p) for p in paths])
    if [mesh.get_path_name(), clip.get_path_name()] != paths:
        raise RuntimeError("The imported assets were moved. Check the original revision.")
    return mesh, clip, data


def import_character():
    root, src, data, folder = _read_bundle()
    if _receipt(root).exists():
        mesh, clip, _ = _existing()
        ue.EditorAssetLibrary.sync_browser_to_objects([mesh.get_path_name(), clip.get_path_name()])
        return mesh, clip
    library = ue.EditorAssetLibrary
    if library.does_directory_exist(folder) or (root / "Content" / folder.removeprefix("/Game/")).exists():
        raise RuntimeError("Destination already exists. Inspect the previous import or extract to a fresh folder.")
    task = ue.AssetImportTask()
    for name, value in {"filename": str(src), "destination_path": folder, "automated": True,
                        "replace_existing": False, "save": False}.items():
        task.set_editor_property(name, value)
    ue.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    objects = list(task.get_objects())
    mesh, clip = _pair(objects)
    if any(not obj.get_path_name().startswith(folder + "/") for obj in objects):
        raise RuntimeError("Unexpected import location. Assets have not been saved by the bridge.")
    if not library.save_directory(folder, only_if_is_dirty=False, recursive=True):
        raise RuntimeError("Could not save the new import folder.")
    path = _receipt(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as out:
        json.dump({"source": data, "mesh": mesh.get_path_name(), "clip": clip.get_path_name(),
                   "engine": ue.SystemLibrary.get_engine_version(),
                   "seconds": clip.get_play_length()}, out, indent=2)
    ue.log("SIMPLIBATOR_MOTION_IMPORTED " + clip.get_path_name())
    return mesh, clip


def open_motion():
    _, clip, _ = _existing()
    if not ue.get_editor_subsystem(ue.AssetEditorSubsystem).open_editor_for_assets([clip]):
        raise RuntimeError("Could not open the animation editor.")


def place_copy():
    mesh, clip, data = _existing()
    actors = ue.get_editor_subsystem(ue.EditorActorSubsystem)
    if data["playable"]:
        if not hasattr(ue, "StudioRunner"):
            raise RuntimeError("Build StudioGameEditor before placing the playable character.")
        if any(isinstance(actor, ue.StudioRunner) for actor in actors.get_all_level_actors()):
            raise RuntimeError("This level already has a player. Open another level to place a new one.")
        actor_type, height = ue.StudioRunner, 96
    else:
        actor_type, height = ue.SkeletalMeshActor, 0
    with ue.ScopedEditorTransaction("Place Studio character"):
        actor = actors.spawn_actor_from_class(actor_type, ue.Vector(0, 0, height))
        if not actor:
            raise RuntimeError("Open an editable level first.")
        try:
            if data["playable"]:
                for key in ("walk_speed", "sprint_speed", "jump_speed", "camera_distance", "mesh_yaw", "mesh_scale"):
                    actor.set_editor_property(key, data["settings"][key])
                actor.apply_runner_settings()
            component = actor.get_component_by_class(ue.SkeletalMeshComponent)
            component.set_skeletal_mesh_asset(mesh)
            component.override_animation_data(clip, data["loop"], True, 0.0, 1.0)
            actor.set_actor_label("Studio " + data["version"][:8])
            actors.set_selected_level_actors([actor])
        except Exception:
            actors.destroy_actor(actor)
            raise
    return actor

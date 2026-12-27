"""Read-only Unreal discovery. Installed files are not proof of a capture run."""
import json
import os
from pathlib import Path

SETUP_URL = "https://dev.epicgames.com/documentation/metahuman/character-animation-from-mono-video-capture-in-unreal-engine-and-unreal-editor-for-fortnite"
PLUGIN_URL = "https://www.fab.com/listings/4095b8e0-3eff-44f1-acb4-cb40b99228b9"
MAX_JSON = 1024 * 1024


def _json(path):
    try:
        with Path(path).open("rb") as stream:
            data = stream.read(MAX_JSON + 1)
        if len(data) > MAX_JSON:
            return None
        value = json.loads(data)
        return value if isinstance(value, dict) else None
    except (OSError, ValueError, RecursionError):
        return None


def _candidates():
    """Use explicit configuration and known installation records, never scan disks."""
    configured = os.environ.get("STUDIO_UNREAL_ROOT")
    if configured:
        yield Path(configured)
        return
    if os.name == "nt":
        yield Path("C:/AI-Studio/UE59")
    program = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Epic Games"
    if program.is_dir():
        yield from sorted(program.glob("UE_*"), reverse=True)[:32]
    data = Path(os.environ.get("ProgramData", "C:/ProgramData"))
    record = _json(data / "Epic/UnrealEngineLauncher/LauncherInstalled.dat") or {}
    installations = record.get("InstallationList", [])
    if isinstance(installations, list):
        for item in installations[:64]:
            if isinstance(item, dict) and str(item.get("AppName", "")).startswith("UE_"):
                location = item.get("InstallLocation")
                if isinstance(location, str) and location:
                    yield Path(location)
    if os.name == "nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"SOFTWARE\Epic Games\Unreal Engine\Builds") as key:
                for index in range(min(winreg.QueryInfoKey(key)[1], 64)):
                    _, value, kind = winreg.EnumValue(key, index)
                    if kind == winreg.REG_SZ and value:
                        yield Path(value)
        except OSError:
            pass


def _plugins(root):
    """Report observed descriptors, not enabled modules or installed model weights."""
    names = []
    base = root / "Engine/Plugins"
    visited = 0
    for folder, directories, files in os.walk(base, followlinks=False):
        visited += 1
        depth = len(Path(folder).relative_to(base).parts)
        if visited > 6000:
            break
        directories[:] = sorted(d for d in directories if d not in {"Binaries", "Content", "Intermediate", "Source"}) if depth < 6 else []
        for name in sorted(files):
            if name.lower().endswith(".uplugin") and any(word in name.lower() for word in ("metahuman", "markerless", "python", "capturemanager", "ikrig")):
                record = _json(Path(folder) / name)
                if record is not None:
                    label = record.get("FriendlyName", Path(name).stem)
                    names.append({"id": Path(name).stem, "name": str(label)[:160]})
                    if len(names) >= 64:
                        return names
    return names


def inspect_unreal(roots=None):
    """No process execution, network, download, EULA acceptance or project edits."""
    candidates = []
    seen = set()
    for root in (_candidates() if roots is None else roots):
        root = Path(root)
        try:
            root = root.resolve()
        except OSError:
            continue
        if str(root).casefold() in seen:
            continue
        seen.add(str(root).casefold())
        version = _json(root / "Engine/Build/Build.version")
        editor = root / "Engine/Binaries/Win64/UnrealEditor.exe"
        if not version or not editor.is_file():
            continue
        values = [version.get(k) for k in ("MajorVersion", "MinorVersion", "PatchVersion")]
        if any(type(n) is not int or not 0 <= n <= 999 for n in values):
            continue
        candidates.append((tuple(values), root, editor))
        if len(seen) >= 64:
            break
    common = {"automaticCapture": False, "captureVerified": False,
              "facialCurveImport": False, "setupUrl": SETUP_URL, "pluginUrl": PLUGIN_URL,
              "requirements": ["Windows", "One performer", "Static camera", "Official Markerless Motion Capture plugin"],
              "configuration": "STUDIO_UNREAL_ROOT"}
    if not candidates:
        return {**common, "installed": False, "status": "not-detected", "version": None,
                "plugins": [], "reason": "unreal_not_detected"}
    values, root, editor = max(candidates, key=lambda row: row[0])
    return {**common, "installed": True, "status": "unverified", "version": ".".join(map(str, values)),
            "root": str(root), "editor": str(editor), "plugins": _plugins(root),
            "documentedVersion": values[:2] == (5, 9),
            "reason": "engine_capture_acceptance_required"}

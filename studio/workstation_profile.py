"""Local startup inventory and reversible defaults. No engine starts or network calls."""

from contextlib import suppress
from copy import deepcopy
from itertools import islice
import json
import os
from pathlib import Path
import re
import shutil
import stat
from tempfile import NamedTemporaryFile
from threading import Lock, Thread

import bridges
from project_core import WorkspaceError


GIB = 1024**3
_LOCK = Lock()
_snapshot = None


def _local(path):
    if not path.is_absolute() or path.drive.startswith("\\\\"):
        return False
    if os.name == "nt":
        from ctypes import windll
        return windll.kernel32.GetDriveTypeW(path.anchor) in (2, 3, 6)
    return True


def _file(path, size=None):
    try:
        if not _local(path):
            return False
        info = path.lstat()
        return (stat.S_ISREG(info.st_mode) and info.st_size > 0
                and (size is None or info.st_size == size)
                and path.resolve(strict=True) == path)
    except (OSError, RuntimeError):
        return False


def _children(folder):
    """Portable engine distributions have at most one version folder and a bin folder."""
    try:
        if _local(folder) and folder.resolve(strict=True) == folder:
            with os.scandir(folder) as entries:
                return [folder / entry.name for entry in islice(entries, 48)]
    except (OSError, RuntimeError):
        pass
    return []


def _native(directory, executable):
    root = bridges.ROOT / directory
    for folder in [root, *_children(root)]:
        if _file(folder / executable) or _file(folder / "bin" / executable):
            return True
    return False


def _godot():
    for path in _children(bridges.ROOT / "Godot"):
        if (path.name.endswith("_console.exe") and _file(path)
                and _file(path.with_name(path.name.removesuffix("_console.exe") + ".exe"))):
            return True
    return False


# Fixed setup for the UE 5.9 ARM64 workflow. Metadata can reject a different
# release but never contributes a path. Presence is not a build or device test.
_ANDROID_VERSIONS = {
    "UE59/Engine/Build/Build.version": {"MajorVersion": 5, "MinorVersion": 9},
    "UE59/Engine/Config/Android/Android_SDK.json": {
        "platforms": "android-36", "build-tools": "36.0.0", "ndk": "27.2.12479018", "cmake": "3.22.1",
    },
}
_ANDROID_FILES = (
    "Android/JDK21/bin/java.exe",
    "Android/JDK21/bin/javac.exe",
    "Android/Sdk/licenses/android-sdk-license",
    "Android/Sdk/platform-tools/adb.exe",
    "Android/Sdk/platforms/android-36/android.jar",
    "Android/Sdk/build-tools/36.0.0/aapt.exe",
    "Android/Sdk/build-tools/36.0.0/apksigner.bat",
    "Android/Sdk/build-tools/36.0.0/lib/apksigner.jar",
    "Android/Sdk/build-tools/36.0.0/zipalign.exe",
    "Android/Sdk/cmake/3.22.1/bin/cmake.exe",
    "Android/Sdk/ndk/27.2.12479018/toolchains/llvm/prebuilt/windows-x86_64/bin/clang++.exe",
    "UE59/Engine/Binaries/Win64/UnrealEditor-Cmd.exe",
    "UE59/Engine/Binaries/Win64/UnrealPak.exe",
    "UE59/Engine/Build/BatchFiles/Build.bat",
    "UE59/Engine/Build/BatchFiles/RunUAT.bat",
    "UE59/Engine/Build/Android/Java/gradle/gradlew.bat",
    "UE59/Engine/Build/Android/Java/gradle/gradle/wrapper/gradle-wrapper.jar",
    "UE59/Engine/Source/ThirdParty/ICU/icu4c-78_1/lib/Android/ARM64/Release/libicu.a",
)


def _unreal_android():
    root = bridges.ROOT
    if not _local(root):
        return False
    try:
        # Reject redirects before probing descendants, including network junctions.
        checked = set()
        for name in (*_ANDROID_FILES, *_ANDROID_VERSIONS):
            path = root / name
            for folder in reversed(path.parents):
                if folder in checked:
                    continue
                info = folder.lstat()
                if (not stat.S_ISDIR(info.st_mode)
                        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                    return False
                checked.add(folder)
            if not _file(path):
                return False
            if name in _ANDROID_VERSIONS:
                with path.open("rb") as source:
                    raw = source.read(4097)
                if len(raw) > 4096:
                    return False
                data = json.loads(raw)
                if not isinstance(data, dict) or any(data.get(k) != v for k, v in _ANDROID_VERSIONS[name].items()):
                    return False
        return True
    except (OSError, RuntimeError, ValueError):
        return False


def _qwen():
    # Inspect only the model Studio uses, even when other private models exist.
    root = Path(os.environ.get("OLLAMA_MODELS") or bridges.ROOT / "models/ollama")
    name, tag = bridges.LLM.split(":")
    manifest = root / "manifests/registry.ollama.ai/library" / name / tag
    try:
        if not _file(manifest):
            return False
        with manifest.open("rb") as source:
            raw = source.read(65537)
        if len(raw) > 65536:
            return False
        data = json.loads(raw)
        layers = data.get("layers") if isinstance(data, dict) else None
        if not isinstance(layers, list) or not 1 <= len(layers) <= 32:
            return False
        found = False
        for layer in layers:
            if not isinstance(layer, dict):
                return False
            digest = layer.get("digest")
            if (not isinstance(digest, str) or not re.fullmatch("sha256:[a-f0-9]{64}", digest)
                    or type(layer.get("size")) is not int
                    or not _file(root / "blobs" / digest.replace(":", "-"), layer["size"])):
                return False
            found |= layer.get("mediaType") == "application/vnd.ollama.image.model"
        return found
    except (OSError, ValueError, RecursionError):
        return False


def _entry(key, name, present):
    return {"id": key, "name": name, "present": bool(present)}


def _h3_present():
    # Optional packs can depend on a newer pin catalog than the running desktop.
    try:
        import film_profile_assets
        import h3_pack
        root = film_profile_assets.root()
        return all(_file(root / name, size) for name, size, _ in h3_pack.FILES if name != h3_pack.REF2VA)
    except (ImportError, KeyError, OSError, RuntimeError):
        return False


def _inventory():
    import stage_music_ace_install as ace

    tools = [
        _entry("comfyui", "ComfyUI", _file(bridges.MODEL_DIR.parent / "main.py")),
        _entry("ollama", "Ollama", _file(bridges.ROOT / "Ollama/ollama.exe")),
        _entry("blender", "Blender", _native("Blender", "blender.exe")),
        _entry("ffmpeg", "FFmpeg", bridges.portable_ffmpeg() or _native("FFmpeg", "ffmpeg.exe")),
        _entry("godot", "Godot", _godot()),
        _entry("unreal", "Unreal Engine", _file(bridges.ROOT / "UE59/Engine/Binaries/Win64/UnrealEditor.exe")),
        _entry("unreal_android", "Android · UE 5.9 (ARM64)", _unreal_android()),
    ]
    manifest = bridges.LTX_MANIFEST
    ltx = all(any(_file(bridges.MODEL_DIR / name, manifest["files"][name][0]) for name in names)
              for names in manifest["roles"].values())
    # The Director FL2VA graph uses four files. The optional Ref2VA is a separate capability.
    models = [
        _entry("sd15", "Stable Diffusion 1.5", _file(bridges.MODEL_DIR / "checkpoints" / bridges.CHECKPOINT)),
        _entry("ltx25", "LTX 2.5", ltx),
        _entry("h3", "MiniMax H3 · FL2VA", _h3_present()),
        _entry("qwen25", "Qwen 2.5 7B", _qwen()),
        _entry(ace.TOOL, "ACE-Step 1.5 Turbo", _file(ace.destination() / ace.NAME, ace.BYTES)),
    ]
    return tools, models


def _adapter():
    """Read Windows display mappings. Discard device descriptions and registry IDs."""
    if os.name != "nt":
        return None, None
    import winreg

    candidates = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\VIDEO") as mappings:
            for index in range(16):
                try:
                    value = winreg.QueryValueEx(mappings, fr"\Device\Video{index}")[0]
                    match = re.fullmatch(
                        r"\\Registry\\Machine\\(SYSTEM\\CurrentControlSet\\Control\\Video\\\{[a-f0-9-]{36}\}\\\d{4})",
                        value, re.I)
                    if not match:
                        continue
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, match[1]) as key:
                        name = winreg.QueryValueEx(key, "DriverDesc")[0].lower()
                        size = winreg.QueryValueEx(key, "HardwareInformation.qwMemorySize")[0]
                    vendor = next((v for v in ("NVIDIA", "AMD", "Intel") if v.lower() in name), None)
                    if vendor and type(size) is int and 0 < size <= 1024 * GIB:
                        candidates.append((size, vendor))
                except (OSError, TypeError, AttributeError):
                    continue
    except OSError:
        pass
    size, vendor = max(candidates, default=(None, None))
    return vendor, size


def _ram():
    try:
        import psutil
        return psutil.virtual_memory().total
    except (ImportError, OSError):
        pass
    if os.name == "nt":
        import ctypes

        class MemoryStatus(ctypes.Structure):
            _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32),
                        ("physical", ctypes.c_uint64), ("remaining", ctypes.c_uint64 * 6)]

        state = MemoryStatus()
        state.length = ctypes.sizeof(state)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(state)):
            return state.physical or None
    return None


def _hardware():
    vendor, vram = _adapter()
    try:
        location = bridges.ROOT
        if os.getenv("STUDIO_PORTABLE") == "1" or not location.is_dir():
            location = Path(os.environ.get("LOCALAPPDATA") or Path.home())
        disk = shutil.disk_usage(location).free if _local(location) else None
    except OSError:
        disk = None
    return dict(cpuThreads=os.cpu_count(), ramBytes=_ram(), gpu=vendor, vramBytes=vram, freeDiskBytes=disk)


def _preference():
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".config")
    folder = base / "Simplibator"
    if os.getenv("STUDIO_PORTABLE") == "1":
        folder /= "PortableStudio"
    return folder / "workstation-mode.txt"


def _mode():
    path = _preference()
    try:
        if not _local(path) or path.parent.resolve() != path.parent:
            return "off"
        if not os.path.lexists(path):
            return "auto"
        if _file(path) and path.stat().st_size <= 8:
            return "auto" if path.read_bytes().strip() == b"auto" else "off"
    except (OSError, RuntimeError):
        pass
    return "off"


def _plan(mode, hardware, tools, models):
    ram, vram = hardware["ramBytes"], hardware["vramBytes"]
    tier = "unknown"
    if vram:
        if vram <= 8 * GIB or (ram and ram < 15 * GIB):
            tier = "light"
        elif vram >= 23 * GIB and ram and ram >= 31 * GIB:
            tier = "high"
        else:
            tier = "balanced"
    installed = {item["id"] for item in tools + models if item["present"]}
    # The default Gemma INT8 text encoder alone occupies about 14.3 GiB.
    # Keep host headroom, preserve all render dimensions, and never force GPU-only.
    hybrid = (mode == "auto" and hardware["gpu"] == "NVIDIA" and vram and vram <= 16 * GIB
              and ram and ram >= 23 * GIB and {"comfyui", "ltx25"} <= installed)
    settings = dict(game="light" if mode == "auto" and tier == "light" else "standard",
                    video="hybrid" if hybrid else "standard")
    return dict(mode=mode, tier=tier, hardware=hardware, tools=tools, models=models,
                settings=settings, purchases=False)


def profile(*, refresh=False):
    global _snapshot
    with _LOCK:
        if refresh or _snapshot is None:
            _snapshot = _plan(_mode(), _hardware(), *_inventory())
        return deepcopy(_snapshot)


def start():
    """Optional background warmup. A first operation can also initialize the cache."""
    Thread(target=profile, daemon=True, name="studio-inventory").start()


def configure(mode):
    global _snapshot
    if mode not in ("auto", "off"):
        raise WorkspaceError("Choose automatic or standard settings.", "workstation_mode", 422)
    with _LOCK:
        path = _preference()
        temp = None
        try:
            if not _local(path) or path.parent.resolve() != path.parent:
                raise OSError
            path.parent.mkdir(parents=True, exist_ok=True)
            if os.path.lexists(path) and not _file(path):
                raise OSError
            with NamedTemporaryFile(dir=path.parent, delete=False) as out:
                temp = Path(out.name)
                out.write((mode + "\n").encode("ascii"))
            temp.replace(path)
            temp = None
        except (OSError, RuntimeError) as exc:
            raise WorkspaceError("The workstation preference could not be saved.", "workstation_save", 409) from exc
        finally:
            with suppress(OSError):
                if temp is not None:
                    temp.unlink(missing_ok=True)
        if _snapshot is None:
            _snapshot = _plan(mode, _hardware(), *_inventory())
        else:
            _snapshot = _plan(mode, _snapshot["hardware"], _snapshot["tools"], _snapshot["models"])
        return deepcopy(_snapshot)


def game_args():
    return ["--resolution", "768x512", "--max-fps", "30"] if profile()["settings"]["game"] == "light" else []


def encoder_device():
    return "cpu" if profile()["settings"]["video"] == "hybrid" else "default"

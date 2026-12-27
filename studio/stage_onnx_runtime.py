"""Locate an existing NumPy and ONNX Runtime installation before starting a speech child."""
import os
import re
import sys
from importlib import metadata
from pathlib import Path


def find_cpu_runtime(minimum, override):
    if os.getenv(override):
        candidates = [Path(os.environ[override])]
    else:
        try:
            from stage_runners_audio import piper_paths
            library, _ = piper_paths("tetiana")
            candidates = [library]
        except ImportError:
            candidates = []
    candidates.extend(Path(p) for p in sys.path if p and Path(p).is_dir())
    for folder in candidates:
        if not (folder / "onnxruntime").is_dir() or not (folder / "numpy").is_dir():
            continue
        distributions = metadata.distributions(path=[str(folder)])
        for package in distributions:
            if (package.metadata.get("Name") or "").lower() not in {"onnxruntime", "onnxruntime-gpu"}:
                continue
            version = re.match(r"^(\d+)\.(\d+)(\.|$)", package.version)
            if version and (int(version[1]), int(version[2])) >= minimum:
                return folder
    return None


def speech_environment(*package_settings):
    system = {"SYSTEMROOT", "WINDIR", "PATH", "PATHEXT", "TEMP", "TMP", "TMPDIR", "USERPROFILE", "HOME",
              "HOMEDRIVE", "HOMEPATH", "LOCALAPPDATA", "APPDATA", "LD_LIBRARY_PATH", "NUMBER_OF_PROCESSORS",
              "PROCESSOR_ARCHITECTURE", "LANG", "LC_ALL", "STUDIO_PIPER_DEPS"}
    allowed = system.union(package_settings)
    return {**{key: value for key, value in os.environ.items() if key.upper() in allowed},
            "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}

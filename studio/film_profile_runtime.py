"""Per-take Comfy memory policy and measured, local-only memory telemetry."""

from contextlib import contextmanager
import csv
from functools import lru_cache
import os
import re
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
import time

import bridges
from film_core import film_error
from film_profile_assets import root as models_root

GIB = 1024**3
SHARED = bridges.COMFY
FLAGS = {
    "action": ("--cache-classic", "--reserve-vram", "1.5"),
    "ram": ("--lowvram", "--disable-dynamic-vram", "--disable-smart-memory", "--reserve-vram", "1.5"),
    "vram": ("--gpu-only", "--disable-dynamic-vram"),
}
CACHE_LOCK = threading.Lock()
_CACHE = (0, {})


@lru_cache(maxsize=3)
def installed_quantizations(path, size, modified_ns):
    # Inspect the native Comfy installation responsible for model loading, not the Studio Python environment.
    source = path.read_text(encoding="utf-8") if size < 2 * 1024**2 else ""
    return {"w4a8": "asym_w4a8_int8" in source, "nvfp4": "nvfp4" in source}


def hardware(force=False):
    global _CACHE
    with CACHE_LOCK:
        if not force and time.monotonic() < _CACHE[0]:
            return _CACHE[1]
        try:
            stats = bridges.read_json(SHARED + "/system_stats", timeout=3)
        except (OSError, ValueError):
            stats = {}
        gpu = next((d for d in stats.get("devices", []) if d.get("type") == "cuda"), {})
        system = stats.get("system", {})
        result = {
            "gpu": gpu.get("name"),
            "index": gpu.get("index", 0),
            "totalVram": gpu.get("vram_total"),
            "freeVram": gpu.get("vram_free"),
            "totalRam": system.get("ram_total"),
            "freeRam": system.get("ram_free"),
            "computeCapability": None,
            "comfy": system.get("comfyui_version"),
            "torch": system.get("pytorch_version"),
        }
        cmd = shutil.which("nvidia-smi")
        if cmd:
            try:
                run = subprocess.run(
                    [
                        cmd,
                        "-i",
                        str(result["index"]),
                        "--query-gpu=name,memory.total,memory.free,compute_cap",
                        "--format=csv,noheader,nounits",
                    ],
                    capture_output=True,
                    timeout=4,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if run.returncode == 0:
                    name, total, free, cap = next(
                        csv.reader(run.stdout.decode().splitlines(), skipinitialspace=True)
                    )
                    result.update(
                        gpu=name,
                        totalVram=int(total) * 1024**2,
                        freeVram=int(free) * 1024**2,
                        computeCapability=cap,
                    )
            except (OSError, ValueError, StopIteration, subprocess.TimeoutExpired):
                pass
        if not result["totalRam"]:
            try:
                import psutil

                mem = psutil.virtual_memory()
                result.update(totalRam=mem.total, freeRam=mem.available)
            except (ImportError, OSError):
                pass
        try:
            quant = bridges.MODEL_DIR.parent / "comfy/quant_ops.py"
            stat = quant.stat()
            result["nativeFormats"] = installed_quantizations(quant, stat.st_size, stat.st_mtime_ns)
        except (OSError, UnicodeError):
            result["nativeFormats"] = {}
        _CACHE = (time.monotonic() + 5, result)
        return result


class Monitor:
    def __init__(self, endpoint, process=None):
        self.endpoint = endpoint
        self.process = process
        self.stop = threading.Event()
        self.values = {
            "sampledPeakDeviceVramBytes": 0,
            "sampledPeakHostRamBytes": 0,
            "peakWorkerRssBytes": 0,
            "samples": 0,
        }

    def sample(self):
        try:
            data = bridges.read_json(self.endpoint + "/system_stats", timeout=2)
            dev = next((d for d in data.get("devices", []) if d.get("type") == "cuda"), None)
            sys = data["system"]
            if dev:
                value = dev["vram_total"] - dev["vram_free"]
                self.values["sampledPeakDeviceVramBytes"] = max(self.values["sampledPeakDeviceVramBytes"], value)
            self.values["sampledPeakHostRamBytes"] = max(
                self.values["sampledPeakHostRamBytes"], sys["ram_total"] - sys["ram_free"]
            )
            self.values["samples"] += 1
        except (OSError, KeyError, TypeError, ValueError):
            pass
        if self.process:
            try:
                import psutil
            except ImportError:
                return
            try:
                info = psutil.Process(self.process.pid).memory_info()
                peak = getattr(info, "peak_wset", None) or info.rss
                self.values["peakWorkerRssBytes"] = max(self.values["peakWorkerRssBytes"], peak)
            except (OSError, psutil.Error):
                pass

    def watch(self):
        while not self.stop.is_set():
            self.sample()
            self.stop.wait(1.5)


@contextmanager
def measured(endpoint, process=None):
    monitor = Monitor(endpoint, process)
    worker = threading.Thread(target=monitor.watch, daemon=True, name="film-ltx-memory")
    worker.start()
    try:
        yield monitor.values
    finally:
        monitor.stop.set()
        worker.join(timeout=4)
        monitor.sample()


def installation():
    core = bridges.MODEL_DIR.parent
    # The executable and all launch arguments are host-controlled. Project JSON carries enum identifiers only.
    exe = core.parent / "python_embeded/python.exe"
    if not exe.is_file():
        import sys

        exe = Path(sys.executable)
    main = core / "main.py"
    if not main.is_file() or not (core / "comfy/cli_args.py").is_file():
        raise film_error("The installed local ComfyUI runtime could not be located.", "film_profile_comfy", 503)
    return exe, main


def worker_environment():
    allowed = {
        "SYSTEMROOT",
        "WINDIR",
        "SYSTEMDRIVE",
        "PATH",
        "PATHEXT",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "TEMP",
        "TMP",
        "HOME",
        "NUMBER_OF_PROCESSORS",
        "PROCESSOR_ARCHITECTURE",
        "CUDA_PATH",
        "CUDA_VISIBLE_DEVICES",
        "CUDA_MODULE_LOADING",
        "PYTORCH_CUDA_ALLOC_CONF",
        "TORCH_CUDA_ARCH_LIST",
        "LD_LIBRARY_PATH",
        "LANG",
        "LC_ALL",
    }
    return {key: value for key, value in os.environ.items() if key.upper() in allowed}


def stop_process(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(12)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(8)


@contextmanager
def service(mode):
    if mode == "auto":
        with measured(SHARED) as stats:
            yield SHARED, {"service": "shared", "policy": "auto", "flags": [], "memory": stats}
        return
    if mode not in FLAGS:
        raise film_error("Select a supported Comfy memory policy.", "film_profile", 422)
    exe, main = installation()
    with tempfile.TemporaryDirectory(prefix="sf-ltx-") as path:
        local = Path(path)
        user = local / "user"
        user.mkdir()
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        endpoint = f"http://127.0.0.1:{port}"
        args = [
            str(exe),
            "-s",
            str(main),
            "--listen",
            "127.0.0.1",
            "--port",
            str(port),
            "--offline",
            "--disable-auto-launch",
            "--disable-all-custom-nodes",
            "--disable-assets",
            "--preview-method",
            "none",
            "--base-directory",
            path,
            "--models-directory",
            str(models_root()),
            "--user-directory",
            str(user),
            "--database-url",
            "sqlite:///:memory:",
            *FLAGS[mode],
        ]
        with (local / "comfy.log").open("wb") as log:
            process = subprocess.Popen(
                args,
                cwd=main.parent,
                env=worker_environment(),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            try:
                deadline = time.monotonic() + 100
                while process.poll() is None and time.monotonic() < deadline:
                    try:
                        status = bridges.read_json(endpoint + "/system_stats", timeout=2)
                        argv = status.get("system", {}).get("argv", [])
                        if path in argv and "--offline" in argv and all(flag in argv for flag in FLAGS[mode]):
                            break
                    except (OSError, ValueError):
                        pass
                    time.sleep(0.35)
                else:
                    raise film_error(
                        "The isolated Comfy worker could not start with the selected memory policy.",
                        "film_profile_comfy",
                        503,
                    )
                with measured(endpoint, process) as stats:
                    run = {"service": "isolated", "policy": mode, "flags": list(FLAGS[mode]), "memory": stats}
                    yield endpoint, run
            finally:
                stop_process(process)
        # Keep only aggregate evidence from the worker. Logs and reference inputs remain temporary.
        log_text = (local / "comfy.log").read_text(encoding="utf-8", errors="replace")
        unloaded = [float(x) for x in re.findall(r"([0-9]+(?:\.[0-9]+)?) MB offloaded", log_text)]
        if unloaded:
            run["largestReportedOffloadMiB"] = max(unloaded)

"""Run the bundled Blender importer out of process."""
from pathlib import Path
import json
import math
import subprocess
import tempfile


FORMATS = {".fbx", ".bvh", ".glb", ".gltf"}
MAX_INPUT = 128 * 1024 * 1024
MAX_OUTPUT = 256 * 1024 * 1024


def convert_animation(source: Path, outdir: Path, scale: float = 1.0) -> dict:
    source, outdir = Path(source).resolve(), Path(outdir).resolve()
    if source.suffix.lower() not in FORMATS or not source.is_file():
        raise ValueError("Оберіть локальний файл FBX, BVH, GLB або glTF.")
    if not 0 < source.stat().st_size <= MAX_INPUT:
        raise ValueError("Файл анімації має поміститися у 128 МіБ.")
    if type(scale) not in (int, float) or not math.isfinite(scale) or not .001 <= scale <= 1000:
        raise ValueError("Масштаб імпорту має бути від 0,001 до 1000.")
    blender = next(Path("C:/AI-Studio/Blender").glob("*/blender.exe"), None)
    if blender is None:
        raise RuntimeError("Для перетворення цього формату потрібен Blender.")
    outdir.mkdir(parents=True, exist_ok=True)
    worker = Path(__file__).with_name("animation_blender.py")
    with tempfile.TemporaryDirectory(prefix="motion-", dir=outdir) as sandbox:
        scratch = Path(sandbox)
        with (outdir/"animation-import.log").open("wb") as log:
            try:
                result = subprocess.run(
                    [str(blender), "--background", "--factory-startup", "--disable-autoexec",
                     "--python-exit-code", "3", "--python", str(worker), "--",
                     str(source), str(scratch), str(scale)],
                    cwd=scratch, stdout=log, stderr=subprocess.STDOUT,
                    timeout=360, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("Імпорт тривав понад шість хвилин. Спробуйте коротший кліп.") from exc
        report_path = scratch/"animation-report.json"
        report = json.loads(report_path.read_text(encoding="utf8")) if report_path.is_file() else {}
        if result.returncode:
            raise ValueError(report.get("error", "Blender не зміг прочитати анімацію з цього файлу."))
        asset = scratch/"normalized.glb"
        clips = report.get("clips")
        if (not asset.is_file() or not 20 < asset.stat().st_size <= MAX_OUTPUT
                or not isinstance(clips, list) or (not clips and not report.get("skeletons"))):
            raise ValueError("Не вдалось підготувати скелет або кліп, або файл перевищив 256 МіБ.")
        path = outdir/"normalized.glb"
        asset.replace(path)
    return {**report, "file": path}

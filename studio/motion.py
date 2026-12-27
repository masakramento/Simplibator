"""Render the two editable motion studies with the local Blender and FFmpeg."""
from pathlib import Path
import os
import subprocess
import tempfile


def generate_motion(action, prompt, outdir):
    blender = next(Path("C:/AI-Studio/Blender").glob("*/blender.exe"), None)
    encoder = next(Path("C:/AI-Studio/FFmpeg").rglob("ffmpeg.exe"), None)
    scene = Path(os.environ["STUDIO_EXAMPLES"]) / "Bridge.blend"
    if not blender or not encoder or not scene.exists():
        raise RuntimeError("Для цього етюду потрібні сцена містка, Blender і FFmpeg.")
    helper = Path(__file__).with_name("motion_render.py")
    with tempfile.TemporaryDirectory(dir=outdir) as temporary:
        with (outdir / "render.log").open("w", encoding="utf8") as log:
            subprocess.run([str(blender), "-b", str(scene), "--python-exit-code", "3",
                            "-P", str(helper), "--", action, str(outdir), temporary],
                           stdout=log, stderr=subprocess.STDOUT, check=True, timeout=450)
            subprocess.run([str(encoder), "-y", "-loglevel", "error", "-framerate", "12",
                            "-i", str(Path(temporary)/"frame-%04d.png"), "-pix_fmt", "yuv420p",
                            "-c:v", "libx264", "-movflags", "+faststart", str(outdir/"motion.mp4")],
                           stdout=log, stderr=subprocess.STDOUT, check=True, timeout=90)
    return {"kind":"video", "preview":"motion.mp4", "url":"motion.blend", "source":"Blender · Cycles",
            "reply":"Готовий редагований етюд із ключовими кадрами. Побажання збережено в описі версії.",
            "meta":{"preset": action, "frames":36, "fps":12}}

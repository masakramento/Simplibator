"""Serve the real scoped Studio API with a video sink that performs no inference."""

import hashlib
from pathlib import Path
import runpy
import sys

STUDIO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STUDIO))
import bridges


def capture(action, prompt, outdir, reference=None, *, video_preset, reference_sha256):
    assert action == "video", action
    if reference:
        assert hashlib.sha256(reference.read_bytes()).hexdigest() == reference_sha256
    target = outdir / "preview.mp4"
    target.write_bytes(b"video routing fixture")
    return {"kind": "video", "preview": target.name, "url": target.name,
            "meta": {"preset": video_preset, "receivedSha256": reference_sha256}}


bridges.generate = capture
runpy.run_path(str(STUDIO / "server.py"), run_name="__main__")

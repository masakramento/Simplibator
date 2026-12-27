"""Build a closed Windows preview from reviewed, tracked client files only."""
from hashlib import sha256
from pathlib import Path, PurePosixPath
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
# Official CPython Windows x64 embeddable distribution, PyPI filelock universal wheel.
PYTHON = "90b4e5b9898b72d744650524bff92377c367f44bd5fbd09e3148656c080ad907"
FILELOCK = "301241438c57936ef93f4243a94f2559022268bfcf9b375a9a72eb0f8db8358e"
TYPES = {".css", ".cs", ".cpp", ".godot", ".gd", ".h", ".html", ".js", ".json", ".mjs",
         ".py", ".tscn", ".txt", ".uplugin"}
GUIDE = """Simplibator Studio / Windows x64 preview

Extract the complete archive to a local folder. Run Studio/launch/Studio.exe.
Windows may warn that this preview is unsigned. Verify its digest before use.
The full local editor runs on 127.0.0.1:8191. Data is saved in your Windows profile.
Do not place this preview over an existing installation. Keep your original projects.
No AI weights, engine licenses, project content, bot credentials or server are bundled.
Optional tools are installed separately. For local media recipes add your own trusted
FFmpeg and FFprobe builds to Studio/FFmpeg/bin. Existing Studio tools are detected.
Register through Simplibator HUB before productive use. Offline work is available afterwards. ChatGPT requires the official Codex client and
your own sign-in. Telegram pairing is optional. This portable build does not include
the owner's personal routing service, delivery worker or WebRTC packages.

For a new account sign in at https://simplibator.com/ and request a PC code.
In Studio open Simplibator HUB / Phone. Install the optional pinned WebRTC components
from files.pythonhosted.org with your confirmation. See studio/peer_wheels.json
for versions, licenses and SHA-256 digests. Enter the PC code and select only
the projects you want to share. Scan the QR code on your phone, or open the link
in your email. Enter the six digits within ten minutes. Keep Studio open.
The QR and the link are private. Do not forward them or share your codes.

Runtime includes CPython 3.13.14 (PSF license and notices in runtime/LICENSE.txt)
and filelock 4.2.4 (MIT in runtime/filelock-4.2.4.dist-info/licenses/LICENSE).
Sources: https://www.python.org/downloads/release/python-31314/
https://pypi.org/project/filelock/4.2.4/
See studio/web/vendor for notices covering the packaged web components.
"""


def build(folder, launcher, target):
    if target.resolve().is_relative_to(ROOT) or target.exists():
        raise ValueError("Choose a fresh file outside the source checkout.")
    paths = subprocess.check_output(["git", "ls-files", "-z", "--", "studio"], cwd=ROOT).decode().split("\0")
    manifest = {}

    def add(name, data):
        file = PurePosixPath(name)
        if file.is_absolute() or ".." in file.parts or ":" in name or "\\" in name or name.lower() in manifest:
            raise ValueError("Unsafe or duplicate package entry.")
        manifest[name.lower()] = (name, sha256(data).hexdigest())
        archive.writestr("Studio/" + name, data)

    with zipfile.ZipFile(target, "x", zipfile.ZIP_DEFLATED) as archive:
        for name in paths:
            if not name or name.startswith("studio/tests/"):
                continue
            path = ROOT / name
            if (path.resolve() != path or not path.is_file() or path.suffix not in TYPES and path.name != "LICENSE"
                    or len(path.parts) > len(ROOT.parts)+2 and name.split("/")[1] not in ("web", "bridges")):
                raise ValueError("Unexpected client file: " + name)
            add(name, path.read_bytes())
        add("LICENSE", (ROOT / "LICENSE").read_bytes())
        add("launch/Studio.exe", launcher.read_bytes())
        add("launch/Studio.ps1", (ROOT / "launch/StudioPortable.ps1").read_bytes())
        add("START.txt", GUIDE.encode("utf-8"))
        for filename, digest in [("python-embed.zip", PYTHON), ("filelock.whl", FILELOCK)]:
            source = folder / filename
            if sha256(source.read_bytes()).hexdigest() != digest:
                raise ValueError("Dependency checksum mismatch.")
            with zipfile.ZipFile(source) as bundle:
                for name in bundle.namelist():
                    if not name.endswith("/"):
                        add("runtime/" + name, bundle.read(name))
        if not {"runtime/license.txt", "runtime/filelock-4.2.4.dist-info/licenses/license",
                "studio/server.py", "studio/web/workflows.mjs", "studio/social_reviews.py",
                "studio/social_review_inbox.py", "studio/social_review_telegram.py"} <= manifest.keys():
            raise ValueError("Incomplete package.")
        add("SHA256SUMS.txt", "".join(f"{h}  {n}\n" for n,h in sorted(manifest.values())).encode())
    print(len(manifest), target.stat().st_size, sha256(target.read_bytes()).hexdigest())


if __name__ == "__main__":
    build(*map(Path, sys.argv[1:]))

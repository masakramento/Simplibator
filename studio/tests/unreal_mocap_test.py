"""Discovery must never represent installed files as working motion capture."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from unreal_mocap import inspect_unreal, MAX_JSON


class UnrealDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def engine(self, name="UE_5.9", version=None):
        root = self.root / name
        (root / "Engine/Build").mkdir(parents=True)
        (root / "Engine/Binaries/Win64").mkdir(parents=True)
        (root / "Engine/Binaries/Win64/UnrealEditor.exe").write_bytes(b"not executed")
        (root / "Engine/Build/Build.version").write_text(json.dumps(version or {
            "MajorVersion": 5, "MinorVersion": 9, "PatchVersion": 0}), encoding="utf-8")
        return root

    def test_missing_engine_has_no_capture_capability(self):
        report = inspect_unreal([self.root / "missing"])
        self.assertFalse(report["installed"])
        self.assertFalse(report["automaticCapture"])
        self.assertFalse(report["facialCurveImport"])

    def test_installed_descriptors_are_unverified_and_never_executed(self):
        root = self.engine()
        plugins = root / "Engine/Plugins/Marketplace/MetaHumanMarkerless"
        plugins.mkdir(parents=True)
        (plugins / "MetaHumanMarkerless.uplugin").write_text('{"FriendlyName":"Markerless Motion Capture"}')
        report = inspect_unreal([root])
        self.assertEqual(report["version"], "5.9.0")
        self.assertEqual(report["status"], "unverified")
        self.assertEqual(report["plugins"][0]["name"], "Markerless Motion Capture")
        self.assertFalse(report["automaticCapture"])
        self.assertFalse(report["captureVerified"])

    def test_selects_numeric_version_and_deduplicates_roots(self):
        old = self.engine("UE_5.8", {"MajorVersion": 5, "MinorVersion": 8, "PatchVersion": 9})
        new = self.engine()
        report = inspect_unreal([old, new, new])
        self.assertEqual(report["version"], "5.9.0")
        self.assertTrue(report["documentedVersion"])

    def test_bad_metadata_or_missing_binary_is_not_an_installation(self):
        root = self.engine(version={"MajorVersion": True, "MinorVersion": "9", "PatchVersion": 0})
        self.assertFalse(inspect_unreal([root])["installed"])
        (root / "Engine/Build/Build.version").write_bytes(b" " * (MAX_JSON + 1))
        self.assertFalse(inspect_unreal([root])["installed"])
        (root / "Engine/Binaries/Win64/UnrealEditor.exe").unlink()
        self.assertFalse(inspect_unreal([root])["installed"])

    def test_explicit_root_does_not_fall_back_to_another_installation(self):
        root = self.engine()
        with patch.dict("os.environ", {"STUDIO_UNREAL_ROOT": str(root)}):
            self.assertEqual(inspect_unreal()["version"], "5.9.0")
        with patch.dict("os.environ", {"STUDIO_UNREAL_ROOT": str(self.root / "missing")}):
            self.assertFalse(inspect_unreal()["installed"])


if __name__ == "__main__":
    unittest.main()

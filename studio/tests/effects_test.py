"""Create a portable test fixture to exercise Godot's actual attachment tree."""

from pathlib import Path
import os
import sys
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from effects import export_effect, validate_effect


def preset(target, instance, *, bone=None, color="#ffc95d", rate=28, enabled=True):
    return {
        "schema": 1, "name": instance, "preset": "fireflies", "color": color, "size": 0.9,
        "rate": rate, "target": target, "instance": instance, "bone": bone,
        "offset": [0, 0.25, 0], "enabled": enabled,
    }


class Effects(unittest.TestCase):
    def test_wrong_instance(self):
        with self.assertRaises(ValueError):
            validate_effect(preset("map", "hero-a"))

    def test_no_bone_on_lantern(self):
        with self.assertRaises(ValueError):
            validate_effect(preset("object", "lantern-a", bone="right_hand"))

    def test_bad_offset(self):
        effect = preset("character", "hero-a")
        effect["offset"] = [0, float("nan"), 0]
        with self.assertRaises(ValueError):
            validate_effect(effect)

    def test_preserves_independent_targets(self):
        first = preset("object", "lantern-a")
        second = preset("object", "lantern-b")
        clean = validate_effect(first)
        clean["offset"][1] = 4.2
        self.assertNotEqual(first["offset"], clean["offset"])
        self.assertEqual(second["offset"], first["offset"])

    def test_default_enabled(self):
        config = preset("map", "map")
        del config["enabled"]
        self.assertTrue(validate_effect(config)["enabled"])


if __name__ == "__main__":
    result = unittest.main(exit=False)
    if not result.result.wasSuccessful():
        sys.exit(1)
    if target := os.environ.get("STUDIO_EFFECT_TEST_OUT"):
        folder = Path(target)
        config = [
            preset("map", "map"), preset("object", "bridge"), preset("object", "lantern-a"),
            preset("object", "lantern-b", color="#39e4ff", rate=39),
            preset("character", "hero-a", bone="right_hand"),
            preset("character", "hero-b", enabled=False),
        ]
        artifact = export_effect(config, folder)
        with ZipFile(folder / artifact["url"]) as archive:
            archive.extractall(folder)

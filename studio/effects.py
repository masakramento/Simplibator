"""Definitions and portable Godot bundles for Studio effects."""

import json
import math
import os
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile


GAME = Path(__file__).with_name("bridges") / "game"
GAME_FILES = ("project.godot", "World.tscn", "world.gd", "studio_fx.gd")
TARGETS = {
    "map": {"map"},
    "object": {"bridge", "lantern-a", "lantern-b"},
    "character": {"hero-a", "hero-b"},
}
PRESETS = {"fireflies", "sparks", "aura"}
BONES = {"head", "right_hand"}
MAX_EFFECTS = 48


def number(value, minimum, maximum):
    return type(value) in (int, float) and minimum <= value <= maximum and math.isfinite(value)


def validate_effect(data):
    if not isinstance(data, dict) or type(data.get("schema")) is not int or data["schema"] != 1:
        raise ValueError("Невідомий формат ефекту.")
    name = data.get("name")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
        raise ValueError("Введіть назву ефекту до 100 символів.")
    preset = data.get("preset")
    if not isinstance(preset, str) or preset not in PRESETS:
        raise ValueError("Виберіть тип ефекту.")
    color = data.get("color")
    if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise ValueError("Виберіть колір ефекту.")
    size = data.get("size")
    rate = data.get("rate")
    if not number(size, .1, 3) or not number(rate, 1, 100) or int(rate) != rate:
        raise ValueError("Розмір має бути від 0,1 до 3, кількість — від 1 до 100.")
    target = data.get("target")
    instance = data.get("instance")
    if not isinstance(target, str) or not isinstance(instance, str) or instance not in TARGETS.get(target, ()):
        raise ValueError("Виберіть ціль ефекту.")
    bone = data.get("bone")
    if bone is not None and (target != "character" or not isinstance(bone, str) or bone not in BONES):
        raise ValueError("Виберіть доступну кістку персонажа.")
    offset = data.get("offset")
    if not isinstance(offset, list) or len(offset) != 3 or not all(number(i, -5, 5) for i in offset):
        raise ValueError("Зміщення по кожній осі має бути від −5 до 5 метрів.")
    enabled = data.get("enabled", True)
    if type(enabled) is not bool:
        raise ValueError("Некоректний стан увімкнення ефекту.")
    return {
        "schema": 1, "name": name.strip(), "preset": preset, "color": color.lower(),
        "size": float(size), "rate": int(rate), "target": target, "instance": instance,
        "bone": bone, "offset": [float(i) for i in offset], "enabled": enabled,
    }


def manifest(configs):
    if not isinstance(configs, (list, tuple)) or len(configs) > MAX_EFFECTS:
        raise ValueError(f"У сцені підтримується до {MAX_EFFECTS} ефектів.")
    return json.dumps({"schema": 1, "effects": [validate_effect(item) for item in configs]},
                      ensure_ascii=False, indent=2, allow_nan=False)


def write_effects(path, configs):
    path = Path(path)
    path.write_text(manifest(configs) + "\n", encoding="utf8")


def export_effect(data, outdir):
    configs = list(data) if isinstance(data, (list, tuple)) else [data]
    settings = manifest(configs)
    base = Path(os.environ.get("STUDIO_EXAMPLES", Path(__file__).parents[2]))
    scene = base / "Bridge.glb"
    if not scene.is_file():
        raise RuntimeError("Не знайдено декорації містка для демонстраційної сцени.")
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    with ZipFile(outdir / "EffectsDemo.zip", "w", ZIP_DEFLATED) as archive:
        for name in GAME_FILES:
            archive.write(GAME / name, name)
        archive.write(scene, scene.name)
        archive.writestr("effects.json", settings)
    return {
        "kind": "effect", "preview": None, "url": "EffectsDemo.zip", "source": "Godot 4",
        "reply": "Розпакуйте проєкт, відкрийте project.godot і запустіть сцену клавішею F5.",
    }

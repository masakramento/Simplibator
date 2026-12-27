"""Validate the rig resource stored in the Studio history and export an armature."""
from pathlib import Path
import json
import math
import re
import shutil
import subprocess
import tempfile

COLOR = re.compile(r"#[0-9a-fA-F]{6}\Z")
ID = re.compile(r"[A-Za-z0-9_-]{1,100}\Z")


def count_list(value, limit, message):
    if not isinstance(value,list) or len(value) > limit:
        raise ValueError(message)
    return value


def number(value, lo, hi):
    if type(value) not in (float,int) or not lo <= value <= hi:
        raise ValueError("Координати, довжини або час виходять за допустимий діапазон.")


def name(value):
    if not isinstance(value,str) or not value.strip() or len(value) > 100:
        raise ValueError("Вкажіть назву скелета, кістки або руху (до 100 символів).")


def index(items):
    result = {}
    for item in items:
        uid = item.get("id") if isinstance(item,dict) else None
        if (not isinstance(uid,str) or not ID.fullmatch(uid) or
                uid in result or uid in {"__proto__","prototype","constructor"}):
            raise ValueError("Некоректний або повторний ID.")
        result[uid] = item
    return result


def validate_rig(rig):
    if not isinstance(rig,dict) or rig.get("schema") != 1:
        raise ValueError("Невідомий формат скелета.")
    name(rig.get("name"))
    points = index(count_list(rig.get("points"),600,"Потрібен список точок (до 600)."))
    bones = index(count_list(rig.get("bones"),300,"Потрібен список кісток (до 300)."))
    clips = index(count_list(rig.get("clips"),30,"Потрібен список рухів (до 30)."))
    if not clips:
        raise ValueError("Додайте хоча б одну анімацію.")
    for p in points.values():
        number(p.get("x"),-1e5,1e5)
        number(p.get("y"),-1e5,1e5)
    for b in bones.values():
        name(b.get("name"))
        if not isinstance(b.get("color"),str) or not COLOR.fullmatch(b["color"]):
            raise ValueError("Некоректний колір кістки.")
        if any(not isinstance(b.get(k),str) or b[k] not in points for k in ("a","b")):
            raise ValueError("Кістка посилається на відсутню точку.")
        a,c = points[b["a"]],points[b["b"]]
        if math.hypot(c["x"]-a["x"],c["y"]-a["y"]) < .001:
            raise ValueError("Кістка не може мати нульову довжину.")
        if "parent" not in b or (b["parent"] is not None and (not isinstance(b["parent"],str) or b["parent"] not in bones)):
            raise ValueError("Батьківську кістку не знайдено.")
        number(b.get("anchor"),0,1)
        number(b.get("defaultLength"),.001,300_000)
    for uid in bones:
        visited = set()
        while uid is not None:
            if uid in visited:
                raise ValueError("Прив’язка створює цикл.")
            visited.add(uid)
            uid = bones[uid].get("parent")
    for clip in clips.values():
        name(clip.get("name"))
        duration = clip.get("duration")
        number(duration,.01,300)
        if type(clip.get("loop")) is not bool or not isinstance(clip.get("tracks"),dict):
            raise ValueError("Некоректні параметри анімації.")
        for bone_id,track in clip["tracks"].items():
            if bone_id not in bones or not isinstance(track,dict):
                raise ValueError("Доріжка посилається на відсутню кістку.")
            number(track.get("speed"),.25,4)
            previous_time = -1
            for key in count_list(track.get("keys"),1000,"Некоректні ключові кадри."):
                if not isinstance(key,dict):
                    raise ValueError("Некоректний ключовий кадр.")
                time = key.get("time")
                number(time,0,duration)
                if time <= previous_time:
                    raise ValueError("Ключові кадри мають іти за зростанням часу.")
                previous_time = time
                number(key.get("x"),-1e5,1e5)
                number(key.get("y"),-1e5,1e5)
                number(key.get("angle"),-1000,1000)
                number(key.get("length"),.001,300_000)


def export_rig(rig, directory, *, skin=None, mesh=None):
    blender = next(Path("C:/AI-Studio/Blender").glob("*/blender.exe"),None)
    if not blender:
        raise RuntimeError("Для експорту потрібен Blender.")
    if not rig["bones"]:
        raise ValueError("Спочатку додайте хоча б одну кістку.")
    directory.mkdir(parents=True,exist_ok=True)
    if all((directory / f"rig.{ext}").is_file() for ext in ("blend","glb")):
        return
    with tempfile.TemporaryDirectory(dir=directory) as scratch:
        work = Path(scratch)
        (work/"rig.json").write_text(json.dumps(rig,ensure_ascii=False),encoding="utf8")
        if skin:
            (work/"skin.json").write_text(json.dumps(skin),encoding="utf8")
            if mesh:
                shutil.copyfile(mesh,work/"input.glb")
        with (directory/"export.log").open("w",encoding="utf8") as log:
            subprocess.run([str(blender),"-b","--factory-startup","--python-exit-code","3","-P",
                            str(Path(__file__).with_name("rig_export.py")),"--",str(work)],
                           stdout=log,stderr=subprocess.STDOUT,check=True,timeout=400)
        for suffix in ("glb","blend"):
            (work/f"rig.{suffix}").replace(directory/f"rig.{suffix}")
        if skin:
            return json.loads((work/"skin-report.json").read_text(encoding="utf8"))

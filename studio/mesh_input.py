"""Validate self-contained user GLBs before passing them to Blender."""
import json
import math
import struct


MAX_GLB = 64 * 1024 * 1024


def receive_glb(stream, size, path):
    if not 20 <= size <= MAX_GLB:
        raise ValueError("Виберіть файл GLB розміром до 64 МБ.")
    with path.open("xb") as output:
        remaining = size
        while remaining:
            block = stream.read(min(remaining, 1 << 20))
            if not block:
                raise ValueError("Завантаження моделі перервано.")
            output.write(block)
            remaining -= len(block)
    validate_glb(path)


def validate_glb(path):
    size = path.stat().st_size
    if not 20 <= size <= MAX_GLB:
        raise ValueError("Некоректний розмір GLB.")
    with path.open("rb") as file:
        signature, version, declared, json_length, chunk = struct.unpack("<4sIII4s",file.read(20))
        if (signature != b"glTF" or version != 2 or declared != size or chunk != b"JSON" or
                not 2 <= json_length <= min(size-20, 16*1024*1024)):
            raise ValueError("Потрібен коректний бінарний glTF 2.0 (.glb).")
        try:
            description = json.loads(file.read(json_length))
        except (UnicodeError, ValueError, RecursionError) as exc:
            raise ValueError("Файл GLB містить пошкоджений опис сітки.") from exc
    if not isinstance(description,dict) or not description.get("meshes"):
        raise ValueError("У файлі немає сітки.")
    if description.get("skins"):
        raise ValueError("Сітка вже має скелет. Виберіть GLB без попереднього ригу.")
    for key in ("images","buffers"):
        items = description.get(key,[])
        if not isinstance(items,list) or any(not isinstance(item,dict) or "uri" in item for item in items):
            raise ValueError("Потрібен GLB із вбудованою геометрією та текстурами.")


def fit_options(query):
    def get(name,default):
        return query.get(name,[default])[0]

    def bounded(name,default,lo,hi):
        try:
            value = float(get(name, default))
        except (ValueError, TypeError) as exc:
            raise ValueError("Некоректні параметри вирівнювання.") from exc
        if not math.isfinite(value) or not lo <= value <= hi:
            raise ValueError("Параметр вирівнювання виходить за межі діапазону.")
        return value

    fit = get("fit","height")
    if fit not in {"height","none"}:
        raise ValueError("Невідомий режим вирівнювання.")
    return {"fit":fit, "scale":bounded("scale",1,.05,20),
            "yaw":bounded("yaw",0,-180,180),
            "offset":[bounded(axis,0,-100,100) for axis in ("x","y","z")]}

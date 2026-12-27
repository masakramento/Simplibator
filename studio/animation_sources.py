"""Receive user-selected animation files and resolve only their supplied sidecars."""
from email.parser import BytesParser
from email import policy
from pathlib import PurePosixPath
from urllib.parse import unquote,urlsplit
import base64
import binascii
import json
import math
import mimetypes

from animation_glb import pack_glb
from animation_import import convert_animation


MAX_UPLOAD = 128*1024*1024
SUFFIXES = {".glb",".gltf",".fbx",".bvh",".json"}
IMAGES = {"image/png","image/jpeg","image/webp"}


def parse_upload(content_type, body):
    if not content_type.lower().startswith("multipart/form-data;") or "\r" in content_type or "\n" in content_type:
        raise ValueError("Виберіть файл у формі імпорту.")
    form = BytesParser(policy=policy.default).parsebytes(
        b"Content-Type: "+content_type.encode("ascii")+b"\r\nMIME-Version: 1.0\r\n\r\n"+body)
    if not form.is_multipart():
        raise ValueError("Файл форми пошкоджено.")
    primary, options, files = None, {}, {}
    for part in form.iter_parts():
        key = part.get_param("name",header="content-disposition")
        if key in {"name","rig","scale","source"}:
            value = part.get_payload(decode=True)
            if not value or len(value)>500:
                continue
            options[key] = value.decode("utf8").strip()
        elif key in {"file","sidecar"}:
            name = str(part.get_filename() or "").replace("\\","/")
            leaf = PurePosixPath(name).name
            if leaf in {"",".",".."} or any(ord(c)<32 for c in leaf) or len(leaf)>200:
                raise ValueError("Некоректне ім’я файла.")
            if leaf in files:
                raise ValueError("Два файли мають однакову назву.")
            files[leaf] = part.get_payload(decode=True)
            if key == "file":
                if primary:
                    raise ValueError("Виберіть один основний файл.")
                primary = leaf
    if not primary or PurePosixPath(primary).suffix.lower() not in SUFFIXES:
        raise ValueError("Підтримуються FBX, BVH, GLB, glTF та JSON Студії.")
    if len(files)>65:
        raise ValueError("Забагато супутніх файлів.")
    return primary, files, options


def uri_bytes(uri, sidecars):
    if not isinstance(uri,str):
        raise ValueError("Некоректне посилання glTF.")
    if uri.startswith("data:"):
        prefix, sep, encoded = uri.partition(",")
        if not sep or not prefix.endswith(";base64"):
            raise ValueError("Потрібен base64 для вбудованих файлів glTF.")
        try:
            return base64.b64decode(encoded,validate=True),prefix[5:-7]
        except binascii.Error as exc:
            raise ValueError("Пошкоджені дані glTF.") from exc
    target = urlsplit(unquote(uri))
    if target.scheme or target.netloc or target.path.startswith(("/","\\")) or ".." in target.path.replace("\\","/").split("/"):
        raise ValueError("glTF може використовувати лише файли, вибрані разом із моделлю.")
    leaf = PurePosixPath(target.path.replace("\\","/")).name
    if leaf not in sidecars:
        raise ValueError(f"Додайте файл «{leaf}», на який посилається glTF.")
    return sidecars[leaf],mimetypes.guess_type(leaf)[0]


def pack_gltf(source, files):
    document = json.loads(source)
    if not isinstance(document,dict) or document.get("asset",{}).get("version") != "2.0":
        raise ValueError("Потрібен glTF 2.0.")
    data, offsets = bytearray(), []
    for buffer in document.get("buffers",[]):
        part,_ = uri_bytes(buffer.get("uri"),files)
        declared = buffer["byteLength"]
        if type(declared) is not int or not 0 <= declared <= len(part):
            raise ValueError("Неповний буфер glTF.")
        data.extend(b"\0"*(-len(data)%4))
        offsets.append(len(data))
        data.extend(part[:declared])
    views = document.setdefault("bufferViews",[])
    for view in views:
        i = view["buffer"]
        if type(i) is not int or not 0 <= i < len(offsets):
            raise ValueError("Некоректне посилання на буфер glTF.")
        view["byteOffset"] = view.get("byteOffset",0)+offsets[i]
        view["buffer"] = 0
    for image in document.get("images",[]):
        if "uri" not in image:
            continue
        content,mime = uri_bytes(image.pop("uri"),files)
        if mime not in IMAGES:
            raise ValueError("Текстури glTF мають бути PNG, JPEG або WebP.")
        data.extend(b"\0"*(-len(data)%4))
        views.append({"buffer":0,"byteOffset":len(data),"byteLength":len(content)})
        data.extend(content)
        image.update(bufferView=len(views)-1,mimeType=mime)
    if len(data)>MAX_UPLOAD:
        raise ValueError("Вбудовані дані glTF завеликі.")
    document["buffers"] = [{"byteLength":len(data)}] if data else []
    return pack_glb(document,data)


def normalize(primary, files, options, folder):
    suffix = PurePosixPath(primary).suffix.lower()
    scale = float(options.get("scale","1"))
    if not math.isfinite(scale) or not .001 <= scale <= 1000:
        raise ValueError("Масштаб імпорту має бути від 0,001 до 1000.")
    source = folder/("source"+suffix)
    source.write_bytes(files[primary])
    if suffix == ".json":
        return source,None,[]
    if suffix == ".gltf":
        source = folder/"input.glb"
        source.write_bytes(pack_gltf(files[primary],files))
    if suffix in {".glb",".gltf"} and scale == 1:
        return source,None,[]
    if suffix in {".glb",".gltf"}:
        # Validate internal references before invoking the Blender importer.
        from animation_glb import parse_glb
        safe_document(parse_glb(source.read_bytes())[0])
    report = convert_animation(source,folder,scale)
    return report["file"],report.get("fps"),report.get("warnings",[])


def safe_document(document):
    for key in ("images","buffers"):
        for item in document.get(key,[]):
            if "uri" in item:
                raise ValueError("У GLB потрібні вбудовані буфери й текстури.")
    required = set(document.get("extensionsRequired",[]))
    if required & {"KHR_draco_mesh_compression","EXT_meshopt_compression","KHR_texture_basisu"}:
        raise ValueError("Стиснені Draco, Meshopt або KTX2 ресурси потрібно експортувати без стиснення.")
    if len(document.get("buffers",[]))>1:
        raise ValueError("У GLB має бути один внутрішній буфер.")

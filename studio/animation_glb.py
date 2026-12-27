"""Normalize the skeletal channels of glTF 2.0 and write editable GLB exports."""
import json
import math
import struct


COMPONENTS = {"translation": 3, "rotation": 4, "scale": 3}
INTERPOLATIONS = {"LINEAR", "STEP", "CUBICSPLINE"}
MAX_SAMPLE_VALUES = 700_000


def parse_glb(data):
    if len(data) < 20:
        raise ValueError("Файл GLB неповний.")
    magic, version, length = struct.unpack_from("<4sII", data)
    if magic != b"glTF" or version != 2 or length != len(data):
        raise ValueError("Потрібен коректний файл GLB 2.0.")
    cursor, chunks = 12, {}
    while cursor < length:
        if cursor+8 > length:
            raise ValueError("Заголовок блоку GLB пошкоджено.")
        size, kind = struct.unpack_from("<I4s", data, cursor)
        start = cursor + 8
        cursor = start + size
        if cursor > length or size % 4 or kind in chunks:
            raise ValueError("Структура блоків GLB пошкоджена.")
        chunks[kind] = data[start:cursor]
    try:
        document = json.loads(chunks[b"JSON"])
    except (ValueError, KeyError, UnicodeError) as exc:
        raise ValueError("У GLB немає коректного JSON-опису.") from exc
    if not isinstance(document, dict):
        raise ValueError("Некоректний опис GLB.")
    return document, chunks.get(b"BIN\0", b"")


def pack_glb(document, binary):
    text = json.dumps(document, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    text += b" " * (-len(text) % 4)
    chunks = struct.pack("<I4s",len(text),b"JSON") + text
    if binary or document.get("buffers"):
        binary = bytes(binary)
        binary += b"\0" * (-len(binary) % 4)
        chunks += struct.pack("<I4s",len(binary),b"BIN\0") + binary
    return struct.pack("<4sII",b"glTF",2,12+len(chunks)) + chunks


def unit_quaternion(values):
    length = math.hypot(*values)
    if not math.isfinite(length) or length < 1e-9:
        raise ValueError("Некоректний кватерніон.")
    return [n/length for n in values]


def node_transform(node):
    if "matrix" not in node:
        return [list(node.get("translation",[0,0,0])),
                unit_quaternion(node.get("rotation",[0,0,0,1])),
                list(node.get("scale",[1,1,1]))]
    m = node["matrix"]
    if len(m) != 16 or any(type(n) not in (int,float) or not math.isfinite(n) for n in m):
        raise ValueError("Некоректна матриця вузла.")
    columns = [m[i:i+3] for i in (0,4,8)]
    scales = [math.hypot(*col) for col in columns]
    if min(scales) < 1e-9:
        raise ValueError("Масштаб вузла не може дорівнювати нулю.")
    r0, r1, r2 = (list(x/s for x in col) for col,s in zip(columns,scales))
    if any(abs(sum(x*y for x,y in zip(a,b))) > .001 for a,b in ((r0,r1),(r0,r2),(r1,r2))):
        raise ValueError("Вузли зі зсувом осей (shear) потребують конвертації.")
    determinant = (r0[0]*(r1[1]*r2[2]-r1[2]*r2[1])
                   - r0[1]*(r1[0]*r2[2]-r1[2]*r2[0]) + r0[2]*(r1[0]*r2[1]-r1[1]*r2[0]))
    if determinant < 0:
        scales[0] *= -1
        r0 = [-x for x in r0]
    a,d,g = r0
    b,e,h = r1
    c,f,i = r2
    trace = a + e + i
    if trace > 0:
        k = math.sqrt(trace+1)*2
        q = [(h-f)/k,(c-g)/k,(d-b)/k,k/4]
    elif a > max(e,i):
        k = math.sqrt(1+a-e-i)*2
        q = [k/4,(b+d)/k,(c+g)/k,(h-f)/k]
    elif e > i:
        k = math.sqrt(1+e-a-i)*2
        q = [(b+d)/k,k/4,(f+h)/k,(c-g)/k]
    else:
        k = math.sqrt(1+i-a-e)*2
        q = [(c+g)/k,(f+h)/k,k/4,(d-b)/k]
    return [m[12:15],unit_quaternion(q),scales]


def accessor(document, binary, index, width):
    accesses = document.get("accessors",[])
    if type(index) is not int or not 0 <= index < len(accesses):
        raise ValueError("Некоректний індекс каналу анімації.")
    a = accesses[index]
    n = a["count"]
    if (type(n) is not int or not 1 <= n <= MAX_SAMPLE_VALUES or
            a.get("componentType") != 5126 or a.get("type") != {1:"SCALAR",3:"VEC3",4:"VEC4"}[width]):
        raise ValueError("Формат або розмір каналу анімації не підтримується.")
    views = document.get("bufferViews",[])

    def unpack(view, offset, count, code, stride=None):
        if type(view) is not int or not 0 <= view < len(views):
            raise ValueError("Некоректне посилання на буфер анімації.")
        b = views[view]
        begin = b.get("byteOffset",0)
        length = b["byteLength"]
        step = stride or b.get("byteStride",code.size)
        if b.get("buffer") != 0 or min(begin,length,offset) < 0 or step < code.size:
            raise ValueError("Некоректне зміщення буфера.")
        if begin+length > len(binary) or offset+(count-1)*step+code.size > length:
            raise ValueError("Буфер анімації неповний.")
        return [list(code.unpack_from(binary,begin+offset+i*step)) for i in range(count)]

    code = struct.Struct("<"+"f"*width)
    values = unpack(a["bufferView"],a.get("byteOffset",0),n,code) if "bufferView" in a else [
        [0.0]*width for _ in range(n)]
    sparse = a.get("sparse")
    if sparse:
        source = sparse["indices"]
        patches = sparse["values"]
        count = sparse["count"]
        if type(count) is not int or not 1 <= count <= n:
            raise ValueError("Некоректні розріджені ключі.")
        kind = {5121:"B",5123:"H",5125:"I"}.get(source["componentType"])
        if not kind:
            raise ValueError("Некоректний індекс розрідженого каналу.")
        positions = unpack(source["bufferView"],source.get("byteOffset",0),count,struct.Struct("<"+kind))
        replacement = unpack(patches["bufferView"],patches.get("byteOffset",0),count,code)
        for (p,),value in zip(positions,replacement):
            if p >= n:
                raise ValueError("Ключ виходить за межі каналу.")
            values[p] = value
    if any(not math.isfinite(v) for row in values for v in row):
        raise ValueError("Канал містить нескінченне значення.")
    return values


def split_animation(document, binary, name, fps=None):
    nodes = document.get("nodes",[])
    if not isinstance(nodes,list) or len(nodes)>4096:
        raise ValueError("Сцена має забагато вузлів.")
    parents = {}
    for i,node in enumerate(nodes):
        for child in node.get("children",[]):
            if type(child) is not int or not 0 <= child < len(nodes) or child in parents:
                raise ValueError("Некоректна ієрархія вузлів.")
            parents[child] = i
    joints = {j for skin in document.get("skins",[]) for j in skin.get("joints",[])}
    animated = set()
    raw_clips = document.get("animations",[])
    clips, warnings = [], []
    seen_values = 0
    for index,animation in enumerate(raw_clips):
        tracks = []
        seen_channels = set()
        for channel in animation.get("channels",[]):
            dest = channel["target"]
            bone,path = dest.get("node"),dest.get("path")
            if path not in COMPONENTS:
                warnings.append("Канали морфінгу та матеріалів пропущено.")
                continue
            if type(bone) is not int or not 0 <= bone < len(nodes):
                raise ValueError("Канал має відсутню ціль.")
            if (bone,path) in seen_channels:
                raise ValueError("В анімації є повторний канал трансформації.")
            seen_channels.add((bone,path))
            animated.add(bone)
            sampler = animation["samplers"][channel["sampler"]]
            interpolation = sampler.get("interpolation","LINEAR")
            t = [row[0] for row in accessor(document,binary,sampler["input"],1)]
            v = accessor(document,binary,sampler["output"],COMPONENTS[path])
            seen_values += len(v) * COMPONENTS[path]
            if seen_values > MAX_SAMPLE_VALUES:
                raise ValueError("Забагато ключових даних в одному імпорті. Розділіть кліпи на файли.")
            factor = 3 if interpolation == "CUBICSPLINE" else 1
            if (interpolation not in INTERPOLATIONS or len(t)*factor != len(v) or
                    t[0] < 0 or any(a >= b for a,b in zip(t,t[1:]))):
                raise ValueError("Некоректні часові мітки або дані ключів.")
            tracks.append({"bone":str(bone),"path":path,"times":t,"values":v,"interpolation":interpolation})
        if tracks:
            start = min(track["times"][0] for track in tracks)
            end = max(track["times"][-1] for track in tracks)
            for track in tracks:
                track["times"] = [max(0,t-start) for t in track["times"]]
            clips.append({"name":str(animation.get("name") or f"Кліп {index+1}")[:100],
                          "duration":max(.001,end-start),"fps":fps,"tracks":tracks,
                          "speed":1,"channelSpeeds":{},"loop":True,"category":"","collection":"",
                          "sourceStart":start})

    # Animated nodes from skeleton-only glTF are already normal transform tracks.
    if not joints:
        joints = animated - {i for i,node in enumerate(nodes) if "mesh" in node}
    if not joints and nodes and not any("mesh" in n for n in nodes):
        joints = set(range(len(nodes)))
    relevant = set(joints)|animated
    for i in tuple(relevant):
        visited = {i}
        while i in parents:
            i = parents[i]
            if i in visited:
                raise ValueError("В ієрархії скелета є цикл.")
            relevant.add(i)
            visited.add(i)
    if not relevant:
        raise ValueError("Файл не містить скелета або рухів вузлів.")
    bones = []
    for i in sorted(relevant):
        if type(i) is not int or not 0 <= i < len(nodes):
            raise ValueError("Скелет посилається на відсутній вузол.")
        t,r,s = node_transform(nodes[i])
        bones.append({"id":str(i),"name":str(nodes[i].get("name") or f"Вузол {i}")[:160],
                      "parent":str(parents[i]) if i in parents else None,
                      "t":t,"r":r,"s":s,"joint":i in joints})
    rig = {"name":name, "bones":bones,"mesh":any("mesh" in n for n in nodes),
           "skin":any("skin" in n and "mesh" in n for n in nodes),
           "coordinateSystem":"glTF: Y вгору, метри",
           "rootCount":sum(b["parent"] is None for b in bones)}
    rest = document.copy()
    rest.pop("animations",None)
    return rig,clips,pack_glb(rest,binary),list(dict.fromkeys(warnings))


def rig_preview(rig):
    """Create a rest GLB for a portable Studio JSON with no embedded mesh."""
    by_id = {int(b["id"]):b for b in rig["bones"]}
    nodes = [{} for _ in range(max(by_id)+1)]
    roots = []
    children = {}
    for index,bone in by_id.items():
        nodes[index] = {"name":bone["name"],"translation":bone["t"],
                        "rotation":bone["r"],"scale":bone["s"]}
        if bone["parent"] is None:
            roots.append(index)
        else:
            children.setdefault(int(bone["parent"]),[]).append(index)
    for index,values in children.items():
        nodes[index]["children"] = values
    return pack_glb({"asset":{"version":"2.0","generator":"Studio"},
                     "scene":0,"scenes":[{"nodes":roots}],"nodes":nodes}, b"")


def export_animation(rest, clip):
    document, binary = parse_glb(rest)
    data = bytearray(binary)
    buffers = document.get("buffers") or [{"byteLength":0}]
    document["buffers"] = buffers
    if len(buffers) != 1:
        raise ValueError("Експорт потребує одного вбудованого буфера.")
    views = document.setdefault("bufferViews",[])
    accessors = document.setdefault("accessors",[])
    animation = {"name":clip["name"],"samplers":[],"channels":[],
                 "extras":{"studioLoop":clip["loop"]}}
    rates = clip.get("channelSpeeds",{})
    speed = clip["speed"]
    rate = lambda track: speed * rates.get(track["bone"]+":"+track["path"],1)
    duration = max((clip["duration"]/rate(t) for t in clip["tracks"]),default=clip["duration"]/speed)

    def append_accessor(rows, label):
        data.extend(b"\0"*(-len(data)%4))
        offset = len(data)
        codec = struct.Struct("<"+"f"*len(rows[0]))
        for row in rows:
            data.extend(codec.pack(*row))
        views.append({"buffer":0,"byteOffset":offset,"byteLength":len(data)-offset})
        value = {"bufferView":len(views)-1,"componentType":5126,"type":label,"count":len(rows)}
        if label == "SCALAR":
            value.update(min=[rows[0][0]],max=[rows[-1][0]])
        accessors.append(value)
        return len(accessors)-1

    for track in clip["tracks"]:
        node = int(track["bone"])
        path = track["path"]
        target = document["nodes"][node]
        if "matrix" in target:
            t,r,s = node_transform(target)
            del target["matrix"]
            target.update(translation=t,rotation=r,scale=s)
        times = [t/rate(track) for t in track["times"]]
        values = [list(row) for row in track["values"]]
        interpolation = track["interpolation"]
        if interpolation == "CUBICSPLINE":
            for i,row in enumerate(values):
                if i%3 != 1:
                    # Derivatives are in seconds, so they scale with playback rate.
                    values[i] = [v*rate(track) for v in row]
        if times[-1] < duration-1e-6:
            times.append(duration)
            if interpolation == "CUBICSPLINE":
                zero = [0]*COMPONENTS[path]
                end = values[-2]
                values[-1] = zero
                values.extend([zero,end,zero])
            else:
                values.append(values[-1])
        input_index = append_accessor([[t] for t in times],"SCALAR")
        output_index = append_accessor(values,"VEC4" if path == "rotation" else "VEC3")
        animation["channels"].append({"sampler":len(animation["samplers"]),"target":{"node":node,"path":path}})
        animation["samplers"].append({"input":input_index,"output":output_index,"interpolation":interpolation})
    if not animation["channels"]:
        raise ValueError("Додайте ключі перед експортом GLB.")
    document["animations"] = [animation]
    buffers[0]["byteLength"] = len(data)
    return pack_glb(document,data)

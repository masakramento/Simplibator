"""Versioned animation clips and shared 3D skeletons in the Studio project."""
from pathlib import Path, PurePosixPath
import json
import math
import re
import shutil
import tempfile

from animation_glb import (COMPONENTS, INTERPOLATIONS, MAX_SAMPLE_VALUES,
                           export_animation, parse_glb, rig_preview,
                           split_animation, unit_quaternion)
from animation_sources import normalize, safe_document
from store import Conflict, new_id, now


FORMAT = "studio-animation-v1"
SKEL = "skeleton3d"
CLIP = "animation"
FILE = re.compile(r"/media/([a-f0-9]{32})/([\w.-]+)")


def title(value, max_length=100, allow_empty=False):
    if not isinstance(value,str) or len(value)>max_length or (not value.strip() and not allow_empty):
        raise ValueError("Перевірте назву, категорію або колекцію.")
    return value.strip()


def number(v, lo, hi):
    if type(v) not in (int,float) or not lo <= v <= hi or not math.isfinite(v):
        raise ValueError("Параметр анімації виходить за допустимі межі.")
    return v


def vector(value, width, limit=1e8):
    if not isinstance(value,list) or len(value)!=width:
        raise ValueError("Некоректна кількість координат.")
    return [number(v,-limit,limit) for v in value]


def f_id(value):
    return isinstance(value,str) and re.fullmatch(r"0|[1-9]\d{0,3}",value) and int(value)<4096


def normalize_rig(data, name):
    if not isinstance(data,dict) or not isinstance(data.get("bones"),list) or not 1 <= len(data["bones"]) <= 4096:
        raise ValueError("Потрібен скелет з ієрархією кісток.")
    by_id, bones = {}, []
    for row in data["bones"]:
        index = row.get("id")
        if not f_id(index) or index in by_id:
            raise ValueError("Некоректний ID кістки.")
        parent = row.get("parent")
        if parent is not None and not f_id(parent):
            raise ValueError("Некоректна батьківська кістка.")
        bone = {"id":index,"parent":parent,"name":title(row["name"],160),
                "t":vector(row["t"],3),"r":unit_quaternion(vector(row["r"],4)),
                "s":vector(row["s"],3),"joint":row.get("joint") is True}
        by_id[index] = bone
        bones.append(bone)
    for bone in bones:
        visited = {bone["id"]}
        p = bone["parent"]
        while p is not None:
            if p not in by_id or p in visited:
                raise ValueError("В ієрархії є цикл або відсутня кістка.")
            visited.add(p)
            p = by_id[p]["parent"]
    return {"name":title(name), "bones":bones,"mesh":data.get("mesh") is True,"skin":data.get("skin") is True,
            "coordinateSystem":"glTF: Y вгору, метри",
            "rootCount":sum(b["parent"] is None for b in bones)}


def normalize_clip(data, rig, source=""):
    if not isinstance(data,dict) or not isinstance(data.get("tracks"),list):
        raise ValueError("Анімація має містити список доріжок.")
    duration = number(data.get("duration"),.001,1200)
    rig_bones = {b["id"] for b in rig["bones"]}
    tracks, used, count = [], set(), 0
    for track in data["tracks"]:
        bone, path, times, values = (track.get(k) for k in ("bone","path","times","values"))
        interpolation = track.get("interpolation","LINEAR")
        if (not f_id(bone) or bone not in rig_bones or not isinstance(path,str) or path not in COMPONENTS or
                not isinstance(interpolation,str) or interpolation not in INTERPOLATIONS or
                not isinstance(times,list) or not isinstance(values,list) or not times or
                (bone,path) in used):
            raise ValueError("Некоректна доріжка або кістка анімації.")
        multiplier = 3 if interpolation == "CUBICSPLINE" else 1
        count += len(values) * COMPONENTS[path]
        if count > MAX_SAMPLE_VALUES or len(values) != len(times)*multiplier:
            raise ValueError("Формат або розмір ключів не підтримується.")
        previous = -1
        for t in times:
            number(t,0,duration+1e-7)
            if t <= previous:
                raise ValueError("Час ключових кадрів має зростати.")
            previous = t
        rows = [vector(v,COMPONENTS[path]) for v in values]
        if path == "rotation":
            for i in range(1 if multiplier==3 else 0,len(rows),multiplier):
                rows[i] = unit_quaternion(rows[i])
        tracks.append({"bone":bone,"path":path,"times":times,"values":rows,"interpolation":interpolation})
        used.add((bone,path))
    allowed = {bone+":"+path for bone,path in used}
    rates = data.get("channelSpeeds",{})
    if not isinstance(rates,dict) or not set(rates) <= allowed:
        raise ValueError("Налаштування швидкості посилаються на відсутню доріжку.")
    rates = {k:number(v,.05,20) for k,v in rates.items()}
    fps = data.get("fps")
    if fps is not None:
        number(fps,.01,1000)
    tags = data.get("tags",[])
    if not isinstance(tags,list) or len(tags)>24:
        raise ValueError("Можна додати до 24 тегів.")
    tags = list(dict.fromkeys(title(t,40) for t in tags))
    clip = {"name":title(data.get("name")), "rigId":rig["id"], "duration":duration,"fps":fps,
            "loop":data.get("loop",True) is True, "speed":number(data.get("speed",1),.05,20),
            "channelSpeeds":rates,"tracks":tracks,"source":source,
            "category":title(data.get("category",""),allow_empty=True),"tags":tags,
            "collection":title(data.get("collection",""),allow_empty=True)}
    provenance = data.get("retarget")
    if provenance is not None:
        if not isinstance(provenance,dict):
            raise ValueError("Некоректні метадані перенесення.")
        mapping = provenance.get("mapping",{})
        mode = provenance.get("rootMotion")
        if (not isinstance(mapping,dict) or len(mapping)>len(rig_bones) or
                any(not f_id(k) or not f_id(v) or v not in rig_bones for k,v in mapping.items()) or
                len(set(mapping.values())) != len(mapping) or mode not in ("scaled","copy","inPlace")):
            raise ValueError("Некоректне зіставлення кісток.")
        refs = {k:title(provenance[k],100) for k in ("sourceRig","sourceRigId","sourceAsset","sourceVersion")
                if provenance.get(k)}
        clip["retarget"] = refs | {"rootMotion":mode,"mapping":mapping,
                                  "scale":number(provenance.get("scale",1),.00001,100000)}
    return clip


def bone_key(name):
    return re.sub(r"[^a-z0-9\u0400-\u052f]", "",re.sub(r"^mixamorig\d*[:_\s]*","",name.lower()))


def close_rest(a,b):
    def near(x,y):
        return all(math.isclose(v,w,abs_tol=.0003,rel_tol=.003) for v,w in zip(x,y))
    return near(a["t"],b["t"]) and near(a["s"],b["s"]) and abs(sum(x*y for x,y in zip(a["r"],b["r"])))>=.99999


def equivalent(source,target,channels):
    src = {b["id"]:b for b in source["bones"]}
    dst = {b["id"]:b for b in target["bones"]}
    sj = [b for b in src.values() if b["joint"]]
    dj = [b for b in dst.values() if b["joint"]]
    if not sj or len(sj)!=len(dj):
        return None
    labels = {bone_key(b["name"]):b["id"] for b in dj}
    if len(labels)!=len(dj) or not all(bone_key(b["name"]) in labels for b in sj):
        return None
    mapping, used = {}, set()
    for joint in sj:
        a, b = joint["id"], labels[bone_key(joint["name"])]
        while a is not None or b is not None:
            if a is None or b is None:
                return None
            if a in mapping:
                if mapping[a] != b:
                    return None
                break
            if b in used or src[a]["joint"]!=dst[b]["joint"] or not close_rest(src[a],dst[b]):
                return None
            if src[a]["joint"] and bone_key(src[a]["name"])!=bone_key(dst[b]["name"]):
                return None
            mapping[a] = b
            used.add(b)
            a, b = src[a]["parent"],dst[b]["parent"]
    # For other animated transforms (including a null root), require an unambiguous match.
    for a in channels-mapping.keys():
        parent = src[a]["parent"]
        if parent is not None and parent not in mapping:
            return None
        possible = [b["id"] for b in dst.values()
                    if b["id"] not in used and b["parent"]==mapping.get(parent)
                    and bone_key(b["name"])==bone_key(src[a]["name"]) and close_rest(src[a],b)]
        if len(possible)!=1:
            return None
        mapping[a] = possible[0]
        used.add(possible[0])
    return mapping


def remap_clip(clip,mapping):
    tracks = [track|{"bone":mapping[track["bone"]]} for track in clip["tracks"]]
    rates = {}
    for key,value in clip.get("channelSpeeds",{}).items():
        bone,path = key.split(":",1)
        if bone in mapping:
            rates[mapping[bone]+":"+path] = value
    result = clip|{"tracks":tracks,"channelSpeeds":rates}
    if "retarget" in result:
        info = result["retarget"]
        result["retarget"] = info|{"mapping":{source:mapping[dest]
                                             for source,dest in info["mapping"].items() if dest in mapping}}
    return result


class AnimationLibrary:
    def __init__(self,store):
        self.store = store

    @staticmethod
    def rigs(con):
        rows = con.execute("""SELECT assets.id, versions.data FROM assets JOIN versions
                           ON assets.current=versions.id WHERE category=? ORDER BY assets.rowid""",(SKEL,))
        return [json.loads(row["data"])[SKEL]|{"id":row["id"]} for row in rows]

    def rig(self, aid):
        version = self.store.read_version(aid)
        if version["kind"] != SKEL:
            raise ValueError("Виберіть скелет бібліотеки.")
        return version[SKEL]|{"id":aid}

    def list(self):
        with self.store.connection() as con:
            rigs = self.rigs(con)
            assets = {}
            rows = con.execute("""SELECT assets.id, assets.current, versions.data FROM assets JOIN versions
                               ON assets.current=versions.id WHERE category=? ORDER BY assets.rowid DESC""",(CLIP,))
            for row in rows:
                data = json.loads(row["data"])[CLIP]
                assets[row["id"]] = {k:v for k,v in data.items() if k not in ("tracks","channelSpeeds")} | {
                    "id":row["id"],"version":row["current"],"versions":[]}
            for row in con.execute("""SELECT versions.id,versions.asset,versions.created,versions.parent
                                     FROM versions JOIN assets ON versions.asset=assets.id
                                     WHERE category=? ORDER BY versions.rowid DESC""",(CLIP,)):
                assets[row["asset"]]["versions"].append(dict(row))
            return {"rigs":rigs,"clips":list(assets.values())}

    def read(self, aid, version=None):
        current = self.store.read_version(aid,version)
        if current["kind"] != CLIP:
            raise ValueError("Версія не є анімацією.")
        clip = current[CLIP]|{"id":aid}
        with self.store.connection() as con:
            first = con.execute("SELECT data FROM versions WHERE asset=? ORDER BY rowid LIMIT 1",(aid,)).fetchone()
        original = json.loads(first["data"])[CLIP]|{"id":aid}
        return {"clip":clip,"original":original,"version":current["id"],"rig":self.rig(clip["rigId"])}

    def save(self, payload, asset=None, expected=None):
        if not isinstance(payload,dict) or not isinstance(payload.get("rigId"),str):
            raise ValueError("Виберіть скелет для кліпу.")
        rig = self.rig(payload["rigId"])
        source = "Студія"
        if asset:
            previous = self.read(asset)
            if previous["version"] != expected:
                raise Conflict("Кліп уже має новішу версію.")
            if previous["clip"]["rigId"] != rig["id"]:
                raise ValueError("Перенесення на інший скелет створює новий кліп.")
            source = previous["clip"]["source"]
        else:
            source = title(payload.get("source","Студія"),200,allow_empty=True) or "Студія"
        clip = normalize_clip(payload,rig,source)
        if asset:
            version = self.store.save_resource(CLIP,asset,expected,clip)
        else:
            asset,version = self.store.create_resource(CLIP,5,clip["name"],clip)
        return {"ok":True,"asset":asset,"version":version}

    def import_files(self, primary, files, options):
        folder = self.store.root / "animation-staging"
        folder.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder) as scratch:
            path,fps,warnings = normalize(primary,files,options,Path(scratch))
            preferred = options.get("rig") or None
            name = title(options.get("name") or PurePosixPath(primary).stem[:100])
            try:
                if path.suffix.lower() == ".json":
                    info = json.loads(path.read_bytes())
                    if info.get("format") != FORMAT:
                        raise ValueError("Виберіть експорт JSON із бібліотеки анімацій.")
                    rig = normalize_rig(info["rig"],name)
                    rig.update(mesh=False,skin=False)
                    clips, rest = [info["clip"]],rig_preview(rig)
                else:
                    document,binary = parse_glb(path.read_bytes())
                    safe_document(document)
                    rig,clips,rest,notes = split_animation(document,binary,name,fps)
                    rig = normalize_rig(rig,name)
                    warnings += notes
            except (KeyError, IndexError, TypeError, AttributeError, OverflowError, RecursionError) as exc:
                raise ValueError("Не вдалося прочитати ієрархію або ключові кадри файла.") from exc
            return self.register(rig,clips,rest,primary,files,preferred,warnings)

    def register(self, incoming, clips, rest, source, files=None, preferred=None, warnings=()):
        if len(clips)>500:
            raise ValueError("Імпортуйте до 500 кліпів за один раз.")
        verified = [normalize_clip(c,incoming|{"id":"pending"},source) for c in clips]
        channels = {track["bone"] for c in verified for track in c["tracks"]}
        made_folders = []

        def directory(vid):
            path = self.store.media / vid
            path.mkdir()
            made_folders.append(path)
            return path

        try:
            with self.store.connection() as con:
                con.execute("BEGIN IMMEDIATE")
                rig = mapping = None
                for candidate in self.rigs(con):
                    if preferred and candidate["id"]!=preferred:
                        continue
                    mapping = equivalent(incoming,candidate,channels)
                    if mapping is not None:
                        rig = candidate
                        break
                reused = rig is not None
                if preferred and not reused:
                    raise ValueError("Початкові пози скелетів різняться. Імпортуйте джерело й оберіть перенесення руху.")

                if files:
                    import_id = new_id()
                    origin = directory(import_id)
                    # Preserve the original byte streams and their original names without using those names as paths.
                    listing = {}
                    for i,(leaf,data) in enumerate(files.items()):
                        # The filename in the upload is metadata, including on Windows.
                        saved = f"source-{i:02d}.bin"
                        (origin/saved).write_bytes(data)
                        listing[leaf] = saved
                    (origin/"sources.json").write_text(json.dumps(listing,ensure_ascii=False),encoding="utf8")
                else:
                    import_id = None

                upgrade = reused and incoming["skin"] and not rig["skin"] and all(
                    b["id"] in mapping.values() for b in rig["bones"])
                if reused and incoming["skin"] and not rig["skin"] and not upgrade:
                    warnings = [*warnings,"Кліп додано, але сітка містить інший набір допоміжних вузлів."]
                if not reused or upgrade:
                    version = new_id()
                    (directory(version)/"rest.glb").write_bytes(rest)
                    if reused:
                        rig = rig | {"skin":True,"mesh":True,
                                     "modelNodes":{target:incoming_id for incoming_id,target in mapping.items()}}
                        aid = rig["id"]
                        parent = con.execute("SELECT current FROM assets WHERE id=?",(aid,)).fetchone()["current"]
                    else:
                        aid = new_id()
                        parent = None
                        rig = incoming|{"id":aid}
                        con.execute("INSERT INTO assets VALUES (?,?,?,NULL,?,?)",(aid,5,rig["name"],now(),SKEL))
                    rig["model"] = f"/media/{version}/rest.glb"
                    self.store.insert(con,version,aid,parent,rig["name"],{"kind":SKEL,SKEL:rig,"import":import_id})
                    con.execute("UPDATE assets SET current=? WHERE id=?",(version,aid))
                ids = []
                for clip in verified:
                    if reused:
                        clip = remap_clip(clip,mapping)
                    clip["rigId"] = rig["id"]
                    aid,version = new_id(),new_id()
                    con.execute("INSERT INTO assets VALUES (?,?,?,?,?,?)",(aid,5,clip["name"],version,now(),CLIP))
                    self.store.insert(con,version,aid,None,clip["name"],{"kind":CLIP,CLIP:clip,"import":import_id})
                    ids.append(aid)
            return {"ok":True,"rigId":rig["id"],"clips":ids,"reused":reused,"warnings":list(warnings)}
        except BaseException:
            for path in made_folders:
                shutil.rmtree(path,ignore_errors=True)
            raise

    def export(self, aid, version, format):
        entry = self.read(aid,version)
        rig,clip = entry["rig"],entry["clip"]
        folder = self.store.media / entry["version"]
        folder.mkdir(exist_ok=True)
        path = folder / f"animation.{format}"
        if format == "json":
            portable = {k:v for k,v in rig.items() if k not in ("model","modelNodes","id")}
            content = json.dumps({"format":FORMAT,"rig":portable,"clip":clip},
                                 ensure_ascii=False,allow_nan=False,separators=(",",":")).encode("utf8")
        elif format == "glb":
            ref = FILE.fullmatch(rig["model"])
            rest = self.store.media.joinpath(*ref.groups()).read_bytes()
            if rig.get("modelNodes"):
                clip = remap_clip(clip,rig["modelNodes"])
            content = export_animation(rest,clip)
        else:
            raise ValueError("Виберіть GLB або JSON.")
        stage = folder / f"{new_id()}.part"
        try:
            stage.write_bytes(content)
            stage.replace(path)
        finally:
            stage.unlink(missing_ok=True)
        return {"ok":True,"url":f"/media/{entry['version']}/{path.name}"}

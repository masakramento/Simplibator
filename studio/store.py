"""Local project files and immutable version history."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import json
import shutil
import sqlite3
import uuid


STAGES = ("Світ і стиль", "Персонажі", "Об’єкти та текстури", "Ефекти",
          "Дії й анімації", "Збирання світу", "Правила й сюжет",
          "Створення гри", "Катсцени")


class Conflict(ValueError):
    pass


def new_id():
    return uuid.uuid4().hex


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, folder, examples, *, seed_examples=True):
        self.root = Path(folder)
        self.media = self.root / "media"
        self.media.mkdir(parents=True, exist_ok=True)
        self.db = self.root / "project.sqlite3"
        with self.connection() as con:
            con.executescript("""
                CREATE TABLE IF NOT EXISTS assets(
                    id TEXT PRIMARY KEY, stage INTEGER NOT NULL, name TEXT NOT NULL,
                    current TEXT, created TEXT NOT NULL, category TEXT NOT NULL DEFAULT 'asset');
                CREATE TABLE IF NOT EXISTS versions(
                    id TEXT PRIMARY KEY, asset TEXT NOT NULL REFERENCES assets(id),
                    parent TEXT, prompt TEXT NOT NULL, data TEXT NOT NULL,
                    approved INTEGER DEFAULT 0, created TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
            """)
        if seed_examples:
            self.seed(Path(examples))

    @contextmanager
    def connection(self):
        con = sqlite3.connect(self.db, timeout=10)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        try:
            with con:
                yield con
        finally:
            con.close()

    def seed(self, examples):
        refs = list((examples / "Studio" / "04_Референси").glob("*.png"))
        items = [(1, "Четвірка друзів будує місток", "Затверджений референс зі стилем світу та чотирма друзями.", "image",
                  {"preview": refs[0] if refs else examples / "Reference.png"}, True),
                 (1, "Лісовий струмок", "Дерев’яний місток над лісовим струмком у ранковому світлі.", "image",
                  {"preview": examples / "ComfyUI-Stream.png"}, False),
                 (6, "Місток через струмок", "Редагована сцена містка з двома берегами та деревами.", "scene",
                  {"preview": examples / "Bridge.png", "url": examples / "Bridge.blend", "modelUrl": examples / "Bridge.glb"}, False)]
        with self.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            if con.execute("SELECT 1 FROM settings WHERE key='initialized'").fetchone():
                return
            for stage, name, prompt, kind, files, approved in items:
                if not all(path.is_file() for path in files.values()):
                    continue
                aid, vid = new_id(), new_id()
                directory = self.media / vid
                directory.mkdir()
                data = {"kind":kind, "source":"Референс проєкту" if approved else ("Blender" if kind=="scene" else "ComfyUI")}
                for key, path in files.items():
                    filename = key + path.suffix
                    shutil.copyfile(path, directory / filename)
                    data[key] = f"/media/{vid}/{filename}"
                data.setdefault("url", data["preview"])
                con.execute("INSERT INTO assets(id,stage,name,current,created) VALUES (?,?,?,?,?)", (aid, stage, name, vid, now()))
                self.insert(con, vid, aid, None, prompt, data, approved)
            con.execute("INSERT INTO settings VALUES ('initialized','1')")

    def state(self):
        stages = [{"id":i, "title":name, "assets":[]} for i,name in enumerate(STAGES, 1)]
        with self.connection() as con:
            con.execute("BEGIN")
            assets = {}
            for row in con.execute("SELECT * FROM assets WHERE category='asset' ORDER BY rowid"):
                asset = dict(row) | {"versions":[]}
                assets[row["id"]] = asset
                stages[row["stage"]-1]["assets"].append(asset)
            for row in con.execute("SELECT versions.* FROM versions JOIN assets ON assets.id=versions.asset WHERE category='asset' ORDER BY versions.rowid DESC"):
                item = self.version(row)
                assets[row["asset"]]["versions"].append(item)
        return stages

    @staticmethod
    def version(row):
        return {"preview":None, "url":None} | json.loads(row["data"]) | {
            "id":row["id"], "parent":row["parent"], "prompt":row["prompt"],
            "approved":bool(row["approved"]), "created":row["created"]}

    def create(self, stage, name):
        if type(stage) != int or not 1 <= stage <= len(STAGES):
            raise ValueError("Невідомий етап.")
        aid = new_id()
        with self.connection() as con:
            con.execute("INSERT INTO assets(id,stage,name,current,created) VALUES (?,?,?,NULL,?)", (aid, stage, name, now()))
        return aid

    @staticmethod
    def checked(con, aid, expected):
        asset = con.execute("SELECT * FROM assets WHERE id=?", (aid,)).fetchone()
        if not asset:
            raise ValueError("Об’єкт не знайдено.")
        if asset["current"] != expected:
            raise Conflict("Об’єкт уже змінився. Оновіть історію та повторіть дію.")
        return asset

    @staticmethod
    def insert(con, vid, aid, parent, prompt, data, approved=False):
        con.execute("INSERT INTO versions VALUES (?,?,?,?,?,?,?)",
                    (vid, aid, parent, prompt, json.dumps(data, ensure_ascii=False), int(approved), now()))

    def save(self, aid, expected, vid, prompt, data):
        with self.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            self.checked(con, aid, expected)
            self.insert(con, vid, aid, expected, prompt, data)
            con.execute("UPDATE assets SET current=? WHERE id=?", (vid, aid))

    def history_action(self, action, aid, expected, target):
        with self.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            self.checked(con, aid, expected)
            row = con.execute("SELECT * FROM versions WHERE asset=? AND id=?", (aid, target)).fetchone()
            if not row:
                raise ValueError("Ця версія не належить об’єкту.")
            if action == "approve":
                con.execute("UPDATE versions SET approved=1 WHERE id=?", (target,))
                return target
            vid = new_id()
            data = json.loads(row["data"]) | {"restoredFrom":target}
            self.insert(con, vid, aid, expected, row["prompt"], data)
            if data["kind"] in {"rig","effect","animation","skeleton3d","projectMedia"}:
                con.execute("UPDATE assets SET current=?,name=? WHERE id=?", (vid,data[data["kind"]]["name"],aid))
            else:
                con.execute("UPDATE assets SET current=? WHERE id=?", (vid, aid))
            return vid

    def read_version(self, aid, version=None):
        with self.connection() as con:
            row = con.execute("""SELECT versions.* FROM versions JOIN assets ON assets.id=versions.asset
                WHERE assets.id=? AND versions.id=COALESCE(?,assets.current)""", (aid,version)).fetchone()
        if not row:
            raise ValueError("Версію не знайдено.")
        return self.version(row)

    def list_resources(self, category):
        with self.connection() as con:
            con.execute("BEGIN")
            resources = {row["id"]:dict(row)|{"versions":[]} for row in
                         con.execute("SELECT id,name,current FROM assets WHERE category=? ORDER BY rowid", (category,))}
            for row in con.execute("""SELECT versions.id, versions.asset, versions.created, versions.approved, versions.parent
                FROM versions JOIN assets ON assets.id=versions.asset
                WHERE category=? ORDER BY versions.rowid DESC""", (category,)):
                resources[row["asset"]]["versions"].append(dict(row))
        return list(resources.values())

    def current_effects(self):
        with self.connection() as con:
            effects = (json.loads(row["data"])["effect"] for row in con.execute(
                """SELECT versions.data FROM assets JOIN versions ON assets.current=versions.id
                   WHERE assets.category='effect' ORDER BY assets.rowid"""))
            return [effect for effect in effects if effect.get("enabled",True)]

    def create_resource(self, category, stage, name, value, *, created=None):
        aid, vid = new_id(), new_id()
        with self.connection() as con:
            con.execute("INSERT INTO assets VALUES (?,?,?,NULL,?,?)", (aid,stage,name,created or now(),category))
            self.insert(con,vid,aid,None,name,{"kind":category,category:value|{"name":name}})
            con.execute("UPDATE assets SET current=? WHERE id=?", (vid,aid))
        return aid,vid

    def save_resource(self, category, aid, expected, value, vid=None, artifact=None):
        vid = vid or new_id()
        with self.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            asset = self.checked(con, aid, expected)
            if asset["category"] != category:
                raise ValueError("Вибраний ресурс має інший тип.")
            data = {"kind":category,category:value} | (artifact or {})
            self.insert(con,vid,aid,expected,value["name"],data)
            con.execute("UPDATE assets SET current=?,name=? WHERE id=?", (vid,value["name"],aid))
        return vid

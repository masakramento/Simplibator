"""Immutable character and training-set revisions scoped to one Film repository."""
import json
import re
from uuid import uuid4

from director_core import MediaRef
from film_character_plan import ANGLE_MAP, group_values
from film_core import film_error, identifier
from project_core import text
from store import Conflict, now

MIMES = ("image/png","image/jpeg","image/webp","video/mp4","video/webm")
MAX_BYTES = 128 * 1024 * 1024
STATES = ("pending","accepted","validation","rejected")

def valid_trigger(value):
    if not isinstance(value,str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{2,39}",value):
        raise film_error("Use a unique trigger of 3–40 Latin letters, numbers or underscores.","character_trigger")
    return value

class CharacterLibrary:
    def __init__(self, repo):
        self.repo = repo
        with repo.store.connection() as con:
            con.executescript("""
                CREATE TABLE IF NOT EXISTS film_characters (
                    id TEXT PRIMARY KEY, current TEXT NOT NULL, trigger TEXT NOT NULL UNIQUE COLLATE NOCASE);
                CREATE TABLE IF NOT EXISTS film_character_versions (
                    id TEXT PRIMARY KEY, character TEXT NOT NULL, created TEXT NOT NULL, body TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS film_character_history ON film_character_versions(character);
            """)

    @staticmethod
    def decode(row):
        return dict(json.loads(row["body"]), id=row["character"], revision=row["id"], created=row["created"])

    def list(self):
        with self.repo.store.connection() as con:
            rows=con.execute("""SELECT v.* FROM film_characters c
                JOIN film_character_versions v ON v.id=c.current ORDER BY c.rowid""")
            summaries=[]
            for row in rows:
                value=self.decode(row)
                items=value.pop("items")
                summaries.append({**value,"samples":len(items),"accepted":sum(i["state"]=="accepted" for i in items)})
            return summaries

    def get(self, character, revision=None):
        identifier(character,"Choose a character in this Film.")
        with self.repo.store.connection() as con:
            if revision is None:
                row=con.execute("""SELECT v.* FROM film_characters c JOIN film_character_versions v
                                   ON c.current=v.id WHERE c.id=?""",(character,)).fetchone()
            else:
                identifier(revision,"Choose a character sheet revision.")
                row=con.execute("SELECT * FROM film_character_versions WHERE character=? AND id=?",
                                (character,revision)).fetchone()
            if not row:
                raise film_error("Character or sheet revision unavailable in this Film.","character_missing",404)
            return self.decode(row)

    def history(self, character):
        self.get(character)
        with self.repo.store.connection() as con:
            return [dict(row) for row in con.execute(
                "SELECT id,created FROM film_character_versions WHERE character=? ORDER BY rowid DESC",(character,))]

    def mentioned(self, story):
        """Descriptions for named characters in this Film, supplied only to local screenplay planning."""
        found=[]
        with self.repo.store.connection() as con:
            rows=con.execute("""SELECT c.trigger, json_extract(v.body,'$.name') AS name,
                json_extract(v.body,'$.description') AS description FROM film_characters c
                JOIN film_character_versions v ON v.id=c.current ORDER BY c.rowid""")
            for row in rows:
                if not row["description"]:
                    continue
                if any(re.search(r"(?<!\w)"+re.escape(word)+r"(?!\w)",story,re.IGNORECASE) for word in (row["name"],row["trigger"])):
                    found.append({"name":row["name"],"appearance":row["description"]})
                if len(found)==8:
                    break
        return found

    @staticmethod
    def write(con, character, body):
        revision=uuid4().hex
        con.execute("INSERT INTO film_character_versions VALUES (?,?,?,?)",
                    (revision,character,now(),json.dumps(body,ensure_ascii=False)))
        con.execute("UPDATE film_characters SET current=? WHERE id=?",(revision,character))
        return revision

    def create(self, data):
        key=uuid4().hex
        name=text(data.get("name"),80)
        trigger=valid_trigger(data.get("trigger") or ("smp"+key[:10]))
        body={"name":name,"description":text(data.get("description",""),1000,multiline=True),"trigger":trigger,"items":[]}
        with self.repo.store.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            if con.execute("SELECT 1 FROM film_characters WHERE trigger=?",(trigger,)).fetchone():
                raise Conflict("A character in this Film already uses that trigger.")
            con.execute("INSERT INTO film_characters VALUES (?,?,?)",(key,"",trigger))
            revision=self.write(con,key,body)
        return self.get(key,revision)

    def mutate(self, key, expected, transform, *, append_generated=False):
        identifier(key,"Choose a character in this Film.")
        if not append_generated:
            identifier(expected,"Reload the character sheet before saving.")
        with self.repo.store.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            row=con.execute("""SELECT v.* FROM film_characters c JOIN film_character_versions v
                               ON c.current=v.id WHERE c.id=?""",(key,)).fetchone()
            if not row:
                raise film_error("This character is unavailable in this Film.","character_missing",404)
            if not append_generated and row["id"]!=expected:
                raise Conflict("The character sheet changed. Reload before saving.")
            body=json.loads(row["body"])
            transform(body)
            revision=self.write(con,key,body)
        return self.get(key,revision)

    def edit(self, data):
        def change(body):
            body.update(name=text(data.get("name"),80),description=text(data.get("description",""),1000,multiline=True))
        return self.mutate(data.get("characterId"),data.get("revision"),change)

    def attach(self, key, expected, ref, capture, *, origin=None):
        ref=MediaRef.parse(ref)
        if not ref:
            raise film_error("Choose project media for this sample.","character_media")
        pinned,url=self.repo.pin(ref,MIMES,MAX_BYTES,True)
        asset=self.repo.media.find(ref.asset,ref.revision)
        cat,detail=group_values(capture.get("category"),capture.get("detail"))
        angle=capture.get("angle","front")
        if not isinstance(angle,str) or angle not in ANGLE_MAP:
            raise film_error("Choose a supported capture angle.","character_angle")
        caption=text(capture.get("caption",""),500,multiline=True)
        sample={"id":uuid4().hex,"asset":ref.dto(),"url":url,"kind":asset["mediaType"],"name":asset["name"],
                "sha256":pinned.sha256,"category":cat,"detail":detail,"angle":angle,"caption":caption,
                "state":"pending","origin":origin or {"type":"project-media"}}
        if origin is None:
            sample["sourceNote"]=text(capture.get("sourceNote",""),260,multiline=True)
        def append(body):
            if len(body["items"])>=600:
                raise film_error("This sheet holds up to 600 samples.","character_limit")
            if any(row["sha256"]==sample["sha256"] for row in body["items"]):
                raise Conflict("This exact sample is already on the character sheet.")
            if not sample["caption"]:
                sample["caption"]=body["trigger"]+", "+body["name"]
            body["items"].append(sample)
        return self.mutate(key,expected,append,append_generated=bool(origin and origin.get("type")=="generation"))

    def review(self, data):
        sid=identifier(data.get("sample"),"Choose a character sample.")
        state=data.get("state")
        if state not in STATES:
            raise film_error("Choose a sample review state.","character_sample")
        caption=text(data.get("caption",""),500,multiline=True)
        if not caption and state in ("accepted","validation"):
            raise film_error("Caption this sample before adding it to a dataset.","character_caption")
        def change(body):
            row=next((r for r in body["items"] if r["id"]==sid),None)
            if row is None:
                raise film_error("This sample is unavailable on the character sheet.","character_sample",404)
            if "category" in data:
                row["category"],row["detail"]=group_values(data["category"],data.get("detail"))
            if "angle" in data:
                if not isinstance(data["angle"],str) or data["angle"] not in ANGLE_MAP:
                    raise film_error("Choose a supported capture angle.","character_angle")
                row["angle"]=data["angle"]
            row.update(state=state,caption=caption)
        return self.mutate(data.get("characterId"),data.get("revision"),change)

    def dataset(self, character, revision):
        identifier(revision,"Select a fixed dataset revision.")
        current=self.get(character,revision)
        train,validation=[],[]
        for item in current["items"]:
            if item["state"] not in ("accepted","validation"):
                continue
            source,_=self.repo.pin(MediaRef.parse(item["asset"]),MIMES,MAX_BYTES,True)
            if source.sha256!=item["sha256"]:
                raise film_error("A dataset sample has changed since review.","character_sample",422)
            caption=item["caption"]
            if not re.search(r"(?<!\w)"+re.escape(current["trigger"])+r"(?!\w)",caption):
                caption=current["trigger"]+", "+caption
            target=train if item["state"]=="accepted" else validation
            target.append({**item,"caption":caption,"path":source.path})
        return {**current,"items":train,"validationItems":validation}

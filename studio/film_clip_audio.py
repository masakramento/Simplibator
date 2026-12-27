"""Immutable Music Video soundtrack selections, transcripts and project-local materialized masters."""
import json
from uuid import uuid4

from director_core import MediaRef, stable_hash
from director_storage import DirectorFiles
from film_core import film_error, identifier, integer
from film_clip_audio_media import export_pcm, inspect, interval, MAX_CLIP_MS, pinned
from film_languages import LANGUAGES
from project_core import text
from store import Conflict, now


def language_code(value, allow_auto=False):
    if isinstance(value,str) and (value in LANGUAGES or (allow_auto and value=="auto")):
        return value
    raise film_error("Choose a supported Film language.","clip_audio_language",422)


def segments(values,duration_ms):
    if not isinstance(values,list) or len(values)>2000:
        raise film_error("Use up to 2,000 timed lyric or speech lines.","clip_audio_lyrics",422)
    result=[]
    previous=0
    for row in values:
        if not isinstance(row,dict) or set(row)!={"startMs","endMs","text"}:
            raise film_error("Each line needs its text, start and end in milliseconds.","clip_audio_lyrics",422)
        start=integer(row["startMs"],previous,duration_ms-1,"Keep lines in chronological order without overlaps.")
        end=integer(row["endMs"],start+1,duration_ms,"A lyric line must end within the source.")
        result.append({"startMs":start,"endMs":end,"text":text(row["text"],800,multiline=False)})
        previous=end
    return result


class ClipAudio:
    def __init__(self,repo):
        self.repo=repo
        with repo.store.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS film_clip_editions(id TEXT PRIMARY KEY,body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS film_clip_transcriptions(id TEXT PRIMARY KEY,cache_key TEXT UNIQUE,body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS film_clip_masters(cache_key TEXT PRIMARY KEY,asset TEXT NOT NULL,revision TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS film_clip_asr_jobs(id TEXT PRIMARY KEY,body TEXT NOT NULL);
            """)

    @staticmethod
    def latest(db):
        row=db.execute("SELECT body FROM film_clip_editions ORDER BY rowid DESC LIMIT 1").fetchone()
        return json.loads(row[0]) if row else {"revision":None,"parent":None,"selected":None,"transcriptRevision":None}

    def read(self,revision=None):
        with self.repo.store.connection() as db:
            if revision is None:
                return self.latest(db)
            revision=identifier(revision,"Select a saved soundtrack edition.")
            row=db.execute("SELECT body FROM film_clip_editions WHERE id=?",(revision,)).fetchone()
            if not row:
                raise film_error("The soundtrack edition is outside this Film.","clip_audio_revision",404)
            return json.loads(row[0])

    @staticmethod
    def transcript(db,revision):
        if revision is None:
            return None
        row=db.execute("SELECT body FROM film_clip_transcriptions WHERE id=?",(revision,)).fetchone()
        if not row:
            raise film_error("That transcript is outside this Film.","clip_audio_transcript",404)
        return json.loads(row[0])

    def transcript_at(self,revision):
        revision=identifier(revision,"Choose an original transcript revision.")
        with self.repo.store.connection() as db:
            return self.transcript(db,revision)

    @staticmethod
    def save(db,edition,selection,transcript_revision):
        if edition["selected"]==selection and edition["transcriptRevision"]==transcript_revision:
            return edition
        updated={"revision":uuid4().hex,"parent":edition["revision"],"created":now(),
                 "selected":selection,"transcriptRevision":transcript_revision}
        db.execute("INSERT INTO film_clip_editions VALUES(?,?)",(updated["revision"],json.dumps(updated,ensure_ascii=False)))
        return updated

    def locked(self,db,expected):
        db.execute("BEGIN IMMEDIATE")
        DirectorFiles.check_idle(db)
        edition=self.latest(db)
        if expected!=edition["revision"]:
            raise Conflict("The soundtrack edition changed. Reload it before saving.")
        return edition

    @staticmethod
    def selected(edition):
        if edition["selected"] is None:
            raise film_error("Select a soundtrack in this Film first.","clip_audio_source",409)
        return edition["selected"]

    def select(self,film,raw,expected):
        source=inspect(self.repo,film,raw.get("asset"))
        with self.repo.store.connection() as db:
            current=self.locked(db,expected)
            prior=db.execute("""SELECT body FROM film_clip_editions
                         WHERE json_extract(body,'$.selected.asset.asset')=?
                           AND json_extract(body,'$.selected.asset.revision')=? ORDER BY rowid DESC LIMIT 1""",
                         (source["asset"]["asset"],source["asset"]["revision"])).fetchone()
            saved=json.loads(prior[0]) if prior else {}
            last=saved.get("selected") or {}
            start,end=interval(raw.get("startMs",last.get("startMs",0)),
                               raw.get("endMs",last.get("endMs",min(source["durationMs"],MAX_CLIP_MS))),
                               source["durationMs"])
            source.update(startMs=start,endMs=end)
            return self.save(db,current,source,saved.get("transcriptRevision"))

    def change_range(self,raw,expected):
        with self.repo.store.connection() as db:
            current=self.locked(db,expected)
            selected=self.selected(current)
            start,end=interval(raw.get("startMs"),raw.get("endMs"),selected["durationMs"])
            return self.save(db,current,{**selected,"startMs":start,"endMs":end},current["transcriptRevision"])

    def detach(self,expected):
        with self.repo.store.connection() as db:
            return self.save(db,self.locked(db,expected),None,None)

    def save_transcript(self,expected,raw,*,machine=None,cache_key=None):
        with self.repo.store.connection() as db:
            current=self.locked(db,expected)
            selected=self.selected(current)
            old=self.transcript(db,current["transcriptRevision"])
            lang=raw.get("language")
            if lang is not None:
                lang=language_code(lang,allow_auto=True) if not machine else lang
            outcome=raw.get("outcome")
            if outcome not in ("speech","instrumental","no-speech") or (machine and outcome=="instrumental"):
                raise film_error("Choose speech, instrumental music or no detected speech.","clip_audio_lyrics",422)
            lines=segments(raw.get("segments"),selected["durationMs"])
            if (outcome=="speech")!=bool(lines):
                raise film_error("Timed text belongs to the speech or lyrics edition. Keep unvoiced editions empty.",
                                 "clip_audio_lyrics",422)
            if machine and cache_key:
                cached=db.execute("SELECT id FROM film_clip_transcriptions WHERE cache_key=?",(cache_key,)).fetchone()
                if cached:
                    return self.save(db,current,selected,cached[0])
            if old and not machine and all(old[k]==v for k,v in {"language":lang,"outcome":outcome,"segments":lines}.items()):
                return current
            rid=uuid4().hex
            row={"revision":rid,"parent":current["transcriptRevision"],"sourceRevision":rid if machine or not old else old["sourceRevision"],
                 "source":"local-asr" if machine else "manual","created":now(),"asset":selected["asset"],"sourceSha256":selected["sha256"],
                 "analyzedStartMs":selected["startMs"],"analyzedEndMs":selected["endMs"],"language":lang,"outcome":outcome,"segments":lines}
            if machine:
                row["engine"]=machine
                if raw.get("$sourceEvidence"):
                    row["sourceEvidence"]=raw["$sourceEvidence"]
            db.execute("INSERT INTO film_clip_transcriptions VALUES(?,?,?)",(rid,cache_key,json.dumps(row,ensure_ascii=False)))
            return self.save(db,current,selected,rid)

    def use_cached(self,expected,key):
        with self.repo.store.connection() as db:
            current=self.locked(db,expected)
            cached=db.execute("SELECT id FROM film_clip_transcriptions WHERE cache_key=?",(key,)).fetchone()
            return self.save(db,current,self.selected(current),cached[0]) if cached else None

    def info(self,revision=None):
        row=self.read(revision)
        with self.repo.store.connection() as db:
            transcript=self.transcript(db,row["transcriptRevision"])
        if transcript:
            # Exact original engine segments are available from /transcripts/{id}, outside frequent UI polling.
            transcript.pop("sourceEvidence",None)
        return {**row,"transcript":transcript}


def timeline(repo,expected_revision=None):
    """A supplied revision reads an immutable edition. Cue times are clipped relative to its selected span."""
    row=ClipAudio(repo).info(expected_revision)
    selected=row["selected"]
    if selected is None:
        return None
    left,right=selected["startMs"],selected["endMs"]
    transcription=row["transcript"] or {}
    cues=[{"startMs":max(left,c["startMs"])-left,"endMs":min(right,c["endMs"])-left,
           "sourceStartMs":c["startMs"],"sourceEndMs":c["endMs"],"text":c["text"]}
          for c in transcription.get("segments",[]) if c["endMs"]>left and c["startMs"]<right]
    return {"revision":row["revision"],"asset":selected["asset"],"sha256":selected["sha256"],"startMs":left,"endMs":right,
            "durationMs":right-left,"sourceDurationMs":selected["durationMs"],"segments":cues,
            "outcome":transcription.get("outcome"),"language":transcription.get("language"),"transcriptRevision":transcription.get("revision")}


def render_interval(repo,film,target,*,expected_revision,start_ms=0,end_ms=None):
    if not expected_revision:
        raise film_error("Select a saved soundtrack edition for this render.","clip_audio_revision",409)
    row=timeline(repo,expected_revision)
    if not row:
        raise film_error("The selected edition has no soundtrack.","clip_audio_source",409)
    length=row["durationMs"]
    start_ms=integer(start_ms,0,length-1,"The shot begins outside the selected audio.")
    end_ms=length if end_ms is None else integer(end_ms,start_ms+1,length+42,"The shot ends outside the selected audio.")
    actual_end=min(end_ms,length)
    absolute_start=row["startMs"]+start_ms
    absolute_end=row["startMs"]+actual_end
    # Never trim into the unselected following verse, even if the underlying source continues there.
    return export_pcm(repo,film,target,row["asset"],row["sha256"],absolute_start,absolute_end,
                      tail_ms=end_ms-actual_end)


def render_bound_interval(repo,film,target,binding):
    """Native A2V can reopen the original immutable MediaRef even after selecting a different track in the UI."""
    return export_pcm(repo,film,target,binding.asset,binding.sha256,binding.start_ms,binding.end_ms)


def interval_asset(director,expected_revision,expected_plan_seconds=None):
    """Materialize a sample-exact project master; parallel drafts and text-only changes reuse this media revision."""
    repo=director.repo
    expected_revision=identifier(expected_revision,"Select a saved soundtrack edition before attaching the master.")
    row=timeline(repo,expected_revision)
    if not row:
        raise film_error("Choose a soundtrack edition for this plan.","clip_audio_source",409)
    if expected_plan_seconds is not None and abs(row["durationMs"]-expected_plan_seconds*1000)>42:
        raise Conflict("The plan duration differs from the selected soundtrack.")
    key=stable_hash(["clip-master-wav-v1",row["asset"],row["sha256"],row["startMs"],row["endMs"]])
    def lookup(db):
        found=db.execute("SELECT asset,revision FROM film_clip_masters WHERE cache_key=?",(key,)).fetchone()
        return MediaRef(found[0],found[1]) if found else None
    with repo.store.connection() as db:
        found=lookup(db)
    if found:
        pinned(repo,found)
        return found
    with repo.staging() as work:
        result=render_interval(repo,director.media.film,work/"master.wav",expected_revision=expected_revision)
        out=result["path"]
        with out.open("rb") as src:
            blob=repo.media.put(src,out.stat().st_size,".wav")
    registered=False
    try:
        with repo.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            found=lookup(db)
            if not found:
                source=repo.media.category
                aid,vid=uuid4().hex,uuid4().hex
                label="Music video master "+str(row["startMs"])+"–"+str(row["endMs"])+" ms"
                value={"name":label,"sourceName":"clip-master.wav","mediaType":"audio","mime":"audio/wav","size":blob.size,
                       "sha256":blob.sha256,"url":blob.url,"notes":"Sample-accurate project soundtrack excerpt."}
                db.execute("INSERT INTO assets VALUES(?,?,?,NULL,?,?)",(aid,1,label,now(),source))
                repo.store.insert(db,vid,aid,None,label,{"kind":source,source:value})
                db.execute("UPDATE assets SET current=? WHERE id=?",(vid,aid))
                db.execute("INSERT INTO film_clip_masters VALUES(?,?,?)",(key,aid,vid))
                found=MediaRef(aid,vid)
                registered=True
        return found
    except Exception:
        registered=False
        raise
    finally:
        if not registered:
            repo.media.remove_unregistered(blob)


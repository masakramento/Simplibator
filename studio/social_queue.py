"""Durable publication approvals and export-event binding in one project database."""

import json
import time
from uuid import uuid4

from project_core import WorkspaceError
from store import Conflict, now


def packed(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def table(con, name):
    return bool(con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def export_source(kind, receipt, name):
    return {"key": kind + ":" + receipt["id"], "kind": kind, "name": name,
            "url": receipt["url"], "sha256": receipt["sha256"], "revision": receipt["revision"],
            "bytes": receipt.get("bytes"), "seconds": receipt.get("seconds"), "future": False}


def stage_binding(receipt, stage_revision=None):
    return (receipt.get("stageSignature") or "") + "/" + (stage_revision or "")


def capture_export(con, kind, receipt, name, stage_revision=None):
    """Called inside the same transaction that publishes the local file and its receipt."""
    if kind == "director":
        con.execute("""CREATE TABLE IF NOT EXISTS social_director_exports (
                    id TEXT PRIMARY KEY, source TEXT NOT NULL)""")
        src = export_source(kind, receipt, name) | {"signature": stage_binding(receipt, stage_revision)}
        con.execute("INSERT OR IGNORE INTO social_director_exports VALUES (?,?)", (receipt["id"], packed(src)))
    if table(con, "social_jobs"):
        bind_export(con, kind, receipt, name, stage_revision)


def bind_export(con, kind, receipt, name, stage_revision=None):
    source = export_source(kind, receipt, name)
    rows = con.execute("""SELECT id,provider,external FROM social_jobs WHERE status='armed'
                       AND origin=? AND revision=? AND signature=?""",
                       (kind, receipt["revision"], stage_binding(receipt, stage_revision) if kind=="director" else "")).fetchall()
    for row in rows:
        existing = con.execute("""SELECT 1 FROM social_jobs WHERE provider=? AND external=?
                               AND digest=? AND status<>'canceled'""",
                               (row["provider"], row["external"], source["sha256"])).fetchone()
        if existing:
            con.execute("UPDATE social_jobs SET status='duplicate',updated=? WHERE id=?", (now(), row["id"]))
        else:
            con.execute("""UPDATE social_jobs SET status='queued',source=?,digest=?,updated=? WHERE id=?""",
                        (packed(source), source["sha256"], now(), row["id"]))


def still_current(con, kind, revision, signature):
    if kind == "director":
        row = con.execute("SELECT json_extract(body,'$.revision') FROM director_state WHERE singleton=1").fetchone()
        current = con.execute("SELECT id FROM film_stage_revisions ORDER BY rowid DESC LIMIT 1").fetchone() if table(con, "film_stage_revisions") else None
        return bool(row and row[0] == revision and (current[0] if current else "") == signature.partition("/")[2])
    row = con.execute("SELECT current FROM assets WHERE category='filmCut' LIMIT 1").fetchone()
    return bool(row and row[0] == revision)


class PublicationQueue:
    def __init__(self, store):
        self.store = store
        with store.connection() as con:
            con.executescript("""
                CREATE TABLE IF NOT EXISTS social_jobs (
                    id TEXT PRIMARY KEY, account TEXT NOT NULL, provider TEXT NOT NULL,
                    external TEXT NOT NULL, label TEXT NOT NULL, origin TEXT NOT NULL,
                    revision TEXT NOT NULL, signature TEXT NOT NULL, source TEXT NOT NULL,
                    digest TEXT, settings TEXT NOT NULL, status TEXT NOT NULL, next_at REAL NOT NULL DEFAULT 0,
                    checkpoint BLOB, prepared TEXT, remote TEXT, receipt TEXT, actual_visibility TEXT,
                    issue TEXT, failures INTEGER NOT NULL DEFAULT 0,
                    created TEXT NOT NULL, updated TEXT NOT NULL);
                CREATE UNIQUE INDEX IF NOT EXISTS social_bytes_once ON social_jobs(provider,external,digest)
                    WHERE digest IS NOT NULL AND status<>'canceled';
                CREATE UNIQUE INDEX IF NOT EXISTS social_once_armed ON social_jobs(provider,external,origin,revision,signature)
                    WHERE status='armed';
                CREATE INDEX IF NOT EXISTS social_due ON social_jobs(status,next_at);
            """)

    def add(self, source, targets, written_again=None, *, review_id=None):
        rows = []
        with self.store.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            if review_id is not None:
                # The receipt and all targets commit together, including after a worker crash.
                con.execute("CREATE TABLE IF NOT EXISTS social_accepted_reviews(id TEXT PRIMARY KEY)")
                if not con.execute("INSERT OR IGNORE INTO social_accepted_reviews VALUES(?)", (review_id,)).rowcount:
                    return []
            if source["future"] and not still_current(con, source["kind"], source["revision"], source["signature"]):
                raise Conflict("This saved cut or its settings changed before publishing was armed.")
            for account, settings in targets:
                future = source["future"]
                parameters = (account["provider"], account["externalId"])
                if future:
                    found = con.execute("""SELECT id,settings FROM social_jobs WHERE provider=? AND external=?
                        AND origin=? AND revision=? AND signature=? AND status='armed'""",
                        (*parameters, source["kind"], source["revision"], source["signature"])).fetchone()
                else:
                    found = con.execute("""SELECT id,settings FROM social_jobs WHERE provider=? AND external=?
                        AND digest=? AND status<>'canceled'""", (*parameters, source["sha256"])).fetchone()
                if found:
                    if json.loads(found["settings"]) != settings:
                        raise Conflict("This account already has a publication for this video or export. Check its history.")
                    rows.append(found["id"])
                    continue
                uid, stamp = uuid4().hex, now()
                con.execute("""INSERT INTO social_jobs
                    (id,account,provider,external,label,origin,revision,signature,source,digest,settings,status,created,updated)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (uid, account["id"], *parameters, account["displayName"], source["kind"], source["revision"],
                     source.get("signature", ""), packed(source), source.get("sha256"), packed(settings),
                     "armed" if future else "queued", stamp, stamp))
                rows.append(uid)
            if source["future"] and written_again:
                latest = written_again(con)
                if latest and latest[0] and latest[0]["id"] != source.get("seenExport"):
                    bind_export(con, source["kind"], latest[0], source["name"], latest[1])
        return rows

    @staticmethod
    def public(row):
        source, settings = json.loads(row["source"]), json.loads(row["settings"])
        return {"id": row["id"], "account": row["label"], "accountId": row["account"], "provider": row["provider"],
                "source": source["name"], "title": settings["title"], "visibility": settings["visibility"],
                "status": row["status"], "issue": row["issue"], "remoteId": row["remote"],
                "receiptId": row["receipt"], "actualVisibility": row["actual_visibility"],
                "created": row["created"], "updated": row["updated"],
                "canCancel": row["status"] in ("armed", "queued", "blocked", "failed") and row["checkpoint"] is None,
                "canPause": row["status"] in ("processing","working"),
                "canRetry": row["status"] in ("blocked", "failed", "paused")}

    def history(self):
        with self.store.connection() as con:
            return [self.public(r) for r in con.execute("SELECT * FROM social_jobs ORDER BY rowid DESC LIMIT 150")]

    def change(self, uid, action):
        with self.store.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("SELECT * FROM social_jobs WHERE id=?", (uid,)).fetchone()
            if row is None:
                raise WorkspaceError("Publication not found in this project.", "social_missing", 404)
            current = self.public(row)
            if action in ("found", "absent") and row["status"] == "uncertain":
                status = "confirmed_by_user" if action == "found" else "cleared_by_user"
                con.execute("""UPDATE social_jobs SET status=?,digest=CASE WHEN ?='absent' THEN NULL ELSE digest END,
                            next_at=0,updated=? WHERE id=?""", (status,action,now(),uid))
                return
            if action == "cancel" and current["canCancel"]:
                status = "canceled"
            elif action == "pause" and current["canPause"]:
                status = "pausing" if row["status"] == "working" else "paused"
            elif action == "retry" and current["canRetry"]:
                status = "queued"
            else:
                raise Conflict("This publication is already in progress or has a final result.")
            con.execute("UPDATE social_jobs SET status=?,issue=NULL,failures=0,next_at=0,updated=? WHERE id=?",
                        (status, now(), uid))

    def due(self):
        with self.store.connection() as con:
            for row in con.execute("SELECT id,origin,revision,signature FROM social_jobs WHERE status='armed'").fetchall():
                if not still_current(con, row["origin"], row["revision"], row["signature"]):
                    con.execute("UPDATE social_jobs SET status='expired',updated=? WHERE id=? AND status='armed'", (now(), row["id"]))
            return [r[0] for r in con.execute("""SELECT id FROM social_jobs
                WHERE status IN ('queued','processing','working','pausing') AND next_at<=? ORDER BY next_at,rowid LIMIT 8""",
                (time.time(),))]

    def active(self):
        with self.store.connection() as con:
            return bool(con.execute("""SELECT 1 FROM social_jobs WHERE status IN
                ('armed','queued','processing','working','pausing') LIMIT 1""").fetchone())

    def claim(self, uid):
        # The caller holds a cross-process file lock until all checkpoints and the result are committed.
        with self.store.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("""SELECT * FROM social_jobs WHERE id=? AND status IN ('queued','processing','working','pausing')
                               AND next_at<=?""", (uid, time.time())).fetchone()
            if row:
                if row["status"] == "pausing":
                    con.execute("UPDATE social_jobs SET status='paused',updated=? WHERE id=?", (now(),uid))
                    return None
                con.execute("UPDATE social_jobs SET status='working',updated=? WHERE id=?", (now(), uid))
                return dict(row)

    def checkpoint(self, uid, encrypted):
        with self.store.connection() as con:
            con.execute("UPDATE social_jobs SET checkpoint=? WHERE id=?", (encrypted, uid))

    def save_prepared(self, uid, prepared):
        with self.store.connection() as con:
            con.execute("UPDATE social_jobs SET prepared=? WHERE id=?", (packed(prepared), uid))

    def finish(self, uid, status, *, seconds=0, remote=None, receipt=None, visibility=None, issue=None, failures=0):
        with self.store.connection() as con:
            con.execute("""UPDATE social_jobs SET status=CASE WHEN status='pausing' AND ?='processing'
                        THEN 'paused' ELSE ? END,next_at=?,remote=COALESCE(?,remote),receipt=COALESCE(?,receipt),
                        actual_visibility=COALESCE(?,actual_visibility),issue=?,
                        failures=?,updated=? WHERE id=?""",
                        (status, status, time.time() + seconds, remote, receipt, visibility, issue, failures, now(), uid))

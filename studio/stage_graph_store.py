"""Immutable project-owned LTX templates, plus short-lived native editor sessions."""
import json
from time import time
from uuid import uuid4

from director_core import Plan, stable_hash
from film_core import film_error, identifier
from stage_graph_rules import EMPTY
from store import Conflict, now


class WorkflowStore:
    def __init__(self, store):
        self.store = store
        with store.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS ltx_workflow_versions (
                    id TEXT PRIMARY KEY, family TEXT NOT NULL, parent TEXT, name TEXT NOT NULL,
                    digest TEXT, body TEXT NOT NULL, created TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS ltx_workflow_family ON ltx_workflow_versions(family);
                CREATE TABLE IF NOT EXISTS ltx_editor_sessions (
                    id TEXT PRIMARY KEY, expires REAL NOT NULL, body TEXT NOT NULL);
            """)

    def list(self):
        with self.store.connection() as db:
            return [dict(row) for row in db.execute(
                "SELECT id, family, parent, name, created FROM ltx_workflow_versions ORDER BY rowid DESC")]

    def revision(self, id):
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM ltx_workflow_versions WHERE id=?", (id,)).fetchone()
        if not row:
            raise film_error("This workflow revision does not belong to this Film project.", "workflow_missing", 404)
        fields = dict(row)
        fields.update(json.loads(fields.pop("body")))
        return fields

    def open(self, content):
        key = uuid4().hex
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM ltx_editor_sessions WHERE expires < ?", (time(),))
            db.execute("DELETE FROM ltx_editor_sessions WHERE rowid NOT IN "
                       "(SELECT rowid FROM ltx_editor_sessions ORDER BY rowid DESC LIMIT 31)")
            db.execute("INSERT INTO ltx_editor_sessions VALUES (?,?,?)", (key, time()+7200, json.dumps(content)))
        return key

    def session(self, key):
        identifier(key, "Invalid workflow editor session.")
        with self.store.connection() as db:
            row = db.execute("SELECT body FROM ltx_editor_sessions WHERE id=? AND expires >= ?", (key, time())).fetchone()
        if not row:
            raise film_error("Reopen the graph in this project to start a new editor session.", "workflow_session", 409)
        return json.loads(row[0])

    def attach(self, repo, shot_id, expected, edited, chosen=None, version=None, session=None):
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            repo.check_idle(db)
            state = repo.load(db)
            if expected != state["revision"] or not expected:
                raise Conflict("The Director plan changed. Reopen the workflow.")
            shot = next((s for s in state["plan"]["shots"] if s["id"] == shot_id), None)
            if shot is None:
                raise film_error("Choose a shot in this Film.", "director_shot", 404)
            if version:
                if not db.execute("DELETE FROM ltx_editor_sessions WHERE id=? AND expires>=?", (session, time())).rowcount:
                    raise Conflict("This editor session was already saved or has expired.")
                key = uuid4().hex
                family, parent, name, patch, layout = version
                if family:
                    latest = db.execute("SELECT id FROM ltx_workflow_versions WHERE family=? ORDER BY rowid DESC LIMIT 1",
                                        (family,)).fetchone()
                    if not latest or latest[0] != parent:
                        raise Conflict("A newer version exists. Reopen it, or save these edits as a new named workflow.")
                db.execute("INSERT INTO ltx_workflow_versions VALUES (?,?,?,?,?,?,?)", (
                    key, family or key, parent, name, None if patch == EMPTY else stable_hash(patch),
                    json.dumps({"patch": patch, "layout": layout}), now()))
                chosen = key
            if chosen:
                if not db.execute("SELECT 1 FROM ltx_workflow_versions WHERE id=?", (chosen,)).fetchone():
                    raise film_error("This workflow does not belong to this Film.", "workflow_missing", 404)
                shot["workflow"] = chosen
            else:
                shot.pop("workflow", None)
            shot.update(edited)
            # write_plan compares against previously persisted bytes, not the edited nested dict.
            plan = Plan.parse(state["plan"])
            original = repo.load(db)
            repo.write_plan(db, original, plan)
        return chosen

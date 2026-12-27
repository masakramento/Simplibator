"""Persist director revisions, takes and jobs in one Film workspace."""
from contextlib import contextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from director_core import LocalFrame, Plan
from film_core import film_error
from film_storage import content_hash
from stage_graph_store import WorkflowStore
from social_queue import capture_export
from project_core import MediaService, PROJECT_ID
from project_storage import ProjectMedia
from store import Conflict, now


EMPTY = {"revision": None, "plan": None, "takes": {}, "accepted": {}, "export": None}


class DirectorFiles:
    def __init__(self, store):
        self.store = store
        self.media = ProjectMedia(store)
        self.workflows = WorkflowStore(store)
        self._workflow_cache = {}
        with store.connection() as con:
            con.executescript("""
                CREATE TABLE IF NOT EXISTS director_state (
                    singleton INTEGER PRIMARY KEY CHECK(singleton=1), body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS director_plans (id TEXT PRIMARY KEY, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS director_takes (
                    id TEXT PRIMARY KEY, shot TEXT NOT NULL, body TEXT NOT NULL, created TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS director_takes_by_shot ON director_takes(shot);
                CREATE TABLE IF NOT EXISTS director_runs (id TEXT PRIMARY KEY, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS director_reviews (
                    id TEXT PRIMARY KEY, take_id TEXT NOT NULL, body TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS director_reviews_by_take ON director_reviews(take_id);
            """)

    @staticmethod
    def load(con):
        row = con.execute("SELECT body FROM director_state WHERE singleton=1").fetchone()
        return json.loads(row[0]) if row else EMPTY | {"takes": {}, "accepted": {}}

    @staticmethod
    def job(con):
        row = con.execute("SELECT body FROM director_runs ORDER BY rowid DESC LIMIT 1").fetchone()
        return json.loads(row[0]) if row else None

    @staticmethod
    def save(con, state):
        con.execute("INSERT INTO director_state VALUES (1, ?) ON CONFLICT(singleton) DO UPDATE SET body=excluded.body",
                    (json.dumps(state, ensure_ascii=False),))

    def snapshot(self):
        with self.store.connection() as con:
            con.execute("BEGIN")
            state, job = self.load(con), self.job(con)
            active = {row["id"]: self.summary(json.loads(row["body"])) for row in con.execute(
                "SELECT id,body FROM director_takes WHERE id IN (SELECT value FROM json_each(?))",
                (json.dumps(state["takes"]),))}
            state["takes"] = {shot: active[tid] for shot, tid in state["takes"].items() if tid in active}
            state["reviews"] = {row["take_id"]: json.loads(row["body"]) for row in con.execute(
                "SELECT take_id,body FROM director_reviews WHERE take_id IN (SELECT value FROM json_each(?)) ORDER BY rowid",
                (json.dumps(list(active)),))}
            return state, job

    @staticmethod
    def summary(value):
        return {key: item for key, item in value.items() if key != "engine"}

    def takes(self, shot_id):
        return self.take_page(shot_id)[0]

    def take_page(self, shot_id, before=None):
        """Page by immutable take ID, even if a new render arrives between requests."""
        limit = 200
        with self.store.connection() as con:
            con.execute("BEGIN")
            query = "SELECT id, body FROM director_takes WHERE shot=?"
            params = [shot_id]
            if before is not None:
                cursor = con.execute("SELECT rowid FROM director_takes WHERE shot=? AND id=?",
                                     (shot_id, before)).fetchone()
                if cursor is None:
                    raise film_error("Take not found for this shot.", "director_take", 404)
                query += " AND rowid < ?"
                params.append(cursor[0])
            rows = con.execute(query + " ORDER BY rowid DESC LIMIT ?", (*params, limit + 1)).fetchall()
        next_before = rows[limit - 1]["id"] if len(rows) > limit else None
        return [self.summary(json.loads(row["body"])) for row in rows[:limit]], next_before

    def take(self, take_id):
        with self.store.connection() as con:
            value = con.execute("SELECT body FROM director_takes WHERE id=?", (take_id,)).fetchone()
        if not value:
            raise film_error("Take not found in this project.", "director_take", 404)
        return json.loads(value[0])

    @staticmethod
    def check_idle(con):
        job = DirectorFiles.job(con)
        if job and job["state"] in {"running", "stopping"}:
            raise film_error("Pause the Director run before changing the project.", "director_busy", 409)

    def save_plan(self, plan, expected):
        for shot in plan.shots:
            if shot.adapter:
                from film_shot_lora import verified
                verified(self, shot.adapter)
            if shot.workflow:
                self.graph_revision(shot.workflow)
            for ref in (shot.first, shot.last):
                if ref:
                    self.pin(ref, "image/png", 32 * 1024 * 1024)
        if plan.soundtrack:
            self.pin(plan.soundtrack, ("audio/wav", "audio/mpeg"), 128 * 1024 * 1024)
        with self.store.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            self.check_idle(con)
            state = self.load(con)
            if state["revision"] != expected:
                raise Conflict("The director plan changed. Reload before saving.")
            self.write_plan(con, state, plan)

    def write_plan(self, con, state, plan):
        body = plan.dto()
        if state["plan"] == body:
            return
        revision = uuid4().hex
        con.execute("INSERT INTO director_plans VALUES (?,?)", (revision, json.dumps(body, ensure_ascii=False)))
        kept = {shot.id for shot in plan.shots}
        state["takes"] = {k: v for k, v in state["takes"].items() if k in kept}
        state["accepted"] = {k: v for k, v in state["accepted"].items() if k in kept}
        state.update(plan=body, revision=revision)
        self.save(con, state)

    def graph_revision(self, revision):
        if revision not in self._workflow_cache:
            self._workflow_cache[revision] = self.workflows.revision(revision)
        return self._workflow_cache[revision]

    def create_job(self, run, expected, take_ids=None):
        with self.store.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            self.check_idle(con)
            state = self.load(con)
            if state["revision"] != expected or (take_ids is not None and state["takes"] != take_ids):
                raise Conflict("The director plan or take selection changed. Reload before starting.")
            if "reviewRevision" in run and state.get("review", {}).get("revision") != run["reviewRevision"]:
                raise Conflict("The quality review changed. Reload before starting.")
            if "stages" in run:
                latest = con.execute("SELECT id FROM film_stage_revisions ORDER BY rowid DESC LIMIT 1").fetchone()
                if run["stages"]["stageRevision"] != (latest[0] if latest else None):
                    raise Conflict("Film stage settings changed before the job started. Review the run again.")
            con.execute("INSERT INTO director_runs VALUES (?,?)", (run["id"], json.dumps(run, ensure_ascii=False)))

    def alter_job(self, id, fields, *, preserve_stop=True):
        with self.store.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            job = self.job(con)
            if not job or job["id"] != id:
                return None
            if preserve_stop and job["state"] == "stopping" and fields.get("state") == "running":
                fields = {k: v for k, v in fields.items() if k != "state"}
            job.update(fields)
            if job["state"] == "completed" and job.get("phase") == "export":
                state = self.load(con)
                receipt = state.get("export")
                if receipt and receipt["revision"] == job["revision"]:
                    capture_export(con, "director", receipt, state["plan"]["title"],
                                   (job.get("stages") or {}).get("stageRevision"))
            con.execute("UPDATE director_runs SET body=? WHERE id=?", (json.dumps(job, ensure_ascii=False), id))
            return job

    def select_take(self, shot_id, take_id, expected_revision, expected_take):
        take = self.take(take_id)
        if take["shotId"] != shot_id:
            raise film_error("This take belongs to another shot.", "director_take", 404)
        self.verified(take["sha256"], take["url"])
        with self.store.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            self.check_idle(con)
            state = self.load(con)
            if state["revision"] != expected_revision or state["takes"].get(shot_id) != expected_take:
                raise Conflict("The take selection changed.")
            if not state["plan"] or not any(shot["id"] == shot_id for shot in state["plan"]["shots"]):
                raise film_error("Shot not found in this plan.", "director_shot", 404)
            state["takes"][shot_id] = take_id
            state["accepted"].pop(shot_id, None)
            self.save(con, state)

    def accept(self, shot, pair, expected_revision):
        with self.store.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            self.check_idle(con)
            state = self.load(con)
            if state["revision"] != expected_revision:
                raise Conflict("The director plan changed.")
            plan = Plan.parse(state["plan"])
            order = [item.id for item in plan.shots]
            if shot not in order or order.index(shot) == 0:
                raise film_error("This shot has no previous boundary.", "director_reference")
            if [state["takes"].get(shot), state["takes"].get(order[order.index(shot) - 1])] != pair:
                raise Conflict("The boundary changed.")
            state["accepted"][shot] = pair
            self.save(con, state)

    def update_review(self, expected, review_revision, *, enabled=None, record=None):
        with self.store.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            self.check_idle(con)
            state = self.load(con)
            review = state.get("review", {"enabled": False, "revision": None})
            if state["revision"] != expected or review["revision"] != review_revision:
                raise Conflict("The plan or quality review changed. Reload before reviewing.")
            if record is not None:
                if state["takes"].get(record["shot"]) != record["take"]:
                    raise Conflict("The selected take changed. Review the current take.")
                con.execute("INSERT INTO director_reviews VALUES (?,?,?)",
                            (record["id"], record["take"], json.dumps(record, ensure_ascii=False)))
            state["review"] = {"enabled": review["enabled"] if enabled is None else enabled, "revision": uuid4().hex}
            self.save(con, state)

    def review_history(self, take_id):
        self.take(take_id)
        with self.store.connection() as con:
            return [json.loads(row[0]) for row in con.execute(
                "SELECT body FROM director_reviews WHERE take_id=? ORDER BY rowid DESC LIMIT 200", (take_id,))]

    def path(self, url):
        bits = url.split("/")
        if (len(bits) != 4 or bits[:2] != ["", "media"] or not PROJECT_ID.fullmatch(bits[2])
                or Path(bits[3]).name != bits[3]):
            raise film_error("A saved director file is invalid.", "director_media", 422)
        parent = self.store.media.resolve()
        path = (parent / bits[2] / bits[3]).resolve()
        if path.parent.parent != parent or path.parent.name != bits[2] or path.name != bits[3] or not path.is_file():
            raise film_error("A saved director file is missing.", "director_media", 404)
        return path

    @staticmethod
    def digest(path):
        return content_hash(path, sync=True)

    def verified(self, sha, url):
        path = self.path(url)
        if content_hash(path) != sha:
            raise film_error("A director source changed on disk. Reimport or regenerate it.", "director_media", 422)
        return path

    def pin(self, ref, mime, limit, check_hash=False):
        item = self.media.find(ref.asset, ref.revision)
        if not item:
            raise film_error("The media revision does not belong to this Film project.", "director_reference", 404)
        allowed = (mime,) if isinstance(mime, str) else mime
        if item["mime"] not in allowed or item["size"] > limit:
            raise film_error("Choose a supported local frame or soundtrack.", "director_reference")
        path = self.verified(item["sha256"], item["url"]) if check_hash else self.path(item["url"])
        return LocalFrame(path, item["sha256"]), item["url"]

    @contextmanager
    def staging(self):
        with TemporaryDirectory(prefix=".director-", dir=self.store.root) as temp:
            yield Path(temp)

    def publish_take(self, directory, take, revision):
        shot_id = take["shotId"]
        with self.store.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            state = self.load(con)
            if state["revision"] != revision:
                raise Conflict("The plan changed before this take could be saved.")
            con.execute("INSERT INTO director_takes VALUES (?,?,?,?)",
                        (take["id"], shot_id, json.dumps(take, ensure_ascii=False), now()))
            state["takes"][shot_id] = take["id"]
            state["accepted"].pop(shot_id, None)
            self.save(con, state)
            # If the outcome of SQLite commit is uncertain retain the old take and
            # any published directory for recovery; never overwrite existing files.
            directory.replace(self.store.media / take["id"])

    def publish_export(self, directory, receipt):
        with self.store.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            state = self.load(con)
            if state["revision"] != receipt["revision"] or state["takes"] != receipt["takes"]:
                raise Conflict("The cut changed before this export could be saved.")
            state["export"] = receipt
            self.save(con, state)
            job = self.job(con) or {}
            capture_export(con, "director", receipt, state["plan"]["title"],
                           (job.get("stages") or {}).get("stageRevision"))
            directory.replace(self.store.media / receipt["id"])

    def publish_frame(self, directory, value, name):
        # Captured stills are normal revisioned project media and remain valid
        # inputs after the Studio restarts or the take selection changes.
        with (directory / "frame.png").open("rb") as stream:
            return MediaService(self.media).import_file(stream, value, name)

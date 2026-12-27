"""A restartable local worker for approved publishing jobs. No open browser is needed."""

from contextlib import closing, contextmanager
import json
import logging
import os
import re
import sqlite3
from threading import Event, Lock, Thread

from project_core import WorkspaceError
from social_queue import PublicationQueue, packed, table
from social_sources import UploadMedia


@contextmanager
def job_lock(path):
    """The operating system releases this exclusive lock on process exit."""
    with path.open("a+b") as stream:
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                yield False
                return
            try:
                yield True
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
            yield True


def locked_folder(store, uid):
    if not re.fullmatch(r"[a-f0-9]{32}", uid):
        raise ValueError("Invalid publication ID")
    base = store.root / ".social-uploads"
    folder = base / uid
    for item in (base, folder):
        if item.resolve() != item.absolute():
            raise WorkspaceError("Local publishing storage was redirected.", "social_storage")
        item.mkdir(exist_ok=True)
    marker = folder / "worker.lock"
    if marker.resolve() != marker.absolute():
        raise WorkspaceError("Local publishing storage was redirected.", "social_storage")
    return folder, marker


class Dispatch:
    def __init__(self, workspaces, renderer, accounts, step, provider_error, seal, unseal):
        self.workspaces, self.media = workspaces, UploadMedia(renderer)
        self.accounts, self.step, self.provider_error = accounts, step, provider_error
        self.seal, self.unseal = seal, unseal
        self.jobs = {}
        self.mutex, self.wake, self.quit = Lock(), Event(), Event()

    def watch(self, scope, store):
        with self.mutex:
            self.jobs[scope] = PublicationQueue(store)
        self.wake.set()

    def recover(self):
        # Only open a project's Store when its database already contains outstanding approvals.
        for project in self.workspaces.list():
            try:
                legacy = project.id == "legacy"
                path = self.workspaces.legacy.db if legacy else self.workspaces.folder(project.id) / "project.sqlite3"
                if not path.is_file():
                    continue
                with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as con:
                    if not table(con, "social_jobs") or not con.execute("""SELECT 1 FROM social_jobs
                            WHERE status IN ('armed','queued','working','processing','pausing') LIMIT 1""").fetchone():
                        continue
                _, store = self.workspaces.open(None if legacy else project.id)
                self.watch(project.id, store)
            except (OSError, sqlite3.Error, WorkspaceError):
                logging.warning("Could not inspect one local publication queue.")

    def run_one(self, scope, queue, uid):
        folder, marker = locked_folder(queue.store, uid)
        with job_lock(marker) as acquired:
            if not acquired:
                return
            job = queue.claim(uid)
            if not job:
                return
            purpose = f"social-upload:{scope}:{uid}:{job['provider']}"
            def checkpoint(state):
                queue.checkpoint(uid, self.seal(packed(state).encode(), purpose))
            try:
                state = json.loads(self.unseal(job["checkpoint"], purpose)) if job["checkpoint"] is not None else {}
                cred = self.accounts(scope).credential(job["account"], job["provider"])
                if (cred["externalId"], cred["provider"]) != (job["external"], job["provider"]):
                    raise WorkspaceError("Reconnect the originally selected account.", "social_account", 409)
                source = json.loads(job["source"])
                existing = json.loads(job["prepared"]) if job["prepared"] else None
                path, prepared = self.media.prepare(queue.store, source, folder, existing, provider=job["provider"])
                if not existing:
                    queue.save_prepared(uid, prepared)
                settings = json.loads(job["settings"])
                settings.update({k: prepared[k] for k in ("durationSeconds","width","height","fps")})
                proof = {"app_secret_proof": cred["appSecretProof"]} if cred.get("appSecretProof") else {}
                reply = self.step(job["provider"], job["external"], cred["accessToken"], path, settings, state, checkpoint, **proof)
                status = reply["status"]
                if status not in {"pending","published","submitted","uncertain"}:
                    raise ValueError("Unrecognized provider outcome")
                checkpoint(reply["state"])
                queue.finish(uid, "processing" if status == "pending" else status,
                             seconds=max(0, min(86400, float(reply.get("retryAfter") or 0))),
                             remote=reply.get("remoteId"), receipt=reply.get("receiptId"),
                             visibility=reply.get("actualVisibility"), issue=reply.get("reason"))
            except self.provider_error as exc:
                failures = job["failures"] + 1
                delay = max(int(getattr(exc, "retry_after", 0) or 0), min(3600, 2 ** min(11, failures)))
                retry = exc.retryable and failures <= 10
                queue.finish(uid, "processing" if retry else "failed", seconds=delay, issue=str(exc)[:300], failures=failures)
            except WorkspaceError as exc:
                queue.finish(uid, "blocked", issue=str(exc)[:300])
            except Exception:
                # No raw exception, URLs, tokens or provider response bodies leave this worker.
                # Retain the last durable checkpoint for explicit, phase-aware recovery.
                queue.finish(uid, "blocked", issue="Local upload processing stopped. Check the account and video, then retry.")

    def tick(self):
        with self.mutex:
            items = list(self.jobs.items())
        for scope, queue in items:
            try:
                for uid in queue.due():
                    self.run_one(scope, queue, uid)
                if not queue.active():
                    with self.mutex:
                        if self.jobs.get(scope) is queue:
                            self.jobs.pop(scope)
            except (OSError, sqlite3.Error, WorkspaceError):
                logging.warning("A local publication queue is temporarily unavailable.")

    def start(self):
        def run():
            self.recover()
            while not self.quit.is_set():
                self.wake.clear()
                self.tick()
                self.wake.wait(2)
        Thread(target=run, daemon=True, name="social-publishing").start()

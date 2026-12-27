"""Opt-in Telegram review of an immutable post before the ordinary publication queue."""

import hmac
import json
import logging
import secrets
import sqlite3
from threading import Thread
import time
from uuid import uuid4

from project_core import WorkspaceError
from social_providers import account_policy
from social_publishing import Publishing
from social_queue import packed
from social_review_inbox import consume, database, dbpath, digest, positive, proof, signed_review
from social_review_telegram import preview, prompt, receipt, send_buttons, send_document
from social_sources import SocialVideos, source_file, video_info
from telegram_setup import TOKEN, owner_vault, telegram


def binding_for(vault):
    owner = vault.read()["accounts"].get("owner")
    if (not isinstance(owner, dict) or not positive(owner.get("bot")) or not positive(owner.get("chat"))
            or not isinstance(owner.get("token"), str) or not TOKEN.fullmatch(owner["token"])
            or int(owner["token"].partition(":")[0]) != owner["bot"]):
        raise WorkspaceError("Pair your private Telegram chat in Studio setup first.", "review_pair", 409)
    return owner


def snapshot(service, body):
    source, targets = service.validate(body, ready_only=True)
    metadata = {k: targets[0][1][k] for k in ("title", "description", "aiGenerated")}
    accounts = []
    for account, settings in targets:
        target = {k: v for k, v in settings.items() if k not in metadata}
        target.update(account=account["id"], provider=account["provider"], externalId=account["externalId"],
                      display=account["displayName"], accountRevision=account.get("revision"))
        accounts.append(target)
    return (dict(metadata, source=source, targets=accounts, projectId=service.project.id,
                 projectName=service.project.name, language=body["language"], confirmed=True), targets)


class Reviews:
    def __init__(self, workspaces, renderer, dispatch, vault_factory=owner_vault, policy=account_policy):
        self.workspaces, self.renderer, self.dispatch = workspaces, renderer, dispatch
        self.vault_factory, self.policy = vault_factory, policy

    def vault(self):
        return self.vault_factory(self.workspaces.root)

    def history(self, scope):
        try:
            root = self.vault().root.parent
        except WorkspaceError:
            return []
        if not dbpath(root).is_file():
            return []
        with database(root) as db:
            rows = db.execute("""SELECT id,state,expires,payload FROM reviews
                               WHERE scope=? ORDER BY rowid DESC LIMIT 50""", (scope,))
            return [{"id": row["id"], "status": row["state"], "expires": row["expires"],
                     "title": json.loads(row["payload"])["title"]} for row in rows]

    def cancel(self, scope, uid):
        root = self.vault().root.parent
        if not isinstance(uid, str) or not dbpath(root).is_file():
            raise WorkspaceError("Unknown Telegram review.", "review_missing", 404)
        with database(root) as db:
            changed = db.execute("""UPDATE reviews SET state='canceled' WHERE id=? AND scope=?
                                   AND state IN ('waiting','uncertain')""", (uid, scope))
            if not changed.rowcount:
                raise WorkspaceError("This review is unavailable or already decided.", "review_final", 409)

    def request(self, service, body):
        scope = service.project.id
        if (body.get("projectId") != scope or body.get("language") not in ("uk", "en")
                or body.get("telegramReview") is not True or body.get("confirmed") is not True):
            raise WorkspaceError("Confirm private Telegram delivery for this project.", "review_consent")
        vault = self.vault()
        binding = binding_for(vault)
        root = vault.root.parent
        monitored = (root / "outbox.sqlite3").is_file() or (root / "review-reader-v1").is_file()
        if monitored and not (root / "review-reader-v1").is_file():
            raise WorkspaceError("Restart the updated local Telegram monitor first.", "review_monitor", 409)
        if not monitored:
            # Fresh dedicated bot. Do not advance cursors or alter an existing webhook.
            hook = telegram(binding["token"], "getWebhookInfo", {})
            if not isinstance(hook, dict) or hook.get("url") or hook.get("pending_update_count", 0) >= 100:
                raise WorkspaceError("This bot already has a webhook or a full inbox.", "review_monitor", 409)
        payload, _ = snapshot(service, body)
        uid, expires = uuid4().hex, int(time.time()) + 86400
        data = packed(payload)
        yes, no = ("sr1:" + secrets.token_urlsafe(24) for _ in range(2))
        key = digest(packed([payload["source"]["sha256"], sorted(t["account"] for t in payload["targets"])]))
        try:
            with database(root) as db:
                db.execute("""INSERT INTO reviews(id,scope,payload,state,expires,fingerprint,yes,no)
                             VALUES(?,?,?,'sending',?,?,?,?)""", (uid, scope, data, expires, key, digest(yes), digest(no)))
        except sqlite3.IntegrityError:
            raise WorkspaceError("Check the existing review before sending again.", "review_duplicate", 409) from None
        sending = False
        try:
            video, ext, proxy = preview(self.renderer, service.store, payload["source"])
            message = prompt(payload, expires, proxy)
            caption = ("Перегляд для погодження" if payload["language"] == "uk" else "Private preview") + " · " + uid[:8]
            if binding != binding_for(self.vault()):
                raise WorkspaceError("Telegram pairing changed.", "review_pair", 409)
            sending = True
            media = receipt(binding, send_document(binding, video, ext, caption))
            with database(root) as db:
                if not db.execute("UPDATE reviews SET media=? WHERE id=? AND state='sending'", (media, uid)).rowcount:
                    raise ValueError
            mid = send_buttons(binding, media, message, yes, no, payload["language"])
            with database(root) as db:
                row = db.execute("SELECT * FROM reviews WHERE id=? AND state='sending'", (uid,)).fetchone()
                if not row or mid == media or row["payload"] != data or row["scope"] != scope:
                    raise ValueError
                signature = signed_review(dict(row, message=mid), binding)
                db.execute("UPDATE reviews SET state='waiting', message=?,signature=? WHERE id=?", (mid, signature, uid))
        except Exception as exc:
            with database(root) as db:
                db.execute("UPDATE reviews SET state=? WHERE id=? AND state='sending'",
                           ("uncertain" if sending else "blocked", uid))
            if not sending and isinstance(exc, WorkspaceError):
                raise
            raise WorkspaceError("Preview delivery could not be verified. No publication was authorized.",
                                 "review_uncertain", 409) from None

    def release(self, row, binding):
        if (not hmac.compare_digest(signed_review(row, binding), row["signature"] or "")
                or not hmac.compare_digest(proof(binding, row["signature"], "approved", row["event"]),
                                           row["receipt"] or "")):
            raise ValueError
        body, scope = json.loads(row["payload"]), row["scope"]
        if scope != body["projectId"] or body["source"]["future"]:
            raise ValueError
        project, store = self.workspaces.open(None if scope == "legacy" else scope)
        def inspect(src):
            return video_info(self.renderer, source_file(store, src["url"]))[0]
        service = Publishing(project, store, SocialVideos(project, store, None), self.dispatch.accounts(scope),
                             self.dispatch, self.policy, inspect)
        current, targets = snapshot(service, body)
        if current != body or time.time() >= row["expires"] or binding != binding_for(self.vault()):
            raise ValueError
        service.queue.add(current["source"], targets, review_id=row["id"])
        self.dispatch.watch(scope, store)

    def tick(self):
        vault = self.vault()
        root = vault.root.parent
        if not dbpath(root).is_file():
            return
        with database(root) as db:
            pending = db.execute("""SELECT 1 FROM reviews WHERE state IN ('waiting','approved')
                                    OR decision IS NOT NULL LIMIT 1""").fetchone()
        if not pending:
            return
        binding = binding_for(vault)
        if not (root / "review-reader-v1").is_file() and not (root / "outbox.sqlite3").is_file():
            with database(root) as db:
                waiting = db.execute("SELECT 1 FROM reviews WHERE state='waiting' LIMIT 1").fetchone()
            if waiting:
                updates = telegram(binding["token"], "getUpdates", {"timeout": 0, "limit": 100,
                                                                    "allowed_updates": ["message","callback_query"]})
                consume(root, binding, updates)
        # No network requests while holding a review DB lock.
        with database(root) as db:
            rows = db.execute("SELECT * FROM reviews WHERE state='approved' OR decision IS NOT NULL").fetchall()
        for row in rows:
            if row["decision"]:
                with database(root) as db:
                    notify = db.execute("UPDATE reviews SET decision=NULL WHERE id=? AND decision IS NOT NULL",
                                        (row["id"],)).rowcount
                if notify and hmac.compare_digest(signed_review(row, binding), row["signature"] or ""):
                    try:
                        telegram(binding["token"], "answerCallbackQuery", {"callback_query_id": row["decision"]})
                        telegram(binding["token"], "editMessageReplyMarkup", {"chat_id": binding["chat"],
                                                                              "message_id": row["message"]})
                    except WorkspaceError:
                        pass  # The decision already committed. Never resend a preview on an expired spinner.
            if row["state"] == "approved":
                try:
                    self.release(row, binding)
                    state = "queued"
                except Exception:
                    state = "blocked"
                with database(root) as db:
                    db.execute("UPDATE reviews SET state=? WHERE id=? AND state='approved'", (state, row["id"]))

    def start(self):
        def run():
            while not self.dispatch.quit.wait(5):
                try:
                    self.tick()
                except WorkspaceError:
                    continue
                except Exception:
                    logging.warning("The local Telegram review inbox is temporarily unavailable.")
        Thread(target=run, daemon=True, name="social-reviews").start()

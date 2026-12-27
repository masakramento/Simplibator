"""Local Telegram review receipts. Only the paired bot's update reader can record a decision."""

from contextlib import closing, contextmanager
import hashlib
import hmac
import json
from pathlib import Path
import re
import sqlite3
import time


def digest(value):
    return hashlib.sha256(value.encode("utf8")).hexdigest()


def proof(binding, *items):
    """Bind the receipt to this pairing. Do not retain bot tokens or keyboard secrets."""
    value = json.dumps(["studio-review-v1", binding["bot"], binding["chat"], *items],
                       separators=(",", ":"), ensure_ascii=False)
    return hmac.digest(binding["token"].encode("ascii"), value.encode("utf8"), "sha256").hex()


def dbpath(root):
    return Path(root) / "social-review.sqlite3"


@contextmanager
def database(root):
    path = dbpath(root)
    if path.resolve() != path.absolute() or (path.exists() and path.stat().st_nlink != 1):
        raise OSError("Review storage was redirected.")
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE IF NOT EXISTS reviews (
                id TEXT PRIMARY KEY, scope TEXT NOT NULL, payload TEXT NOT NULL, state TEXT NOT NULL,
                expires INTEGER NOT NULL, fingerprint TEXT NOT NULL,
                yes TEXT NOT NULL, no TEXT NOT NULL, media INTEGER, message INTEGER,
                signature TEXT, decision TEXT, event TEXT UNIQUE, receipt TEXT);
            CREATE UNIQUE INDEX IF NOT EXISTS review_once ON reviews(scope,fingerprint)
                WHERE state IN ('sending','waiting','approved','uncertain');
        """)
        db.execute("BEGIN IMMEDIATE")
        db.execute("""UPDATE reviews SET state='expired'
                      WHERE state IN ('sending','waiting','approved','uncertain') AND expires<=?""", (time.time(),))
        # Never retry a partially delivered preview after a process exit.
        db.execute("UPDATE reviews SET state='uncertain' WHERE state='sending' AND expires<=?",
                   (time.time() + 86400 - 600,))
        yield db


def signed_review(row, binding):
    return proof(binding, row["id"], row["scope"], row["payload"], row["expires"], row["media"],
                 row["message"], row["yes"], row["no"])


def positive(value):
    return type(value) is int and 0 < value < 2**63 - 1


def decision(update, binding):
    if (not isinstance(update, dict) or set(update) != {"callback_query", "update_id"}
            or not positive(update["update_id"])):
        return None
    query = update["callback_query"]
    if not isinstance(query, dict) or "inline_message_id" in query:
        return None
    data, message, sender = query.get("data"), query.get("message"), query.get("from")
    if (not isinstance(data, str) or not re.fullmatch(r"sr1:[a-zA-Z0-9_-]{32}", data)
            or not isinstance(query.get("id"), str) or not 1 <= len(query["id"]) <= 128
            or not isinstance(sender, dict) or sender.get("is_bot") is not False
            or not positive(sender.get("id")) or sender["id"] != binding["chat"]
            or not isinstance(message, dict) or not positive(message.get("message_id"))
            or not positive(message.get("date"))
            or any(k in message for k in ("via_bot", "forward_origin", "forward_date", "sender_chat"))):
        return None
    chat, author = message.get("chat"), message.get("from")
    if (not isinstance(chat, dict) or chat.get("type") != "private" or not positive(chat.get("id"))
            or chat["id"] != binding["chat"] or not isinstance(author, dict)
            or author.get("is_bot") is not True or not positive(author.get("id")) or author["id"] != binding["bot"]):
        return None
    return message["message_id"], digest(data), f"{binding['bot']}:{update['update_id']}", query["id"]


def consume(root, binding, updates):
    """Persist decisions before advancing a monitor cursor. Never treat a button as owner text."""
    if not dbpath(root).is_file() or not isinstance(updates, list) or len(updates) > 100:
        return []
    accepted = []
    with database(root) as db:
        for update in updates:
            match = decision(update, binding)
            if not match:
                continue
            message, key, event, callback = match
            row = db.execute("""SELECT * FROM reviews WHERE state='waiting' AND message=?
                               AND (yes=? OR no=?)""", (message, key, key)).fetchone()
            if not row or not hmac.compare_digest(signed_review(row, binding), row["signature"] or ""):
                continue
            state = "approved" if row["yes"] == key else "rejected"
            signature = proof(binding, row["signature"], state, event)
            changed = db.execute("""UPDATE OR IGNORE reviews SET state=?, decision=?,event=?,receipt=?
                                  WHERE id=? AND state='waiting'""", (state, callback, event, signature, row["id"]))
            if changed.rowcount:
                accepted.append(callback)
    return accepted


def monitor_updates(root, binding, updates):
    """Exclude private review replies from the general-purpose owner relay."""
    if not isinstance(updates, list) or len(updates) > 100 or not dbpath(root).is_file():
        return updates
    consume(root, binding, updates)
    routed = []
    with database(root) as db:
        for update in updates:
            msg = update.get("message") if isinstance(update, dict) else None
            reply = msg.get("reply_to_message") if isinstance(msg, dict) else None
            mid = reply.get("message_id") if isinstance(reply, dict) else None
            if positive(mid) and db.execute("SELECT 1 FROM reviews WHERE media=? OR message=?", (mid, mid)).fetchone():
                routed.append({"update_id": update.get("update_id")})
            else:
                routed.append(update)
    return routed

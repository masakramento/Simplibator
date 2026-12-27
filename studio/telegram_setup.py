"""Explicit, two-way pairing for a fresh workspace. No background consumer."""
from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
import re
import secrets
from threading import Lock
import time

from project_core import WorkspaceError
from social_accounts_vault import AccountVault, protect_bytes, unprotect_bytes


TTL = 300
TOKEN = re.compile(r"([1-9][0-9]{3,18}):[a-zA-Z0-9_-]{20,128}")
BOT = re.compile(r"[a-zA-Z][a-zA-Z0-9_]{1,28}bot", re.I | re.ASCII)


def failure(code, status=409):
    return WorkspaceError("Telegram setup could not be completed.", "telegram_" + code, status)


def owner_vault(workspace):
    """Match the installed delivery_root and OwnerVault without starting any worker."""
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    if os.name != "nt" or not local.is_absolute() or local.drive.startswith("\\"):
        raise failure("vault")
    key = sha256(os.path.normcase(str(Path(workspace).resolve())).encode()).hexdigest()
    directory = local / "Simplibator" / "owner-delivery" / key / "credentials"
    if directory.resolve() != directory or any((p / ".git").exists() for p in directory.parents):
        raise failure("vault")
    vault = AccountVault("legacy", directory)
    vault.purpose = "owner-telegram-delivery:v1"
    return vault


def telegram(token, method, data):
    """Fixed TLS host. Never surface a secret-bearing URL, response or exception."""
    client = http.client.HTTPSConnection("api.telegram.org", timeout=6)
    try:
        client.request("POST", "/bot" + token + "/" + method, json.dumps(data).encode("utf-8"),
                       {"Content-Type": "application/json"})
        response = client.getresponse()
        if response.status in (401, 404):
            raise failure("token")
        if response.status in (409, 429):
            raise failure("conflict")
        raw = response.read(1024**2 + 1)
        if response.status != 200 or len(raw) > 1024**2:
            raise failure("network")
        payload = json.loads(raw)
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            raise failure("network")
        return payload["result"]
    except WorkspaceError:
        raise
    except (OSError, http.client.HTTPException, ValueError, KeyError, RecursionError):
        raise failure("network") from None
    finally:
        client.close()


def check_request(handler, body):
    headers = handler.headers_received
    hosts = headers.get_all("Host", [])
    if (handler.project.id != "legacy" or getattr(handler.server, "recovery", False)
            or handler.command != "POST" or handler.path != "/api/telegram-setup"
            or handler.client_address[0] != "127.0.0.1" or len(hosts) != 1
            or hosts[0] not in {f"{host}:{handler.server.server_port}" for host in ("127.0.0.1", "localhost")}
            or headers.get_all("Origin", []) != ["http://" + hosts[0]]
            or headers.get_all("Sec-Fetch-Site", ["same-origin"]) != ["same-origin"]
            or headers.get_content_type() != "application/json"
            or any(k.lower() in ("forwarded", "x-real-ip") or k.lower().startswith("x-forwarded-")
                   for k in headers)
            or not isinstance(body, dict) or body.get("projectId") != "legacy"):
        raise failure("denied", 403)
    action = body.get("action")
    expected = {"status": set(), "start": {"token", "consent"}, "cancel": {"session"},
                "verify": {"session", "consent", "language"}, "finish": {"session", "consent", "code"}}
    if (not isinstance(action, str) or action not in expected
            or set(body) != {"action", "projectId"} | expected[action]
            or ("consent" in body and body["consent"] is not True)):
        raise failure("denied", 403)
    return action


def private_chat(updates, command, issued):
    if not isinstance(updates, list) or len(updates) > 100:
        raise failure("network")
    matches = set()
    for update in updates:
        msg = update.get("message") if isinstance(update, dict) else None
        if not isinstance(msg, dict) or msg.get("text") != command:
            continue
        chat, sender = msg.get("chat"), msg.get("from")
        if (not isinstance(chat, dict) or not isinstance(sender, dict)
                or chat.get("type") != "private" or sender.get("is_bot") is not False
                or type(chat.get("id")) is not int or type(sender.get("id")) is not int
                or not 0 < chat["id"] == sender["id"] < 2**52
                or type(msg.get("date")) is not int or not issued - 60 <= msg["date"] <= issued + TTL + 60
                or any(k in msg for k in ("via_bot", "forward_origin", "forward_date", "sender_chat"))):
            continue
        matches.add(chat["id"])
    if not matches:
        raise failure("pending")
    if len(matches) != 1:
        raise failure("conflict")
    return matches.pop()


class TelegramSetup:
    def __init__(self, *, call=telegram, vault_factory=owner_vault):
        self.call = call
        self.vault_factory = vault_factory
        self.lock = Lock()
        self.pending = None

    def _webhook(self, token):
        info = self.call(token, "getWebhookInfo", {})
        if not isinstance(info, dict) or info.get("url") != "" or info.get("pending_update_count", 0) > 100:
            raise failure("conflict")

    def _start(self, token, workspace):
        match = TOKEN.fullmatch(token) if isinstance(token, str) else None
        if not match:
            raise failure("token")
        bot = self.call(token, "getMe", {})
        if (not isinstance(bot, dict) or bot.get("is_bot") is not True
                or type(bot.get("id")) is not int or bot["id"] != int(match[1])
                or not isinstance(bot.get("username"), str) or not BOT.fullmatch(bot["username"])):
            raise failure("token")
        self._webhook(token)
        session = secrets.token_urlsafe(24)
        challenge = secrets.token_urlsafe(24)
        self.pending = dict(session=session, workspace=workspace, bot=bot["id"], challenge=challenge,
                            token=protect_bytes(token.encode("ascii"), "telegram-setup:" + session),
                            until=time.monotonic() + TTL, issued=int(time.time()), checks=0, attempts=0)
        return dict(state="waiting", session=session, username=bot["username"], challenge=challenge)

    def _verify(self, token, pending, language):
        if language not in ("uk", "en") or "code" in pending:
            raise failure("denied", 403)
        if pending["checks"] >= 8:
            self.pending = None
            raise failure("expired")
        pending["checks"] += 1
        self._webhook(token)
        # One non-acknowledging read. No offset, webhook changes or update filter changes.
        updates = self.call(token, "getUpdates", {"timeout": 0, "limit": 100})
        chat = private_chat(updates, "/start " + pending["challenge"], pending["issued"])
        if time.monotonic() >= pending["until"]:
            raise failure("expired")
        code = f"{secrets.randbelow(10**8):08d}"
        text = (f"Код прив’язки Simplibator Studio — {code}. Введіть лише у своїй Studio. Нікому не повідомляйте."
                if language == "uk" else
                f"Simplibator Studio pairing code — {code}. Enter it only in your Studio. Do not share it.")
        # Consume the challenge before submission. A lost receipt must never trigger a retry.
        self.pending = None
        try:
            sent = self.call(token, "sendMessage", {"chat_id": chat, "text": text, "protect_content": True})
            if (sent["chat"]["type"] != "private" or sent["chat"]["id"] != chat
                    or type(sent["message_id"]) is not int or sent["message_id"] <= 0):
                raise ValueError
        except Exception:
            raise failure("unconfirmed") from None
        pending.update(chat=chat, code=code, until=time.monotonic() + TTL)
        self.pending = pending
        return {"state": "sent"}

    def _perform(self, action, workspace, body):
        pending = self.pending
        if pending and time.monotonic() >= pending["until"]:
            self.pending = pending = None
        vault = self.vault_factory(workspace)
        existing = vault.read()["accounts"]
        if "owner" in existing:
            self.pending = None
            if action == "status" and isinstance(existing["owner"], dict) and existing["owner"].get("token"):
                return {"state": "paired"}
            raise failure("existing")
        if action == "status":
            return {"state": "new"}
        if action == "start":
            return self._start(body["token"], workspace)
        if (not pending or pending["workspace"] != workspace or body["session"] != pending["session"]):
            raise failure("expired")
        if action == "cancel":
            self.pending = None
            return {"state": "new"}
        token = unprotect_bytes(pending["token"], "telegram-setup:" + pending["session"]).decode("ascii")
        if action == "verify":
            return self._verify(token, pending, body["language"])
        code = body["code"]
        if ("code" not in pending or not isinstance(code, str) or not re.fullmatch("[0-9]{8}", code)
                or not secrets.compare_digest(pending["code"], code)):
            pending["attempts"] += 1
            if pending["attempts"] >= 5:
                self.pending = None
                raise failure("expired")
            raise failure("code")
        self.pending = None
        with vault.edit() as record:
            if "owner" in record["accounts"]:
                raise failure("existing")
            if time.monotonic() >= pending["until"]:
                raise failure("expired")
            record["accounts"]["owner"] = dict(bot=pending["bot"], chat=pending["chat"], token=token)
        return {"state": "paired"}

    def handle(self, handler, body):
        action = check_request(handler, body)
        if not self.lock.acquire(blocking=False):
            raise failure("busy")
        try:
            return self._perform(action, handler.server.workspaces.root, body)
        except WorkspaceError as exc:
            if exc.code.startswith("telegram_"):
                raise
            raise failure("vault") from None
        except Exception:
            raise failure("vault") from None
        finally:
            self.lock.release()

"""Synthetic pairing only. Never open a live workspace, contact Telegram or start a worker."""
from contextlib import contextmanager
from email.message import Message
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import telegram_setup as setup
from project_core import WorkspaceError

TOKEN = "123456789:" + "synthetic_TEST_" * 2
CHAT = 987654321
BOT = 123456789


class Vault:
    def __init__(self):
        self.accounts = {}

    def read(self):
        return {"accounts": dict(self.accounts)}

    @contextmanager
    def edit(self):
        yield {"accounts": self.accounts}


def handler():
    h = Message()
    h["Content-Type"] = "application/json"
    h["Host"] = "127.0.0.1:8910"
    h["Origin"] = "http://" + h["Host"]
    h["Sec-Fetch-Site"] = "same-origin"
    server = SimpleNamespace(server_port=8910, workspaces=SimpleNamespace(root="synthetic"))
    return SimpleNamespace(headers_received=h, server=server, command="POST", path="/api/telegram-setup",
                           client_address=("127.0.0.1", 1), project=SimpleNamespace(id="legacy"))


class TelegramSetupTests(unittest.TestCase):
    def setUp(self):
        self.handler = handler()
        self.vault = Vault()
        self.calls, self.updates = [], []
        self.webhook = {"url": "", "pending_update_count": 0}
        self.bot = {"id": BOT, "is_bot": True, "username": "Synthetic_bot"}
        self.setup = setup.TelegramSetup(call=self.call, vault_factory=lambda _: self.vault)
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("network disabled")))
        self.enterContext(patch("telegram_setup.protect_bytes", side_effect=lambda *args: b"mock ciphertext"))
        self.enterContext(patch("telegram_setup.unprotect_bytes", side_effect=lambda *args: TOKEN.encode()))

    def call(self, token, method, data):
        self.assertEqual(token, TOKEN)
        self.calls.append(method)
        if method == "getMe":
            return self.bot
        if method == "getWebhookInfo":
            return self.webhook
        if method == "getUpdates":
            self.assertEqual(data, {"timeout": 0, "limit": 100})
            return self.updates
        self.assertEqual(method, "sendMessage")
        self.assertEqual(data["chat_id"], CHAT)
        self.assertTrue(data["protect_content"])
        self.assertNotIn(TOKEN, data["text"])
        self.code = re.search("[0-9]{8}", data["text"])[0]
        return {"chat": {"type": "private", "id": CHAT}, "message_id": 123}

    def post(self, action, **data):
        result = self.setup.handle(self.handler, dict(projectId="legacy", action=action, **data))
        self.assertNotIn(TOKEN, json.dumps(result))
        self.assertNotIn(str(CHAT), json.dumps(result))
        return result

    def denied(self, key, action, **data):
        with self.assertRaises(WorkspaceError) as error:
            self.post(action, **data)
        self.assertEqual(error.exception.code, "telegram_" + key)
        self.assertNotIn(TOKEN, str(error.exception))

    def start(self):
        result = self.post("start", token=TOKEN, consent=True)
        self.assertEqual(result["state"], "waiting")
        self.assertNotIn(TOKEN, str(self.setup.pending))
        self.session = result["session"]
        self.verify = dict(session=self.session, consent=True, language="uk")
        self.message = {"text": "/start " + result["challenge"], "date": int(time.time()),
                        "chat": {"type": "private", "id": CHAT}, "from": {"id": CHAT, "is_bot": False}}

    def send(self):
        self.start()
        self.updates = [{"message": self.message}]
        self.assertEqual(self.post("verify", **self.verify), {"state": "sent"})
        self.finish = dict(session=self.session, consent=True, code=self.code)

    def test_explicit_two_way_pair_once(self):
        self.assertEqual(self.post("status"), {"state": "new"})
        self.assertFalse(self.calls)
        self.send()
        self.assertEqual(self.calls, ["getMe", "getWebhookInfo", "getWebhookInfo", "getUpdates", "sendMessage"])
        self.assertFalse(self.vault.accounts)
        self.denied("denied", "verify", **self.verify)
        self.denied("denied", "finish", **(self.finish | {"consent": False}))
        self.assertEqual(self.post("finish", **self.finish), {"state": "paired"})
        self.assertEqual(self.vault.accounts, {"owner": dict(token=TOKEN, bot=BOT, chat=CHAT)})
        self.assertIsNone(self.setup.pending)
        self.assertEqual(self.post("status"), {"state": "paired"})
        self.denied("existing", "finish", **self.finish)
        self.denied("existing", "start", token=TOKEN, consent=True)
        self.assertEqual(len(self.calls), 5)

    def test_scope_and_explicit_consent_before_any_network(self):
        for change in ({"command": "GET"}, {"path": "/api/telegram-setup?data"},
                       {"client_address": ("192.168.0.1", 1)}, {"project": SimpleNamespace(id="b"*32)}):
            self.handler = handler()
            vars(self.handler).update(change)
            self.denied("denied", "start", token=TOKEN, consent=True)
        for header in ("Origin", "Host", "X-Forwarded-Host", "Sec-Fetch-Site"):
            self.handler = handler()
            self.handler.headers_received[header] = "untrusted.invalid"
            self.denied("denied", "start", token=TOKEN, consent=True)
        self.handler = handler()
        del self.handler.headers_received["Origin"]
        self.denied("denied", "status")
        self.handler = handler()
        self.handler.server.recovery = True
        self.denied("denied", "status")
        self.handler = handler()
        self.denied("denied", "start", consent=1, token=TOKEN)
        self.denied("denied", "start", consent=True, token=TOKEN, chat=CHAT)
        self.denied("token", "start", consent=True, token=TOKEN + "/sendMessage")
        self.denied("denied", "sendMessage", text="test")
        self.assertFalse(self.calls)

    def test_dedicated_bot_and_webhook_protection(self):
        self.bot["id"] += 1
        self.denied("token", "start", token=TOKEN, consent=True)
        self.bot["id"] = BOT
        self.webhook["url"] = "https://example.invalid"
        self.denied("conflict", "start", token=TOKEN, consent=True)
        self.webhook["url"] = ""
        self.start()
        self.webhook["url"] = "https://example.invalid"
        self.denied("conflict", "verify", **self.verify)
        self.assertFalse({"sendMessage", "getUpdates", "deleteWebhook"} & set(self.calls))

    def test_ignore_unrelated_updates_groups_forwards_bots_and_stale_chats(self):
        self.start()
        changes = [{"text": "/start"}, {"text": "ordinary text"}, {"date": 1}, {"forward_origin": {}},
                   {"chat": {"id": CHAT, "type": "group"}}, {"from": {"id": CHAT, "is_bot": True}},
                   {"from": {"id": CHAT + 1, "is_bot": False}}]
        self.updates = [{"message": self.message | change} for change in changes]
        self.updates.append({"edited_message": self.message})
        self.denied("pending", "verify", **self.verify)
        other = self.message | {"chat": {"id": 8, "type": "private"}, "from": {"id": 8, "is_bot": False}}
        self.updates += [{"message": other}, {"message": self.message}]
        self.denied("conflict", "verify", **self.verify)
        self.assertNotIn("sendMessage", self.calls)
        self.assertFalse(self.vault.accounts)

    def test_cancel_expiry_wrong_session_and_attempt_limit(self):
        self.start()
        self.denied("expired", "verify", **(self.verify | {"session": "other"}))
        self.post("cancel", session=self.session)
        self.denied("expired", "verify", **self.verify)
        self.send()
        self.setup.pending["until"] = 0
        self.denied("expired", "finish", **self.finish)
        self.send()
        wrong = self.finish | {"code": "00000000" if self.code != "00000000" else "11111111"}
        for _ in range(4):
            self.denied("code", "finish", **wrong)
        self.denied("expired", "finish", **wrong)
        self.denied("expired", "finish", **self.finish)
        self.assertFalse(self.vault.accounts)

    def test_lost_receipt_is_not_replayed(self):
        self.start()
        self.updates = [{"message": self.message}]
        def flaky(token, method, data):
            result = self.call(token, method, data)
            if method == "sendMessage":
                raise OSError("private request " + token)
            return result
        self.setup.call = flaky
        self.denied("unconfirmed", "verify", **self.verify)
        self.denied("expired", "verify", **self.verify)
        self.assertEqual(self.calls.count("sendMessage"), 1)
        self.assertFalse(self.vault.accounts)

    def test_existing_owner_added_between_read_and_file_lock(self):
        self.send()
        original = self.vault.edit
        @contextmanager
        def another_writer():
            with original() as record:
                record["accounts"]["owner"] = {"token": "already saved"}
                yield record
        self.vault.edit = another_writer
        self.denied("existing", "finish", **self.finish)
        self.assertEqual(self.vault.accounts["owner"]["token"], "already saved")

    @unittest.skipUnless(os.name == "nt", "Windows user vault")
    def test_disposable_dpapi_compatible_with_delivery_profile(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"LOCALAPPDATA": temp}):
            root = Path(temp).resolve() / "workspace"
            self.handler.server.workspaces.root = root
            self.setup.vault_factory = setup.owner_vault
            vault = setup.owner_vault(root)
            self.assertEqual(vault.purpose, "owner-telegram-delivery:v1")
            self.assertEqual(vault.path.name, "legacy.dpapi")
            self.assertFalse(vault.path.exists())
            self.send()
            self.assertFalse(vault.path.exists())
            self.post("finish", **self.finish)
            self.assertNotIn(TOKEN.encode(), vault.path.read_bytes())
            self.assertEqual(vault.read()["accounts"]["owner"], dict(bot=BOT, chat=CHAT, token=TOKEN))
            self.assertNotEqual(vault.path, setup.owner_vault(root.parent / "other").path)
            self.assertEqual(self.post("status"), {"state": "paired"})


if __name__ == "__main__":
    unittest.main()

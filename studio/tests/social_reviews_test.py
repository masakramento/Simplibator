"""Offline tests of the real monitor cursor and guarded publication queue."""

import copy
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import social_publishing_test as fixtures
import telegram_inbox_test as inbox
from project_core import WorkspaceError
from social_review_inbox import consume, database, dbpath
from social_review_telegram import send_document
from social_reviews import Reviews
from social_sources import source_file


class ReviewTests(unittest.TestCase):
    def setUp(self):
        sample = self.fx = fixtures.PublishingTests()
        sample.setUp()
        self.addCleanup(sample.doCleanups)
        self.scope = sample.project.id
        self.root = Path(sample.tmp.name) / "bot"
        self.root.mkdir()
        self.binding = dict(inbox.BINDING)
        self.vault = SimpleNamespace(root=self.root / "credentials",
                                     read=lambda: {"accounts":{"owner":self.binding}})
        self.dispatch = Mock(accounts=Mock(return_value=sample.accts))
        self.body = sample.body | {"language":"uk", "projectId":self.scope, "telegramReview":True}
        self.body["description"] = "One frozen caption"
        self.messages, self.calls, self.updates = [], [], []
        self.document = self.replace("social_reviews.send_document", return_value=self.message(51))
        self.replace("social_reviews.telegram", side_effect=self.api)
        self.replace("social_review_telegram.telegram", side_effect=self.api)
        self.replace("social_reviews.video_info", return_value=({"durationSeconds":7},True))
        self.replace("http.client.HTTPSConnection", side_effect=AssertionError("network disabled"))
        self.reviews = self.restart()
        self.monitor = inbox.relay.Inbox(self.root / "inbox", self.root)

    def replace(self, target, **kwargs):
        p = patch(target, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def restart(self):
        return Reviews(self.fx.ws, None, self.dispatch, lambda _: self.vault, self.fx.policy)

    def message(self, mid):
        return {"message_id":mid, "date":int(time.time()), "from":{"id":self.binding["bot"], "is_bot":True},
                "chat":{"type":"private", "id":self.binding["chat"]}}

    def api(self, token, method, data):
        self.assertEqual(token, self.binding["token"])
        self.calls.append(method)
        if method == "sendMessage":
            self.messages.append(data)
            return self.message(52) | {"reply_to_message":self.message(51)}
        if method == "getWebhookInfo":
            return {"url":""}
        if method == "getUpdates":
            self.assertNotIn("offset", data)
            self.assertIn("callback_query", data["allowed_updates"])
            return self.updates
        self.assertIn(method, ["answerCallbackQuery", "editMessageReplyMarkup"])
        return True

    def update(self, n=1, yes=True):
        buttons = self.messages[-1]["reply_markup"]["inline_keyboard"][0]
        return {"update_id":n,"callback_query":{"data":buttons[0 if yes else 1]["callback_data"],
                "id":f"callback-{n}", "from":{"id":self.binding["chat"],"is_bot":False},
                "message":self.message(52)}}

    def send(self):
        self.reviews.request(self.fx.service, self.body)
        self.assertEqual(self.state(), "waiting")
        self.assertEqual(self.fx.service.queue.history(), [])
        self.dispatch.watch.assert_not_called()
        self.assertEqual(self.document.call_args.args[1], fixtures.MP4)
        self.assertTrue(self.messages[-1]["protect_content"])
        self.assertIn(self.body["description"], self.messages[-1]["text"])
        self.assertIn(self.fx.project.name, self.messages[-1]["text"])
        self.assertIn(self.scope[:8], self.messages[-1]["text"])

    def state(self):
        return self.reviews.history(self.scope)[0]["status"]

    def test_four_accounts_monitor_restart_and_replay_do_not_enqueue_any_model(self):
        self.monitor.poll(self.binding, inbox.Reader())
        outlets = [fixtures.YOUTUBE, fixtures.TIKTOK,
                   dict(id="ig", provider="instagram", externalId="433", displayName="Reels target"),
                   dict(id="fb", provider="facebook", externalId="611", displayName="Page target")]
        self.fx.accts.list = lambda: outlets
        self.body["targets"] += [
            dict(account="ig", provider="instagram", externalId="433", visibility="account", shareToFeed=False),
            dict(account="fb", provider="facebook", externalId="611", visibility="public"),
            dict(account="second", provider="tiktok", externalId="creator-1", visibility="SELF_ONLY",
                 tiktok=dict(mode="direct", musicConsent=True, consent=True))]
        self.send()
        for account in outlets:
            self.assertIn(account["displayName"],self.messages[-1]["text"])
        self.assertIn("Погодити",self.messages[-1]["text"])
        first = self.update()
        forged = dict(first, update_id=2, message=inbox.update()["message"])
        reply = inbox.update(3, reply_to_message={"message_id":51}, text="Approve")
        result = self.monitor.poll(self.binding, inbox.Reader([first, forged, reply, self.update(4, False)]))
        self.assertEqual(result["pending_count"], 0)
        self.assertEqual(result["next_update_id"], 5)
        self.assertEqual(self.state(), "approved")
        self.assertEqual(self.fx.service.queue.history(), [])
        self.restart().tick()
        self.assertEqual(self.state(), "queued")
        self.assertNotIn("getUpdates", self.calls)
        self.assertEqual({r["provider"] for r in self.fx.service.queue.history()},
                         {"youtube","instagram","facebook","tiktok"})
        self.fx.service.queue.change(self.fx.service.queue.history()[0]["id"], "cancel")
        # Simulate a crash after the project commit but before the review state update.
        with database(self.root) as db:
            db.execute("UPDATE reviews SET state='approved'")
        self.restart().tick()
        self.monitor.poll(self.binding, inbox.Reader([first]))
        self.restart().tick()
        self.assertEqual(len(self.fx.service.queue.history()),4)
        self.assertEqual(self.fx.service.queue.history()[0]["status"],"canceled")
        self.assertEqual(self.fx.policy.call_count,3)
        self.assertEqual(len(self.messages),1)
        raw = dbpath(self.root).read_bytes()
        self.assertNotIn(first["callback_query"]["data"].encode(), raw)
        self.assertNotIn(self.binding["token"].encode(), raw)

    def test_dedicated_bot_rejection_is_final(self):
        self.send()
        self.updates = [self.update(1,False),self.update(2)]
        self.restart().tick()
        self.restart().tick()
        self.assertEqual(self.state(),"rejected")
        self.assertEqual(self.calls.count("getUpdates"),1)
        self.assertEqual(self.fx.service.queue.history(),[])

    def test_dedicated_bot_approval_and_idle_no_poll(self):
        self.reviews.tick()
        self.assertEqual(self.calls,[])
        self.send()
        self.updates=[self.update()]
        self.restart().tick()
        self.restart().tick()
        self.assertEqual(self.calls.count("getUpdates"),1)
        self.assertEqual(self.state(),"queued")
        self.dispatch.watch.assert_called_once()

    def test_forged_callbacks_wrong_owner_and_modified_snapshot(self):
        self.send()
        bad = []
        for field, change in (
                ("from",{"id":123,"is_bot":False}), ("from",{"id":self.binding["chat"],"is_bot":True}),
                ("message",self.message(54)), ("message",dict(self.message(52), date=0)),
                ("message",dict(self.message(52), chat=dict(type="group",id=self.binding["chat"]))),
                ("message",dict(self.message(52), **{"from":{"id":999,"is_bot":True}})),
                ("data","sr1:"+"a"*32), ("inline_message_id","forged")):
            item=self.update(len(bad)+1)
            item["callback_query"][field]=change
            bad.append(item)
        self.assertEqual(consume(self.root,self.binding,bad),[])
        self.assertEqual(self.state(),"waiting")
        consume(self.root,self.binding,[self.update(20)])
        with database(self.root) as db:
            db.execute("UPDATE reviews SET payload=replace(payload,'unlisted','public')")
        self.restart().tick()
        self.assertEqual(self.state(),"blocked")
        self.assertEqual(self.fx.service.queue.history(),[])

    def test_expiry_duplicate_cancel_and_project_isolation(self):
        self.send()
        with self.assertRaises(WorkspaceError):
            self.reviews.request(self.fx.service,self.body)
        self.document.assert_called_once()
        uid = self.reviews.history(self.scope)[0]["id"]
        other = self.fx.ws.create("Other","film")
        self.assertEqual(self.reviews.history(other.id),[])
        with self.assertRaises(WorkspaceError):
            self.reviews.cancel(other.id,uid)
        first = self.update()
        self.reviews.cancel(self.scope,uid)
        self.assertEqual(consume(self.root,self.binding,[first]),[])
        self.assertEqual(self.state(),"canceled")
        self.send()
        with patch("social_review_inbox.time.time",return_value=time.time()+90000):
            self.assertEqual(consume(self.root,self.binding,[self.update(2)]),[])
        self.assertEqual(self.state(),"expired")
        self.restart().tick()
        self.assertEqual(self.fx.service.queue.history(),[])

    def test_modified_file_or_account_is_blocked(self):
        self.send()
        consume(self.root,self.binding,[self.update()])
        self.fx.accts.list = lambda:[dict(fixtures.YOUTUBE,revision="another")]
        self.restart().tick()
        self.assertEqual(self.state(),"blocked")
        self.fx.accts.list = lambda:[fixtures.YOUTUBE]
        self.send()
        consume(self.root,self.binding,[self.update(2)])
        source_file(self.fx.store,self.fx.src["url"]).write_bytes(b"changed")
        self.restart().tick()
        self.assertEqual(self.state(),"blocked")
        self.assertEqual(self.fx.service.queue.history(),[])

    def test_no_consent_changed_scope_or_future_export(self):
        for body in (dict(self.body,telegramReview=False),dict(self.body,confirmed=False),
                     dict(self.body,projectId="legacy"),dict(self.body,source=self.fx.save_cut())):
            with self.assertRaises(WorkspaceError):
                self.reviews.request(self.fx.service,body)
        with self.assertRaises(WorkspaceError):
            self.fx.service.submit(self.body)
        self.document.assert_not_called()
        self.assertEqual(self.fx.service.queue.history(),[])

    def test_unverified_delivery_does_not_repeat_or_approve(self):
        self.document.return_value = dict(self.message(51),chat={"id":123,"type":"private"})
        with self.assertRaises(WorkspaceError):
            self.reviews.request(self.fx.service,self.body)
        self.assertEqual(self.state(),"uncertain")
        self.restart().tick()
        self.document.assert_called_once()
        self.assertEqual(self.messages,[])
        self.dispatch.watch.assert_not_called()

    def test_lost_bot_pairing_and_disconnected_monitor_fail_closed(self):
        (self.root/"outbox.sqlite3").touch()
        with self.assertRaises(WorkspaceError):
            self.reviews.request(self.fx.service,self.body)
        self.document.assert_not_called()
        self.monitor.poll(self.binding,inbox.Reader())
        self.send()
        consume(self.root,self.binding,[self.update()])
        self.binding=dict(self.binding,chat=123)
        self.restart().tick()
        self.assertEqual(self.state(),"blocked")
        self.dispatch.watch.assert_not_called()

    def test_direct_submit_cannot_consume_review_or_approve_via_text(self):
        self.send()
        with self.assertRaises(WorkspaceError):
            self.fx.service.submit(self.body)
        self.monitor.poll(self.binding, inbox.Reader([{"update_id":42, "message":{
            "message_id":53, "text":"Approve", "date":int(time.time()), "reply_to_message":self.message(52),
            "from":{"id":self.binding["chat"],"is_bot":False},
            "chat":{"id":self.binding["chat"],"type":"private"}}}]))
        self.assertEqual(self.state(),"waiting")
        self.assertEqual(self.fx.service.queue.history(),[])
        self.dispatch.watch.assert_not_called()

    def test_repair_during_preview_keeps_the_video_local(self):
        original = self.binding.copy()
        changed = original | {"chat": original["chat"] + 1}
        self.vault.read = Mock(side_effect=[{"accounts":{"owner":b}} for b in (original,changed)])
        with self.assertRaises(WorkspaceError):
            self.reviews.request(self.fx.service,self.body)
        self.document.assert_not_called()
        self.assertEqual(self.state(),"blocked")
        self.assertEqual(self.fx.service.queue.history(),[])

    def test_document_uses_fixed_tls_host_and_checks_file_size(self):
        f = fixtures.MP4
        with patch("social_review_telegram.http.client.HTTPSConnection") as factory:
            client = factory.return_value
            reply = client.getresponse.return_value
            reply.status = 200
            doc = self.message(51) | {"document":{"file_size":len(f),"file_id":"id"}}
            reply.read.return_value = json.dumps({"ok":True,"result":doc}).encode()
            self.assertEqual(send_document(self.binding,f,".mp4","preview"),doc)
            self.assertEqual(factory.call_args.args[0],"api.telegram.org")
            self.assertIn(f,client.request.call_args.args[2])
            with self.assertRaises(ValueError):
                send_document(self.binding,f+b"x",".mp4","preview")

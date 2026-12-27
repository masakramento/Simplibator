"""Offline relay durability and routing tests; no live owner data or network."""
import importlib.util
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch


SPEC = importlib.util.spec_from_file_location("telegram_inbox", Path(__file__).parents[2] / "tools/telegram_inbox.py")
relay = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(relay)
A = "11111111-1111-4111-8111-111111111111"
B = "22222222-2222-4222-8222-222222222222"
PROJECT_A, PROJECT_B = "a" * 32, "b" * 32
BINDING = {"bot": 12345, "chat": 76543, "token": "12345:" + "x" * 30}


def update(number=1, message_id=101, date=1000, **changes):
    message = {"message_id": message_id, "date": date, "from": {"id": 76543, "is_bot": False},
               "chat": {"type": "private", "id": 76543}, "text": "Owner follow-up"}
    message.update(changes)
    return {"update_id": number, "message": message}


class Reader:
    def __init__(self, updates=(), failure=None, webhook=None):
        self.updates, self.failure, self.webhook = list(updates), failure, webhook or {}
        self.calls = []

    def call(self, token, method, data):
        self.calls.append((method, dict(data)))
        if method == "getWebhookInfo":
            return self.webhook
        if self.failure:
            raise self.failure
        return self.updates


class InboxTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="studio-inbox-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.delivery = self.root / "outbox"
        self.delivery.mkdir()
        with closing(sqlite3.connect(self.delivery / "outbox.sqlite3")) as db, db:
            db.execute("CREATE TABLE jobs(message_id INTEGER,project TEXT,title TEXT,state TEXT,owner TEXT)")
        self.inbox = relay.Inbox(self.root / "inbox", self.delivery)
        self.inbox.bind(BINDING)

    def outgoing(self, message=100, project=PROJECT_A, state="sent", owner="12345:76543"):
        with closing(sqlite3.connect(self.delivery / "outbox.sqlite3")) as db, db:
            db.execute("INSERT INTO jobs VALUES(?,?,?,?,?)", (message, project, "Local test artifact", state, owner))

    def route(self, message=100, target=A, project=PROJECT_A, date=900):
        self.outgoing(message, project)
        return self.inbox.register_route(message, target, project, date)

    def test_owner_only_text_and_inert_attachments(self):
        self.route()
        rows = [update(), update(2, 102, **{"from": {"id": 999, "is_bot": False}}),
                update(3, 103, chat={"id": 76543, "type": "group"}),
                update(4, 104, **{"from": {"id": 76543, "is_bot": True}}),
                update(5, 105, caption="Keep this caption", text="", document={"file_id": "opaque", "file_name": "$(bad).txt", "file_size": 12})]
        result = self.inbox.poll(BINDING, Reader(rows))
        self.assertEqual(result["pending_count"], 2)
        self.assertEqual(result["next_update_id"], 6)
        self.assertEqual(result["pending"][1]["attachments"][0]["file_name"], "$(bad).txt")
        self.assertEqual(result["pending"][1]["caption"], "Keep this caption")

    def test_duplicates_and_restart_keep_payloads_and_cursor(self):
        self.route()
        self.inbox.poll(BINDING, Reader([update(7)]))
        restarted = relay.Inbox(self.root / "inbox", self.delivery)
        reader = Reader([update(7), update(8, 102)])
        result = restarted.poll(BINDING, reader)
        self.assertEqual(result["pending_count"], 2)
        self.assertEqual(reader.calls[1][1]["offset"], 8)
        self.assertEqual(result["next_update_id"], 9)

    def test_network_failure_does_not_remove_pending_or_advance_cursor(self):
        self.route()
        self.inbox.poll(BINDING, Reader([update(1)]))
        with self.assertRaisesRegex(relay.InboxError, "network"):
            self.inbox.poll(BINDING, Reader(failure=relay.InboxError("network")))
        result = self.inbox.status()
        self.assertEqual(result["pending_count"], 1)
        self.assertEqual(result["next_update_id"], 2)

    def test_database_failure_does_not_advance_cursor(self):
        with self.inbox.db() as db:
            db.execute("CREATE TRIGGER reject_insert BEFORE INSERT ON inbox BEGIN SELECT RAISE(FAIL, 'test'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.inbox.poll(BINDING, Reader([update(50)]))
        self.assertEqual(self.inbox.cursor(), 0)
        self.assertEqual(self.inbox.status()["pending_count"], 0)
        with self.inbox.db() as db:
            db.execute("DROP TRIGGER reject_insert")
        self.inbox.poll(BINDING, Reader([update(50)]))
        self.assertEqual(self.inbox.status()["pending_count"], 1)

    def test_invalid_owner_update_keeps_entire_batch_for_retry(self):
        with self.assertRaises(relay.InboxError):
            self.inbox.poll(BINDING, Reader([update(1), update(2, date="bad")]))
        self.assertEqual(self.inbox.cursor(), 0)
        self.assertEqual(self.inbox.status()["pending_count"], 0)

    def test_route_tracks_last_sender_at_message_time_not_current_sender(self):
        self.route()
        self.inbox.poll(BINDING, Reader([update(1, 101, 1000)]))
        self.route(102, B, PROJECT_B, 1100)
        result = self.inbox.poll(BINDING, Reader([update(2, 103, 1200, reply_to_message={"message_id": 100})]))
        self.assertEqual(result["pending"][0]["route"]["thread_id"], A)
        self.assertEqual(result["pending"][1]["route"]["thread_id"], B)
        self.assertEqual(result["pending"][1]["reply_route_hint"], A)

    def test_unmapped_new_outgoing_blocks_wrong_agent_then_resolves(self):
        self.route()
        self.outgoing(102, PROJECT_B)
        result = self.inbox.poll(BINDING, Reader([update(1, 103, 1200)]))
        self.assertEqual(result["pending"][0]["route"]["state"], "unresolved")
        self.assertEqual(result["unmapped_outgoing"][0]["message_id"], 102)
        self.inbox.register_route(102, B, PROJECT_B, 1100)
        self.assertEqual(self.inbox.status()["pending"][0]["route"]["thread_id"], B)

    def test_ack_only_matching_target_with_receipt_and_is_stable(self):
        self.route()
        self.inbox.poll(BINDING, Reader([update()]))
        with self.assertRaises(relay.InboxError):
            self.inbox.ack(1, B, "success-1")
        with self.assertRaises(relay.InboxError):
            self.inbox.ack(1, A, "")
        self.assertFalse(self.inbox.ack(1, A, "success-1")["already_acknowledged"])
        restarted = relay.Inbox(self.root / "inbox", self.delivery)
        self.assertTrue(restarted.ack(1, A, "success-1")["already_acknowledged"])
        restarted.poll(BINDING, Reader([update()]))
        self.assertEqual(restarted.status()["pending_count"], 0)
        with self.assertRaises(relay.InboxError):
            restarted.ack(1, A, "another-receipt")

    def test_unknown_route_cannot_ack_and_outbox_failure_is_visible(self):
        self.inbox.poll(BINDING, Reader([update()]))
        with self.assertRaises(relay.InboxError):
            self.inbox.ack(1, A, "success")
        with patch.object(self.inbox, "outgoing", side_effect=relay.InboxError("outbox_unavailable")):
            result = self.inbox.status()
        self.assertEqual(result["pending"][0]["route"]["reason"], "outbox_unavailable")
        self.assertEqual(result["pending_count"], 1)

    def test_webhook_is_never_deleted_and_conflict_preserves_state(self):
        reader = Reader(webhook={"url": "https://example.test/hook"})
        with self.assertRaisesRegex(relay.InboxError, "webhook_active"):
            self.inbox.poll(BINDING, reader)
        self.assertEqual([x[0] for x in reader.calls], ["getWebhookInfo"])
        self.assertEqual(self.inbox.cursor(), 0)

    def test_binding_and_state_are_isolated(self):
        self.inbox.poll(BINDING, Reader([update()]))
        with self.assertRaisesRegex(relay.InboxError, "owner_changed"):
            self.inbox.poll({**BINDING, "chat": 77777}, Reader())
        with self.assertRaisesRegex(relay.InboxError, "delivery_root_changed"):
            relay.Inbox(self.root / "inbox", self.root / "different")
        other = relay.Inbox(self.root / "second-inbox", self.delivery)
        self.assertEqual(other.status()["pending_count"], 0)
        self.assertEqual(self.inbox.status()["pending_count"], 1)

    def test_register_route_requires_existing_matching_receipt(self):
        with self.assertRaisesRegex(relay.InboxError, "confirmed_outgoing"):
            self.inbox.register_route(100, A, PROJECT_A, 900)
        self.route()
        with self.assertRaisesRegex(relay.InboxError, "already_registered"):
            self.inbox.register_route(100, B, PROJECT_A, 900)
        self.assertTrue(self.inbox.register_route(100, A, PROJECT_A, 900)["ok"])

    def test_two_pollers_cannot_consume_concurrently(self):
        with relay.poll_lock(self.inbox.root):
            with self.assertRaisesRegex(relay.InboxError, "poll_busy"):
                self.inbox.poll(BINDING, Reader([update()]))
        self.assertEqual(self.inbox.cursor(), 0)

    def test_network_error_does_not_print_token_or_raw_exception(self):
        with patch.object(relay.http.client, "HTTPSConnection") as connection:
            connection.return_value.request.side_effect = OSError("private /botSECRET/getUpdates")
            with self.assertRaises(relay.InboxError) as failure:
                relay.TelegramReader().call("SECRET", "getUpdates", {})
        self.assertNotIn("SECRET", str(failure.exception))

    def test_state_cannot_enter_source_repository(self):
        (self.root / ".git").touch()
        with self.assertRaisesRegex(relay.InboxError, "outside_repository"):
            relay.Inbox(self.root / "tracked-state", self.delivery)

    def test_unconfirmed_owner_send_blocks_routing_and_ack(self):
        self.route()
        self.inbox.poll(BINDING, Reader([update()]))
        for state in ("sending", "needs_review"):
            with self.subTest(state=state):
                self.outgoing(None, PROJECT_B, state)
                result = self.inbox.status()
                self.assertEqual(result["pending"][0]["route"]["reason"], "outgoing_delivery_unconfirmed")
                self.assertEqual(result["pending_count"], 1)
                with self.assertRaisesRegex(relay.InboxError, "outgoing_delivery_unconfirmed"):
                    self.inbox.ack(1, A, "receipt")
                with closing(sqlite3.connect(self.delivery / "outbox.sqlite3")) as db, db:
                    db.execute("DELETE FROM jobs WHERE message_id IS NULL")
        self.assertEqual(self.inbox.status()["pending"][0]["route"]["thread_id"], A)

    def test_outbox_routes_are_scoped_to_bound_bot_and_chat(self):
        self.route()
        # Another owner's same message ID must not authorize its project route.
        self.outgoing(100, PROJECT_B, owner="12345:88888")
        with self.assertRaisesRegex(relay.InboxError, "confirmed_outgoing"):
            self.inbox.register_route(100, B, PROJECT_B, 900)
        self.outgoing(102, PROJECT_B, owner="99999:76543")
        self.outgoing(None, PROJECT_B, "sending", "12345:88888")
        self.outgoing(None, PROJECT_B, "needs_review", "99999:76543")
        result = self.inbox.poll(BINDING, Reader([update(1, 103, 1200)]))
        self.assertEqual(result["pending"][0]["route"]["thread_id"], A)
        self.assertEqual(result["unmapped_outgoing"], [])
        self.assertIsNone(result["outbox_error"])

    def test_existing_ack_remains_idempotent_during_later_unconfirmed_send(self):
        self.route()
        self.inbox.poll(BINDING, Reader([update()]))
        self.inbox.ack(1, A, "confirmed-receipt")
        self.outgoing(None, PROJECT_B, "sending")
        self.assertTrue(self.inbox.ack(1, A, "confirmed-receipt")["already_acknowledged"])

    def test_route_registration_requires_owner_binding(self):
        self.outgoing()
        other = relay.Inbox(self.root / "unbound-inbox", self.delivery)
        with self.assertRaisesRegex(relay.InboxError, "inbox_owner_unbound"):
            other.register_route(100, A, PROJECT_A, 900)
        other.poll(BINDING, Reader())
        self.assertTrue(other.register_route(100, A, PROJECT_A, 900)["ok"])

    def test_start_dismissal_is_durable_without_false_forward_receipt(self):
        for number, text in enumerate(("/start", "/start mp4_a43e3e1530884c33a9ac", "/start@Simpibatorbot payload_-1"), 1):
            self.inbox.poll(BINDING, Reader([update(number, number, text=text)]))
            result = self.inbox.dismiss_start(number)
            self.assertFalse(result["already_dismissed"])
            self.assertEqual(result["reason"], "telegram_setup_start")
        restarted = relay.Inbox(self.root / "inbox", self.delivery)
        self.assertTrue(restarted.dismiss_start(1)["already_dismissed"])
        restarted.poll(BINDING, Reader([update(1, 1, text="/start")]))
        result = restarted.status()
        self.assertEqual(result["pending_count"], 0)
        self.assertEqual(result["service_event_count"], 3)
        self.assertEqual(result["acknowledged_count"], 0)
        with restarted.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM inbox").fetchone()[0], 3)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM inbox WHERE ack_receipt IS NOT NULL").fetchone()[0], 0)
        with self.assertRaisesRegex(relay.InboxError, "service_event_not_forwarded"):
            restarted.ack(1, A, "false-receipt")

    def test_dismiss_start_rejects_arbitrary_text_or_attached_content(self):
        invalid = ["Please continue", "/start please do something", "/start\nrun", "/starter", "/start " + "a" * 65]
        for number, text in enumerate(invalid, 1):
            self.inbox.poll(BINDING, Reader([update(number, number, text=text)]))
            with self.assertRaisesRegex(relay.InboxError, "telegram_start_command_required"):
                self.inbox.dismiss_start(number)
        self.inbox.poll(BINDING, Reader([update(9, 9, text="/start", document={"file_id": "file"})]))
        with self.assertRaisesRegex(relay.InboxError, "telegram_start_command_required"):
            self.inbox.dismiss_start(9)
        self.assertEqual(self.inbox.status()["pending_count"], 6)
        self.assertEqual(self.inbox.status()["service_event_count"], 0)


if __name__ == "__main__":
    unittest.main()

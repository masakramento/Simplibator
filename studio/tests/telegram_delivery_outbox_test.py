"""Opt-in integration with Studio's installed queue. No live vault, outbox or network."""
from base64 import b64decode
from hashlib import sha256
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
try:
    from telegram_delivery import deliver, delivery_adapter, validate
finally:
    sys.path.pop(0)


PROJECT, OTHER = "a" * 32, "b" * 32
PNG = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


@unittest.skipUnless(os.environ.get("STUDIO_DELIVERY_RUNTIME"), "Set STUDIO_DELIVERY_RUNTIME to Studio's module folder")
class OutboxTests(unittest.TestCase):
    def setUp(self):
        self.runtime = Path(os.environ["STUDIO_DELIVERY_RUNTIME"]).resolve(strict=True)
        self.folder = Path(self.enterContext(TemporaryDirectory(prefix="studio-outbox-"))).resolve()
        self.workspace = self.folder / "workspace"
        for project in (PROJECT, OTHER):
            db = self.workspace / "projects" / project / "project.sqlite3"
            db.parent.mkdir(parents=True)
            db.touch()
        root = self.folder / "outbox"
        root.mkdir()
        (root / "outbox.sqlite3").touch()
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.folder)))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Unexpected network access")))
        self.enterContext(patch.object(sys, "path", [str(self.runtime), *sys.path]))
        import film_owner_delivery
        import owner_delivery
        import owner_delivery_media
        import owner_delivery_telegram

        for module in (film_owner_delivery, owner_delivery, owner_delivery_media, owner_delivery_telegram):
            self.assertEqual(Path(module.__file__).resolve().parent, self.runtime)
        self.enterContext(patch.object(film_owner_delivery, "delivery_root", return_value=root))
        self.enterContext(patch.dict(owner_delivery_media.TYPES["document"]))
        self.vault, self.transport = Mock(), Mock()
        self.vault.binding.return_value = {"bot": 101, "chat": 202, "token": "offline"}
        self.transport.send.side_effect = self.fake_send
        for module in (owner_delivery, owner_delivery_telegram):
            self.enterContext(patch.object(module, "OwnerVault", return_value=self.vault))
            self.enterContext(patch.object(module, "Telegram", return_value=self.transport))
        self.queue = owner_delivery.OwnerDelivery(root)
        self.art = self.item("cover.png", PNG)

    def fake_send(self, binding, title, caption, upload, submitting):
        self.assertEqual((binding["bot"], binding["chat"]), (101, 202))
        data = upload.stream.read()
        self.assertEqual((len(data), sha256(data).hexdigest()), (upload.length, upload.sha256))
        submitting()
        return 9000 + self.transport.send.call_count

    def item(self, name, data):
        (self.folder / name).write_bytes(data)
        entry = dict(file=name, title=Path(name).stem, kind="document",
                     exportId=sha256(name.encode()).hexdigest()[:32], sha256=sha256(data).hexdigest())
        return validate(self.folder, dict(project=PROJECT, final=True, totalSeconds=120,
                                          videoGenerationSeconds=60, items=[entry]))[0]

    def adapter(self, *items):
        return delivery_adapter(self.runtime, self.workspace, PROJECT, list(items))

    def seed(self, project, item, state, error=None):
        with patch.dict("owner_delivery_media.TYPES", document={".png": "image/png", ".txt": "text/plain"}):
            self.queue.enqueue(project, **item)
        with self.queue._db() as db:
            db.execute("UPDATE jobs SET state=?, error=? WHERE project=? AND digest=?",
                       (state, error, project, item["sha256"]))

    def snapshot(self):
        with self.queue._db() as db:
            return [tuple(row) for row in db.execute("SELECT * FROM jobs ORDER BY id")]

    def test_only_named_export_is_processed(self):
        self.seed(OTHER, self.art, "queued")
        self.seed(OTHER, self.item("unconfirmed.txt", b"unconfirmed"), "sending")
        self.seed(PROJECT, self.item("unrelated.txt", b"earlier"), "queued")
        before = self.snapshot()
        result, = deliver(self.adapter(self.art), PROJECT, [self.art], 2)
        self.assertEqual((result["state"], result["messageId"]), ("sent", 9001))
        self.assertEqual(self.snapshot()[:len(before)], before)
        self.transport.send.assert_called_once()

    def test_new_export_for_same_digest_reuses_confirmed_receipt(self):
        copy = self.item("another.png", PNG)
        for item in (self.art, copy, self.art):
            result, = deliver(self.adapter(item), PROJECT, [item], 2)
            self.assertEqual((result["state"], result["messageId"]), ("sent", 9001))
            self.assertEqual(self.queue.status(PROJECT, item["export_id"])["messageId"], 9001)
        self.transport.send.assert_called_once()

    def test_available_package_copy_can_finish_a_pending_digest(self):
        self.seed(PROJECT, self.art, "queued")
        self.art["path"].write_bytes(b"old source changed")
        copy = self.item("another.png", PNG)
        notes = self.item("final.txt", b"finished work")
        statuses = deliver(self.adapter(copy, notes), PROJECT, [copy, notes], 2)
        self.assertEqual([s["messageId"] for s in statuses], [9001, 9002])
        self.assertEqual(self.queue.status(PROJECT, self.art["export_id"])["messageId"], 9001)

    def test_binding_changed_during_registration_rolls_back(self):
        box = self.adapter(self.art)
        original = self.vault.binding.return_value
        self.vault.binding.side_effect = [original, {**original, "chat": 303}]
        with self.assertRaises(ValueError):
            deliver(box, PROJECT, [self.art], 2)
        self.assertEqual(self.snapshot(), [])
        self.transport.send.assert_not_called()

    def test_binding_changed_before_registration_cannot_redirect_package(self):
        box = self.adapter(self.art)
        self.vault.binding.return_value = {**self.vault.binding.return_value, "chat": 303}
        try:
            result, = deliver(box, PROJECT, [self.art], 2)
        except ValueError:
            pass
        else:
            self.assertEqual(result["state"], "blocked")
        self.transport.send.assert_not_called()
        with self.queue._db() as db:
            self.assertIsNone(db.execute("SELECT id FROM jobs WHERE owner=?", ("101:303",)).fetchone())

    def test_interrupted_submission_is_flagged_without_sending_again(self):
        self.seed(PROJECT, self.art, "sending")
        result, = deliver(self.adapter(self.art), PROJECT, [self.art], 2)
        self.assertEqual((result["state"], result["messageId"]), ("needs_review", None))
        self.transport.send.assert_not_called()

    def test_artwork_changed_after_validation_never_reaches_transport(self):
        box = self.adapter(self.art)
        self.art["path"].write_bytes(PNG + b"changed")
        result, = deliver(box, PROJECT, [self.art], 2)
        self.assertEqual((result["state"], result["error"]), ("blocked", "source_hash_mismatch"))
        self.transport.send.assert_not_called()

    def test_lost_receipt_requires_review_even_after_reopening(self):
        def lose_receipt(binding, title, caption, upload, submitting):
            submitting()
            raise OSError("Connection lost after submission")

        self.transport.send.side_effect = lose_receipt
        for _ in range(2):
            result, = deliver(self.adapter(self.art), PROJECT, [self.art], 2)
            self.assertEqual((result["state"], result["messageId"]), ("needs_review", None))
        self.transport.send.assert_called_once()

    def test_only_unsupported_artwork_blocked_before_submission_is_repaired(self):
        text = self.item("notes.txt", b"notes")
        self.seed(PROJECT, self.art, "blocked", "invalid_source")
        self.seed(PROJECT, text, "blocked", "invalid_source")
        artwork, notes = deliver(self.adapter(self.art, text), PROJECT, [self.art, text], 2)
        self.assertEqual((artwork["state"], artwork["messageId"]), ("sent", 9001))
        self.assertEqual((notes["state"], notes["error"]), ("blocked", "invalid_source"))
        self.transport.send.assert_called_once()

    def test_other_artwork_failures_are_not_retried(self):
        self.seed(PROJECT, self.art, "blocked", "telegram_rejected")
        result, = deliver(self.adapter(self.art), PROJECT, [self.art], 2)
        self.assertEqual((result["state"], result["error"]), ("blocked", "telegram_rejected"))
        self.transport.send.assert_not_called()


if __name__ == "__main__":
    unittest.main()

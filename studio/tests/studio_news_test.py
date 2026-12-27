"""Deterministic daily checks with no real workspace, feed, messaging or model access."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import json
from pathlib import Path
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import studio_news as news
from project_core import WorkspaceError


TODAY = date(2026, 12, 23)
OWNER = {"bot": 1234567, "chat": 78234567, "token": "1234567:" + "synthetic" * 4}
COMFY = "https://blog.comfy.org/p/video-workflow"
BLENDER = "https://code.blender.org/2026/12/animation-rigging/"
UNREAL = "https://forums.unrealengine.com/t/unreal-engine-gpu/12345"


def entry(source, title, url, days=0, summary=""):
    return dict(source=source, title=title, url=url, date=(TODAY - timedelta(days=days)).isoformat(), summary=summary)


def response(chat=None, message=101):
    return {"chat": {"type": "private", "id": chat or OWNER["chat"]}, "message_id": message}


class NewsTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.temp).resolve()
        self.path = self.root / news.DATABASE
        for method in ("socket.create_connection", "subprocess.Popen", "studio_news_sources._download"):
            self.enterContext(patch(method, side_effect=AssertionError("external operation forbidden")))
        self.clock = self.enterContext(patch("studio_news._today", return_value=TODAY))
        vault = self.enterContext(patch("telegram_setup.owner_vault"))
        self.accounts = {"owner": dict(OWNER)}
        vault.return_value.read.return_value = {"accounts": self.accounts}
        self.sender = self.enterContext(patch("telegram_setup.telegram", return_value=response()))
        self.profile = self.enterContext(patch("workstation_profile.profile", return_value={
            "hardware": {"cpuThreads": 123, "gpu": "privategpu", "vramBytes": 987654321},
            "tier": "light", "tools": [{"id": name, "present": True} for name in ("comfyui","blender","unreal")],
            "models": [{"id": "secret-model", "present": True}], "settings": {}}))
        self.articles = [entry("ComfyUI", "Video transitions", COMFY, 1),
                         entry("Blender", "Rigging preview", BLENDER, 2),
                         entry("Unreal Engine", "Unreal Engine changes", UNREAL, 0, "GPU memory improvements")]
        self.feed = self.enterContext(patch("studio_news_sources.fetch_news", return_value=(self.articles, [])))

    def handle(self, action="status", **args):
        return news.handle(self.root, {"projectId": "legacy", "action": action, **args})

    def test_explicit_opt_in_and_scope(self):
        self.assertFalse(self.handle()["enabled"])
        self.assertEqual(news.tick(self.root)["state"], "off")
        self.assertFalse(self.path.exists())
        for data in ({"projectId":"another","action":"status"}, {"projectId":"legacy","action":"enable"},
                     {"projectId":"legacy","action":"enable","locale":"ua"},
                     {"projectId":"legacy","action":"enable","locale":"en","chat":123},
                     {"projectId":"legacy","action":"tick"}):
            with self.assertRaises(WorkspaceError):
                news.handle(self.root, data)
        self.accounts.clear()
        status = self.handle("enable", locale="uk")
        self.assertEqual(status["state"], "unpaired")
        self.assertFalse(status["enabled"] or status["paired"])
        self.assertFalse(self.path.exists())
        self.feed.assert_not_called()
        self.sender.assert_not_called()

    def test_preview_selects_safe_recent_topics_only_and_never_reserves_a_date(self):
        for url in (COMFY+"?secret=1", "https://example.invalid/x", "http://blog.comfy.org/p/test",
                    COMFY+"#token", BLENDER):
            self.articles.insert(0, entry("ComfyUI", "unsafe", url))
        self.articles[:0] = [entry("ComfyUI", "Spoof https://other.invalid", COMFY),
                             entry("Blender", "hidden @fake", BLENDER),
                             entry("Unreal Engine", "future", UNREAL, -1),
                             entry("Blender", "old", BLENDER, 31),
                             entry("unknown", "bad", COMFY)]
        result = self.handle("preview", locale="uk")
        self.assertEqual(result["state"], "preview")
        text = result["text"]
        self.assertLess(len(text), 3000)
        self.assertEqual(text.count("https://"), 3)
        for word in (COMFY, BLENDER, UNREAL, "Ідея для Studio", "плечі", "часу рендеру", "останній кадр"):
            self.assertIn(word, text)
        for word in ("unsafe", "other.invalid", "fake", "future", "unknown", "secret-model", "privategpu",
                     "987654321", OWNER["token"], str(OWNER["chat"]), self.temp):
            self.assertNotIn(word, json.dumps(result, ensure_ascii=False))
        self.assertFalse(self.path.exists())
        self.feed.assert_called_once_with()
        self.sender.assert_not_called()

    def test_profile_selects_advice_and_language_without_external_parameters(self):
        self.feed.return_value = [], []
        light = self.handle("preview", locale="en")["text"]
        self.assertIn("Solid", light)
        self.profile.return_value.update(tier="high", settings={"video":"hybrid"})
        high = self.handle("preview", locale="en")["text"]
        self.assertIn("LTX", high)
        self.assertIn("side by side", high)
        self.assertNotIn("Solid", high)
        self.assertTrue(all(not call.args and not call.kwargs for call in self.feed.call_args_list))

    def test_feature_tracks_headline_before_summary_and_never_uses_untrusted_text_as_commands(self):
        for title, summary, word in (("New audio tools", "GPU memory", "beat"),
                                     ("Better integration", "animation", "textures"),
                                     ("Camera animation", "audio", "loop"),
                                     ("What's new", "Shaders and lighting", "material")):
            self.feed.return_value = [entry("Blender", title, BLENDER, 0, summary + " @private")], []
            text = self.handle("preview", locale="en")["text"]
            self.assertIn(word, text.split("Studio feature idea · Blender")[-1])
            self.assertNotIn("@private", text)
        self.sender.assert_not_called()

    def test_send_once_and_archive_with_no_automatic_model_or_link_preview(self):
        status = self.handle("enable", locale="en")
        self.assertEqual(status["state"], "ready")
        self.feed.assert_not_called()
        preview = self.handle("preview", locale="uk")
        self.assertIsNone(preview["lastDate"])
        self.assertEqual(preview["history"], [])
        self.sender.assert_not_called()
        result = news.tick(self.root)
        self.assertEqual((result["state"], result["locale"], result["lastDate"]), ("sent", "en", TODAY.isoformat()))
        self.sender.assert_called_once_with(OWNER["token"], "sendMessage", {
            "chat_id": OWNER["chat"], "text": result["text"], "link_preview_options": {"is_disabled":True}})
        self.assertEqual(result["history"], [{"date": TODAY.isoformat(), "text": result["text"]}])
        for private in (OWNER["token"], str(OWNER["chat"]), "secret-model", "privategpu"):
            self.assertNotIn(private.encode(), self.path.read_bytes())
        self.handle("disable")
        self.handle("enable", locale="uk")
        self.assertEqual(news.tick(self.root)["state"], "sent")
        self.assertEqual(self.sender.call_count, 1)
        self.assertEqual(self.feed.call_count, 2)
        self.clock.return_value += timedelta(days=1)
        second = news.tick(self.root)
        self.assertEqual(self.sender.call_count, 2)
        self.assertNotIn(COMFY, second["text"])
        self.assertIn("Огляд", second["text"])
        self.assertEqual(len(second["history"]), 2)
        self.clock.return_value += timedelta(days=6)
        self.assertEqual(self.handle()["history"], [second["history"][0]])

    def test_missing_receipt_and_crash_do_not_retry_after_reopening_database(self):
        self.handle("enable", locale="uk")
        for issue in (OSError("private"), response(chat=123), response(message=0), {"chat":{"id":1}}):
            if isinstance(issue, Exception):
                self.sender.side_effect = issue
            else:
                self.sender.side_effect = None
                self.sender.return_value = issue
            before = self.sender.call_count
            self.assertEqual(news.tick(self.root)["state"], "uncertain")
            self.assertEqual(news.tick(self.root)["history"], [])
            self.assertEqual(self.sender.call_count, before + 1)
            self.clock.return_value += timedelta(days=1)
        self.sender.side_effect = SystemExit
        with self.assertRaises(SystemExit):
            news.tick(self.root)
        self.sender.reset_mock()
        self.assertEqual(news.tick(self.root)["state"], "uncertain")
        self.sender.assert_not_called()

    def test_failed_checks_do_not_repeat_and_a_partial_engine_still_counts(self):
        self.handle("enable", locale="uk")
        self.feed.side_effect = OSError("private")
        for _ in range(3):
            status = news.tick(self.root)
            self.assertEqual(status["state"], "unavailable")
            self.assertEqual(status["failed"], list(news.SOURCES))
        self.feed.assert_called_once_with()
        self.sender.assert_not_called()
        self.clock.return_value += timedelta(days=1)
        self.feed.side_effect = None
        self.feed.return_value = self.articles[:1], list(news.SOURCES) + ["untrusted"]
        result = news.tick(self.root)
        self.assertEqual(result["state"], "sent")
        self.assertEqual(result["failed"], ["Blender", "Unreal Engine"])
        self.assertNotIn("untrusted", result["text"])

    def test_parallel_schedulers_share_one_reservation(self):
        self.handle("enable", locale="uk")
        entered, release = Event(), Event()

        def feed():
            entered.set()
            release.wait(5)
            return self.articles, []

        self.feed.side_effect = feed
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(news.tick, self.root)
            try:
                self.assertTrue(entered.wait(2))
                pool.submit(news.tick, self.root).result(2)
            finally:
                release.set()
            self.assertEqual(first.result(2)["state"], "sent")
        self.feed.assert_called_once_with()
        self.sender.assert_called_once()

    def test_disable_while_checks_run_and_changed_recipient_block_delivery(self):
        self.handle("enable", locale="uk")

        def cancel():
            self.handle("disable")
            return self.articles, []

        self.feed.side_effect = cancel
        self.assertEqual(news.tick(self.root)["state"], "off")
        self.sender.assert_not_called()
        self.clock.return_value += timedelta(days=1)
        self.handle("enable", locale="uk")
        self.accounts["owner"]["chat"] += 1
        status = news.tick(self.root)
        self.assertEqual(status["state"], "unpaired")
        self.assertFalse(status["enabled"])
        self.assertEqual(status["history"], [])
        self.assertEqual(status["text"], "")
        self.sender.assert_not_called()
        self.feed.assert_called_once()

    def test_unavailable_store_cannot_authorize_sending(self):
        self.path.write_bytes(b"not a database")
        with self.assertRaises(WorkspaceError):
            news.tick(self.root)
        self.sender.assert_not_called()
        self.feed.assert_not_called()

    def test_recovery_workspace_and_pair_change_during_fetch(self):
        self.handle("enable", locale="en")

        def rebind():
            self.accounts["owner"]["chat"] += 1
            return self.articles, []

        self.feed.side_effect = rebind
        self.assertEqual(news.tick(self.root)["state"], "unpaired")
        (self.root / "recovery.json").write_text("{}")
        with self.assertRaises(WorkspaceError):
            self.handle("enable", locale="en")
        with self.assertRaises(WorkspaceError):
            news.tick(self.root)
        self.feed.assert_called_once()
        self.sender.assert_not_called()


if __name__ == "__main__":
    unittest.main()

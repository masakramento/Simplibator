"""Offline local monitoring tests using real disposable SQLite stores."""
import json
from pathlib import Path
import sqlite3
import sys
import unittest
from unittest.mock import Mock, patch
from contextlib import closing

sys.path.insert(0, str(Path(__file__).parent))
from telegram_inbox_test import InboxTests as Fixtures, BINDING, update, PROJECT_A, PROJECT_B, A, B
del sys.path[0]
sys.path.insert(0, str(Path(__file__).parents[2] / "tools"))
import studio_watch as watch
from studio_watch_sources import script
from studio_watch_codex import Server, client_id
del sys.path[0]


class Queue:
    def __init__(self):
        self.items = []

    def __call__(self, *args):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def submit(self, target, key, text, reserve):
        if not reserve():
            raise ValueError("ambiguous")
        self.items.append((target, key, text))
        return "receipt"


class WatchTest(unittest.TestCase):
    setUpInbox = Fixtures.setUp
    route = Fixtures.route
    outgoing = Fixtures.outgoing

    def setUp(self):
        self.setUpInbox()
        self.inbox = watch.Inbox(self.inbox.root, self.delivery)
        self.route()
        self.base = self.root / "productions" / "first"
        self.base.mkdir(parents=True)
        (self.base / "project.json").write_text(json.dumps({"id": PROJECT_A}))
        self.config = dict(home=str(self.root), codex="mock", studio="mock", coordinator=B,
                           runtime="", productions=str(self.base.parent), workspaces=str(self.root), stall_seconds=3600)
        self.queue = Queue()
        with closing(sqlite3.connect(self.root / "index.sqlite3")) as db, db:
            db.execute("CREATE TABLE projects(id TEXT,kind TEXT)")
            for project in (PROJECT_A, PROJECT_B):
                db.execute("INSERT INTO projects VALUES(?, 'film')", (project,))
                folder = self.root / "projects" / project
                folder.mkdir(parents=True)
                with closing(sqlite3.connect(folder / "project.sqlite3")) as store, store:
                    store.execute("CREATE TABLE director_runs(id,body)")
        self.reload()

    def reload(self):
        self.dispatch = watch.Dispatch(self.root / "events.db", self.config, self.queue)
        self.worker = watch.Watch(self.config, self.inbox, self.dispatch)

    def state(self, name, project=PROJECT_A, **extra):
        path = self.base / "progress.json"
        path.write_text(json.dumps(dict(projectId=project, status=name, **extra)))
        return path

    def scan(self, now):
        with patch.object(watch, "load_binding", return_value=BINDING), patch.object(
                self.inbox, "poll", side_effect=lambda _: self.inbox.status()), patch.object(
                watch.threading, "Thread") as thread, patch.object(self.dispatch, "send") as send:
            health = self.worker.tick(now)
            thread.assert_not_called()
            send.assert_not_called()
        self.assertEqual(health["source_errors"], 0)
        self.assertFalse(self.queue.items)
        return list(health["alerts"].values())

    def test_idle_service_command_success_and_stale_failures_are_free(self):
        self.state("failed")
        with patch.object(watch, "load_binding", return_value=BINDING), patch.object(
                self.inbox, "poll", side_effect=lambda _: self.inbox.status()):
            self.inbox.ingest([update(text="/start")], BINDING["chat"])
            for clock in range(0, 3600, 60):
                self.assertEqual(self.worker.tick(clock)["events"], {})
            self.assertEqual(self.inbox.status()["pending_count"], 0)
        self.state("rendering")
        self.scan(3601)
        self.state("complete")
        self.scan(3700)
        self.scan(10000)
        self.assertFalse(self.queue.items)

    def test_real_request_acked_once_across_restart(self):
        self.inbox.ingest([update(text="Test 😁 $(foo)")], BINDING["chat"])
        item = self.inbox.status()["pending"][0]
        self.worker.incoming(item, 1000)
        self.reload()
        self.worker.incoming(item, 1001)
        self.assertEqual(self.inbox.status()["acknowledged_count"], 1)
        self.assertEqual(len(self.queue.items), 1)
        self.assertEqual(self.queue.items[0][:2], (A, "telegram:1"))
        self.assertIn("Test 😁 $(foo)", self.queue.items[0][2])

    def test_ambiguous_request_not_repeated_or_acked(self):
        self.inbox.ingest([update()], BINDING["chat"])
        item = self.inbox.status()["pending"][0]
        with closing(self.dispatch.db()) as db:
            db.execute("INSERT INTO events VALUES('telegram:1',?,NULL,'uncertain',0)", (A,))
        with self.assertRaises(ValueError):
            self.worker.incoming(item, 1000)
        self.assertFalse(self.queue.items)
        self.assertEqual(self.inbox.status()["pending_count"], 1)

    def test_unresolved_stays_local_until_routed(self):
        self.outgoing(101, PROJECT_B)
        self.inbox.ingest([update(message_id=102, text="Private task")], BINDING["chat"])
        item = self.inbox.status()["pending"][0]
        self.worker.incoming(item, 1001)
        self.assertFalse(self.queue.items)
        alerts = self.scan(1150)
        self.assertEqual(alerts[0]["reason"], "newer_outgoing_route_unknown")
        self.assertNotIn("Private task", str(alerts))
        self.assertEqual(self.inbox.status()["pending_count"], 1)
        self.inbox.register_route(101, B, PROJECT_B, 950)
        self.worker.incoming(self.inbox.status()["pending"][0], 1200)
        self.assertEqual(self.queue.items[0][:2], (B, "telegram:1"))
        self.assertIn("Private task", self.queue.items[0][2])

    def test_stall_and_failure_dedup(self):
        self.scan(1)
        self.state("rendering", shot=1)
        self.scan(10)
        self.state("rendering", shot=2)
        self.scan(2000)
        self.scan(4000)
        self.assertFalse(self.queue.items)
        self.assertEqual(self.scan(5600)[0]["reason"], "stalled")
        self.reload()
        self.assertEqual(self.scan(5800)[0]["reason"], "stalled")
        self.state("needs_attention", reason="do not forward this log")
        self.scan(5900)
        self.state("needs_attention", reason="new log")
        self.assertEqual(self.scan(6000), [dict(project_id=PROJECT_A, reason="needs_attention",
                                               source="production:first/progress.json")])
        self.state("complete")
        self.assertEqual(self.scan(6015), [])
        self.reload()
        self.assertEqual(self.scan(86000), [])

    def test_director_project_isolation(self):
        self.route(103, B, PROJECT_B)
        self.scan(0)
        for project, state in ((PROJECT_A, "completed"), (PROJECT_B, "error")):
            path = self.root / "projects" / project / "project.sqlite3"
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("INSERT INTO director_runs VALUES('one',?)", (json.dumps(dict(id="one",state=state)),))
        self.scan(100)
        self.assertEqual(self.scan(200), [dict(project_id=PROJECT_B, reason="error",
                                              source="director:" + PROJECT_B)])

    def test_crash_grace_and_mismatched_identity(self):
        path = self.state("rendering", PROJECT_B)
        with self.assertRaises(ValueError):
            script(self.base, path)

        self.state("complete")
        self.scan(1)
        self.state("rendering", process=999)
        with patch("studio_watch_sources.exited", return_value=True):
            self.scan(5)
            self.assertEqual(self.scan(64), [])
            self.assertEqual(self.scan(65)[0]["reason"], "process_exited")

    def test_private_outbox_only_new_hard_failure(self):
        self.scan(1)
        self.outgoing(104, PROJECT_B, "needs_review", owner="different")
        self.outgoing(105, PROJECT_A, "retry")
        self.scan(5)
        self.assertFalse(self.queue.items)
        with closing(sqlite3.connect(self.delivery / "outbox.sqlite3")) as db, db:
            db.execute("UPDATE jobs SET state='needs_review' WHERE message_id=105")
        self.scan(10)
        alerts = self.scan(20)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["project_id"], PROJECT_A)
        with closing(sqlite3.connect(self.delivery / "outbox.sqlite3")) as db, db:
            db.execute("UPDATE jobs SET state='sent' WHERE message_id=105")
        self.assertEqual(self.scan(30), [])

    def test_persistent_fault_cannot_wake_agent_even_after_restart(self):
        with patch.object(watch, "load_binding", side_effect=OSError), patch.object(
                self.dispatch, "send") as send:
            for now in (1, 900):
                self.assertEqual(self.worker.tick(now)["alerts"], {})
            send.assert_not_called()
            self.reload()
            for now in (901, 1200, 1300):
                alerts = self.worker.tick(now)["alerts"]
                self.assertEqual(list(alerts), ["service:telegram_offline:1"])
        self.assertEqual(self.scan(1400), [])

    def test_repeated_build_failures_and_removed_source_expire_locally(self):
        self.scan(0)
        for n in range(1, 13):
            self.state("needs_attention", shot=n)
            self.assertEqual(len(self.scan(n * 60)), 1)
            self.state("running")
            self.assertEqual(self.scan(n * 60 + 15), [])
        path = self.state("failed")
        self.assertEqual(len(self.scan(800)), 1)
        path.unlink()
        self.reload()
        self.assertEqual(self.scan(90000), [])

    def test_unsupported_telegram_service_message_is_local(self):
        self.inbox.ingest([update(text="", pinned_message={})], BINDING["chat"])
        self.assertEqual(self.scan(1200)[0]["reason"], "unsupported_content")
        self.assertEqual(self.inbox.status()["pending_count"], 1)

    def test_legacy_and_invalid_queue_keys_are_quarantined_without_rpc(self):
        keys = ["issue:old", "route:1", "service:failure:1", "telegram:1x", "telegram:-1", "telegram:01"]
        with closing(self.dispatch.db()) as db:
            for key in keys:
                with self.assertRaises(ValueError):
                    self.dispatch.send(key, A, "Telegram update_id: 1\n")
                db.execute("INSERT INTO events VALUES(?,?,?,'queued',0)", (key, A, "old"))
            with self.assertRaises(ValueError):
                self.dispatch.send("telegram:10", A, "Telegram update_id: 1\n")
        with patch.object(watch.threading, "Thread") as thread:
            self.dispatch.drain()
            self.reload()
            self.assertEqual(self.dispatch.drain(), {"held": len(keys)})
            thread.assert_not_called()
        self.assertFalse(self.queue.items)

    def test_mixed_queue_or_mismatched_identity_never_resumes(self):
        s = Server("mock", self.root)
        allowed = {"receipt": "telegram:1"}
        valid = dict(id="receipt", clientUserMessageId=client_id(A, "telegram:1"),
                     input=[dict(type="text", text="Telegram update_id: 1\nOwner message")])
        old = dict(id="legacy", clientUserMessageId=client_id(A, "issue:1"),
                   input=[dict(type="text", text="Studio local monitor issue:1")])
        for queue, expected in (([old, valid], "waiting"), ([valid, old], "waiting"),
                                ([dict(valid, clientUserMessageId="other")], "held"),
                                ([dict(valid, input=old["input"])], "held")):
            with patch.object(s, "queue", return_value=queue), patch.object(s, "call") as call:
                self.assertEqual(s.consume(A, "receipt", None, allowed), expected)
                call.assert_not_called()
        with patch.object(s, "queue", return_value=[old]), patch.object(s, "check"), patch.object(s, "call") as call:
            with self.assertRaises(ValueError):
                s.submit(A, "telegram:1", valid["input"][0]["text"], lambda: True)
            call.assert_not_called()

    def test_ambiguous_resume_never_repeats(self):
        self.inbox.ingest([update()], BINDING["chat"])
        self.worker.incoming(self.inbox.status()["pending"][0], 1000)
        _, key, text = self.queue.items[0]
        item = dict(id="receipt", clientUserMessageId=client_id(A, key), input=[dict(type="text", text=text)])
        server = Server("mock", self.root)
        server.process = Mock()
        with patch.object(self.queue, "consume", server.consume, create=True), patch.object(
                server, "queue", return_value=[item]), patch.object(server, "check"), patch.object(
                server, "call", side_effect=EOFError) as call:
            self.dispatch.work(key, A, "receipt")
            self.reload()
            self.dispatch.work(key, A, "receipt")
            self.assertEqual(self.dispatch.drain(), {"resuming": 1})
            call.assert_called_once_with("thread/resume", threadId=A, excludeTurns=True)

    def test_owner_request_submits_and_resumes_once_with_concurrent_local_alert(self):
        self.scan(1)
        self.state("failed")
        self.inbox.ingest([update(text="Check status")], BINDING["chat"])
        request = self.inbox.status()["pending"][0]
        server = Server("mock", self.root)
        server.process = Mock()
        queued, actions = [], []

        def rpc(method, **params):
            self.assertEqual(params["threadId"], A)
            if method == "thread/read":
                return {"thread": {"id": A, "cwd": str(self.root)}}
            if method == "thread/queue/list":
                return {"data": queued}
            actions.append(method)
            if method == "thread/queue/add":
                queued.append(dict(id="owner", **params))
                return {"queuedSubmission": queued[0]}
            if method == "thread/resume":
                queued.clear()
                return {"thread": {"id": A}}
            self.fail(method)

        events = [{"method": method, "params": {"threadId": A, "turn": {"id": "turn", "status": "completed"}}}
                  for method in ("turn/started", "turn/completed")]
        with (
            patch.object(server, "call", side_effect=rpc),
            patch.object(server, "receive", return_value=events),
            patch.object(self.queue, "submit", server.submit),
            patch.object(self.queue, "consume", server.consume, create=True),
            patch.object(watch, "load_binding", return_value=BINDING),
            patch.object(self.inbox, "poll", side_effect=lambda _: self.inbox.status()),
            patch.object(watch.threading, "Thread") as thread,
            patch.object(watch.threading, "Timer"),
        ):
            self.assertEqual(len(self.worker.tick(10)["alerts"]), 1)
            thread.assert_called_once()
            queued.append(dict(id="foreign"))
            self.dispatch.work(*thread.call_args.kwargs["args"])
            self.assertEqual(actions, ["thread/queue/add"])
            self.assertEqual(self.dispatch.drain(), {"queued": 1})
            queued.pop()
            self.dispatch.work(*thread.call_args.kwargs["args"])
            self.reload()
            self.worker.incoming(request, 1800)
            self.assertEqual(self.worker.tick(1801)["events"], {"completed": 1})
            thread.assert_called_once()
        self.assertEqual(self.inbox.status()["acknowledged_count"], 1)
        self.assertEqual(actions, ["thread/queue/add", "thread/resume"])

    def test_server_wakes_only_own_receipt(self):
        s = Server("mock", self.root)
        with patch.object(s, "queue", return_value=[{"id": "other"}]), patch.object(s, "call") as call:
            self.assertEqual(s.consume(A, "receipt", None, {}), "consumed")
            call.assert_not_called()


del Fixtures
if __name__ == "__main__":
    unittest.main()

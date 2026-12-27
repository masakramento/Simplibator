"""Offline wire-protocol verification. No credentials, DNS or external requests."""

import hashlib
import json
import sys
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch
from urllib.parse import parse_qs

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from social_providers import ProviderError, account_policy, step, validate_metadata
from social_providers_http import Client, FileBody, MiB, Response, identity, require, validate_url
from social_providers_meta import GRAPH, RUPLOAD, VIDEO
from social_providers_tiktok import POST, source_info

TOKEN = "fixture-secret-no-live-credentials"
SESSION = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&upload_id=test-only"
TT_UPLOAD = "https://upload.us.tiktokapis.com/video/?upload_id=one&upload_token=fixture-capability"
TT_RECEIPT = "v_pub_file~v2.123456789"


def reply(data=None, status=200, **headers):
    return Response(status, headers, b"" if data is None else json.dumps(data).encode())


def tt(data):
    return reply({"data": data, "error": {"code": "ok", "message": "", "log_id": "synthetic"}})


def lost():
    return ProviderError("network", "Connection interrupted.", retryable=True, retry_after=5)


def creator(**changes):
    return tt(
        dict(
            {
                "creator_username": "source",
                "creator_nickname": "Source Artist",
                "max_video_post_duration_sec": 180,
                "privacy_level_options": ["SELF_ONLY", "MUTUAL_FOLLOW_FRIENDS", "PUBLIC_TO_EVERYONE"],
                "duet_disabled": False,
                "stitch_disabled": True,
                "comment_disabled": False,
            },
            **changes,
        )
    )


class Tape:
    def __init__(self):
        self.queue = []
        self.requests = []

    def request(self, method, url, headers, body):
        if not self.queue:
            raise AssertionError("Unexpected provider call.")
        if isinstance(body, FileBody):
            body = b"".join(body)
        self.requests.append((method, url, dict(headers), body))
        item = self.queue.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class SocialProtocolTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "approved.mp4"
        self.path.write_bytes(b"\0\0\0\x18ftypisom" + bytes(range(250)) * 17)
        self.tape = Tape()
        self.state = {}
        self.saves = []
        self.opts = {
            "durationSeconds": 20.5,
            "title": "A New Day",
            "description": "One scene",
            "width": 576,
            "height": 1024,
            "fps": 24,
        }
        self.subject = {
            "youtube": "UCverified",
            "facebook": "1234",
            "instagram": "2799",
            "tiktok": "open_creator",
        }
        # A mistaken use of the production transport must fail before any DNS, TLS or publication.
        guard = patch(
            "http.client.HTTPSConnection", side_effect=AssertionError("Unexpected external transport")
        )
        guard.start()
        self.addCleanup(guard.stop)

    def save(self, state):
        self.state = deepcopy(state)
        self.saves.append(deepcopy(state))

    def run_step(self, provider, *responses):
        self.tape.queue.extend(responses)
        result = step(
            provider,
            self.subject[provider],
            TOKEN,
            self.path,
            self.opts,
            self.state,
            self.save,
            transport=self.tape,
        )
        self.assertFalse(self.tape.queue)
        self.assertEqual(result["state"], self.state)
        return result

    def youtube_init(self):
        self.opts.update(visibility="unlisted", madeForKids=False, aiGenerated=True)
        self.run_step("youtube", reply({"items": [{"id": "UCverified"}]}), reply(status=200, Location=SESSION))
        data = json.loads(self.tape.requests[-1][3])
        self.assertEqual(
            data["status"],
            {"privacyStatus": "unlisted", "selfDeclaredMadeForKids": False, "containsSyntheticMedia": True},
        )
        self.assertIn("notifySubscribers=false", self.tape.requests[-1][1])

    def test_youtube_server_range_resumes_partial_chunk_and_checks_processed_privacy(self):
        raw = bytes(range(256)) * (32768 + 510)
        self.path.write_bytes(raw)
        self.youtube_init()
        self.assertEqual(self.run_step("youtube", lost())["state"]["phase"], "yt_probe")
        self.assertEqual(self.tape.requests[-1][3], raw[: 8 * MiB])
        self.run_step("youtube", reply(status=308, Range=f"bytes=0-{4 * MiB - 1}"))
        self.assertEqual(self.tape.requests[-1][2]["Content-Range"], f"bytes */{len(raw)}")
        self.run_step("youtube", reply({"id": "test-YT-id"}, status=201))
        self.assertEqual(self.tape.requests[-1][3], raw[4 * MiB :])
        body = {
            "id": "test-YT-id",
            "snippet": {"channelId": "UCverified"},
            "status": {"uploadStatus": "uploaded"},
        }
        self.assertEqual(self.run_step("youtube", reply({"items": [body]}))["status"], "pending")
        body["status"].update(uploadStatus="processed", privacyStatus="private")
        done = self.run_step("youtube", reply({"items": [body]}))
        self.assertEqual(
            (done["status"], done["actualVisibility"], done["reason"]),
            ("published", "private", "visibility_adjusted"),
        )
        self.assertNotIn("upload_id", json.dumps(done))
        self.assertEqual(self.run_step("youtube"), done)

    def test_youtube_after_last_put_reconciles_the_same_session_or_reports_uncertain(self):
        self.youtube_init()
        self.assertEqual(self.run_step("youtube", lost())["state"]["phase"], "yt_probe")
        saved = deepcopy(self.state)
        self.run_step("youtube", reply({"id": "video123"}, status=201))
        self.assertEqual(self.state["videoId"], "video123")
        self.state = saved
        self.assertEqual(self.run_step("youtube", reply(status=404))["status"], "uncertain")
        self.assertEqual(sum(m == "POST" for m, _, _, _ in self.tape.requests), 1)

    def test_youtube_redirect_and_cross_subject_are_rejected_before_media(self):
        self.opts.update(visibility="private", madeForKids=True)
        with self.assertRaisesRegex(ProviderError, "approved channel"):
            self.run_step("youtube", reply({"items": [{"id": "other"}]}))
        with self.assertRaises(ProviderError):
            self.run_step(
                "youtube",
                reply({"items": [{"id": "UCverified"}]}),
                reply(Location="https://elsewhere.example/upload/youtube/v3/videos"),
            )
        self.assertTrue(all(not m == "PUT" for m, _, _, _ in self.tape.requests))

    def test_providers_cannot_acknowledge_bytes_this_session_has_never_sent(self):
        with self.path.open("wb") as file:
            file.truncate(9 * MiB)
        self.youtube_init()
        size = self.path.stat().st_size
        result = self.run_step("youtube", reply(status=308, Range=f"bytes=0-{size - 2}"))
        self.assertEqual((result["reason"], self.state["phase"]), ("invalid_response", "yt_probe"))
        with self.assertRaises(ProviderError) as exc:
            self.run_step("youtube", reply({"id": "unearned-id"}, status=201))
        self.assertTrue(exc.exception.retryable)
        self.state = {}
        self.facebook_init()
        with self.assertRaises(ProviderError):
            self.run_step("facebook", reply({"start_offset": str(size), "end_offset": str(size)}))
        self.assertEqual(self.state["phase"], "fb_upload")

    def facebook_init(self):
        self.opts.update(visibility="public")
        self.run_step(
            "facebook",
            reply({"id": "1234"}),
            reply({"upload_session_id": "44", "video_id": "77", "start_offset": "0", "end_offset": "1024"}),
        )

    def test_facebook_longform_server_selected_chunks_resume_and_publish(self):
        self.opts.update(durationSeconds=5400)
        self.facebook_init()
        size = self.path.stat().st_size
        with self.assertRaises(ProviderError) as interrupted:
            self.run_step("facebook", lost())
        self.assertTrue(interrupted.exception.retryable)
        transfer = self.tape.requests[-1]
        self.assertIn("graph-video.facebook.com", transfer[1])
        self.assertIn(b'name="video_file_chunk"; filename="video.mp4"', transfer[3])
        self.assertIn(self.path.read_bytes()[:1024], transfer[3])
        self.run_step(
            "facebook",
            reply(
                {
                    "error": {
                        "error_subcode": 1363037,
                        "error_data": {"start_offset": "1024", "end_offset": str(size)},
                    }
                },
                400,
            ),
        )
        self.assertEqual(self.state["offset"], 1024)
        self.run_step("facebook", reply({"start_offset": str(size), "end_offset": str(size)}))
        self.assertIn(self.path.read_bytes()[1024:], self.tape.requests[-1][3])
        self.run_step("facebook", reply({"success": True}))
        form = parse_qs(self.tape.requests[-1][3].decode())
        self.assertEqual(form["published"], ["true"])
        self.assertEqual(form["upload_phase"], ["finish"])
        self.run_step("facebook", reply({"id": "77", "status": {"video_status": "processing"}}))
        done = self.run_step("facebook", reply({"id": "77", "status": {"video_status": "ready"}}))
        self.assertEqual((done["status"], done["remoteId"]), ("published", "77"))

    def test_facebook_ambiguous_finish_does_not_publish_twice_or_mistake_encoding_for_publication(self):
        self.facebook_init()
        size = self.path.stat().st_size
        self.run_step("facebook", reply({"start_offset": "1024", "end_offset": str(size)}))
        self.run_step("facebook", reply({"start_offset": str(size), "end_offset": str(size)}))
        self.run_step("facebook", lost())
        self.assertFalse(self.state["confirmed"])
        for _ in range(8):
            result = self.run_step("facebook", reply({"id": "77", "status": {"video_status": "ready"}}))
        self.assertEqual(result["status"], "uncertain")
        count = sum(m == "POST" and b"upload_phase=finish" in (b or b"") for m, _, _, b in self.tape.requests)
        self.assertEqual(count, 1)

    def ig_init(self):
        self.opts.update(visibility="account", shareToFeed=True)
        self.run_step(
            "instagram",
            reply({"id": "1234", "instagram_business_account": {"id": "2799"}}),
            reply({"id": "888", "uri": RUPLOAD + "888"}),
        )
        args = parse_qs(self.tape.requests[-1][3].decode())
        self.assertEqual(args["caption"], ["A New Day\n\nOne scene"])
        self.assertEqual(args["upload_type"], ["resumable"])
        self.assertNotIn("video_url", args)

    def test_ig_local_bytes_poll_ready_and_recover_after_lost_post_ack(self):
        self.ig_init()
        self.run_step("instagram", reply({"success": True}))
        m, u, h, b = self.tape.requests[-1]
        self.assertEqual(
            (m, u, h["offset"], h["file_size"], b),
            ("POST", RUPLOAD + "888", "0", str(len(b)), self.path.read_bytes()),
        )
        self.assertTrue(h["Authorization"].startswith("OAuth "))
        self.run_step("instagram", reply({"id": "888", "status_code": "IN_PROGRESS"}))
        self.run_step("instagram", reply({"id": "888", "status_code": "FINISHED"}))
        self.run_step("instagram", lost())
        done = self.run_step("instagram", reply({"id": "888", "status_code": "PUBLISHED"}))
        self.assertNotIn("remoteId", done)
        self.assertEqual(done["receiptId"], "888")
        self.assertEqual(sum(u.endswith("/media_publish") for _, u, _, _ in self.tape.requests), 1)

    def test_ig_confirmed_media_id_and_interrupted_body_recovery_before_publish(self):
        self.ig_init()
        self.run_step("instagram", lost())
        self.run_step("instagram", reply({"id": "888", "status_code": "FINISHED"}))
        done = self.run_step("instagram", reply({"id": "3333"}))
        self.assertEqual((done["status"], done["remoteId"], done["receiptId"]), ("published", "3333", "888"))
        self.assertEqual(sum(u.startswith(RUPLOAD) for _, u, _, _ in self.tape.requests), 1)

    def test_ig_stalled_partial_transfer_recreates_only_a_never_published_container(self):
        self.ig_init()
        self.run_step("instagram", lost())
        for _ in range(5):
            self.run_step("instagram", reply({"id": "888", "status_code": "IN_PROGRESS"}))
        self.assertEqual(self.state["phase"], "init")
        self.assertTrue(self.state["replaced"])
        self.assertFalse(any(u.endswith("/media_publish") for _, u, _, _ in self.tape.requests))

    def tt_opts(self):
        self.opts.update(
            visibility="MUTUAL_FOLLOW_FRIENDS",
            aiGenerated=True,
            tiktok={
                "mode": "direct",
                "consent": True,
                "musicConsent": True,
                "allowComment": True,
                "brandContent": True,
                "brandedConsent": True,
                "brandOrganic": False,
            },
        )

    def tt_init(self):
        self.tt_opts()
        self.run_step(
            "tiktok",
            tt({"user": {"open_id": "open_creator"}}),
            creator(),
            tt({"publish_id": TT_RECEIPT, "upload_url": TT_UPLOAD}),
        )

    def test_tiktok_direct_floor_chunks_different_audience_privacy_moderation_and_no_bearer_on_upload(self):
        raw = bytes(range(251)) * ((16 * MiB + 19) // 251 + 1)
        self.path.write_bytes(raw)
        self.tt_init()
        method, url, h, body = self.tape.requests[-1]
        self.assertEqual((method, url), ("POST", POST + "video/init/"))
        data = json.loads(body)
        self.assertEqual(data["source_info"]["total_chunk_count"], 2)
        self.assertFalse(data["post_info"]["disable_comment"])
        self.assertTrue(data["post_info"]["disable_duet"])
        self.assertTrue(data["post_info"]["is_aigc"])
        self.assertTrue(data["post_info"]["brand_content_toggle"])
        self.run_step("tiktok", lost())
        self.assertNotIn("Authorization", self.tape.requests[-1][2])
        self.run_step("tiktok", tt({"status": "PROCESSING_UPLOAD", "uploaded_bytes": 8 * MiB}))
        self.run_step("tiktok", reply(status=201))
        self.assertNotIn("Authorization", self.tape.requests[-1][2])
        self.assertEqual(self.tape.requests[-1][3], raw[8 * MiB :])
        self.assertTrue(self.tape.requests[-1][2]["Content-Range"].startswith(f"bytes {8 * MiB}-"))
        self.run_step("tiktok", tt({"status": "PROCESSING_UPLOAD", "uploaded_bytes": len(raw)}))
        done = self.run_step(
            "tiktok", tt({"status": "PUBLISH_COMPLETE", "publicaly_available_post_id": [7457812345678901234]})
        )
        self.assertEqual((done["remoteId"], done["receiptId"]), ("7457812345678901234", TT_RECEIPT))
        self.assertNotIn("upload_token", json.dumps(done))

    def test_tiktok_final_process_crash_is_reconciled_with_only_the_saved_publish_id(self):
        self.tt_init()
        with self.assertRaises(KeyboardInterrupt):
            self.run_step("tiktok", KeyboardInterrupt())
        self.assertEqual(self.state["phase"], "tt_probe")
        done = self.run_step("tiktok", tt({"status": "PUBLISH_COMPLETE"}))
        self.assertEqual(done["status"], "published")
        self.assertNotIn("remoteId", done)
        self.assertEqual(sum(m == "PUT" for m, _, _, _ in self.tape.requests), 1)

    def test_tiktok_416_and_declared_progress_recover_without_new_session(self):
        self.tt_init()
        self.run_step("tiktok", reply(status=416))
        self.run_step("tiktok", tt({"status": "PROCESSING_UPLOAD", "uploaded_bytes": 0}))
        self.run_step("tiktok", reply(status=201))
        with self.assertRaisesRegex(ProviderError, "could not complete"):
            self.run_step("tiktok", tt({"status": "FAILED", "fail_reason": "vendor-controlled text"}))
        self.assertEqual(sum(u.endswith("/video/init/") for _, u, _, _ in self.tape.requests), 1)

    def test_tiktok_inbox_only_notifies_and_the_user_finishes_inside_tiktok(self):
        self.opts.update(visibility="inbox", tiktok={"mode": "inbox", "consent": True})
        self.run_step(
            "tiktok",
            tt({"user": {"open_id": "open_creator"}}),
            tt({"publish_id": TT_RECEIPT, "upload_url": TT_UPLOAD}),
        )
        self.assertEqual(set(json.loads(self.tape.requests[-1][3])), {"source_info"})
        self.assertTrue(self.tape.requests[-1][1].endswith("/inbox/video/init/"))
        self.run_step("tiktok", reply(status=201))
        done = self.run_step("tiktok", tt({"status": "SEND_TO_USER_INBOX"}))
        self.assertEqual(done["status"], "submitted")
        self.assertNotIn("remoteId", done)

    def test_creator_policy_and_revoked_interaction_stop_before_remote_initialization(self):
        self.tt_opts()
        self.opts["tiktok"]["allowStitch"] = True
        with self.assertRaisesRegex(ProviderError, "disable a selected interaction"):
            self.run_step("tiktok", tt({"user": {"open_id": "open_creator"}}), creator())
        self.assertFalse(any(u.endswith("video/init/") for _, u, _, _ in self.tape.requests))
        self.tape.queue = [tt({"user": {"open_id": "open_creator"}}), creator()]
        result = account_policy("tiktok", "open_creator", TOKEN, transport=self.tape)
        self.assertEqual(
            (result["nickname"], result["maxDurationSeconds"], result["stitchDisabled"]),
            ("Source Artist", 180, True),
        )
        self.assertEqual(result["privacyOptions"][0], "SELF_ONLY")
        self.tape.queue = [tt({"user": {"open_id": "other"}})]
        with self.assertRaisesRegex(ProviderError, "approved creator"):
            account_policy("tiktok", "open_creator", TOKEN, transport=self.tape)

    def test_metadata_limits_and_consent_fail_before_transfer(self):
        self.tt_opts()
        mutations = [
            {"visibility": ""},
            {"visibility": "SELF_ONLY"},
            {"width": 320},
            {"fps": 15},
            {"title": "🎬" * 1101},
            {"tiktok": {**self.opts["tiktok"], "musicConsent": False}},
            {"tiktok": {**self.opts["tiktok"], "consent": False}},
            {"tiktok": {**self.opts["tiktok"], "brandedConsent": False}},
        ]
        for delta in mutations:
            with self.subTest(delta=list(delta)), self.assertRaises(ProviderError):
                step(
                    "tiktok",
                    "open_creator",
                    TOKEN,
                    self.path,
                    {**self.opts, **delta},
                    {},
                    self.save,
                    transport=self.tape,
                )
        self.assertFalse(self.tape.requests)
        for provider, changes, size in (
            ("instagram", {"visibility": "account", "durationSeconds": 2.99}, 1000),
            ("instagram", {"visibility": "account"}, 300_000_001),
            ("youtube", {"visibility": "private", "madeForKids": 1}, 1000),
            ("youtube", {"visibility": "private", "madeForKids": True, "description": "ж" * 2501}, 1000),
        ):
            with self.subTest(provider=provider), self.assertRaises(ProviderError):
                validate_metadata(provider, {**self.opts, **changes}, size)

    def test_no_capability_urls_account_swaps_or_mutable_source_can_escape_the_approved_job(self):
        self.youtube_init()
        saved = deepcopy(self.state)
        for account, path, opts in (
            ("UCdifferent", self.path, self.opts),
            ("UCverified", self.path, {**self.opts, "title": "different"}),
        ):
            with self.assertRaisesRegex(ProviderError, "different"):
                step("youtube", account, TOKEN, path, opts, saved, self.save, transport=self.tape)
        self.path.write_bytes(b"replaced")
        with self.assertRaisesRegex(ProviderError, "different"):
            self.run_step("youtube")
        for url in (
            "http://www.googleapis.com/upload",
            "https://www.googleapis.com@example.org/upload",
            "https://www.googleapis.com.evil.example/upload",
            "https://www.googleapis.com:443/upload",
            "https://www.googleapis.com/upload#fragment",
            "https://www.googleapis.com/other",
        ):
            with self.subTest(url=url), self.assertRaises(ProviderError):
                validate_url(url, {"www.googleapis.com"}, {"/upload"})

    def test_checkpoint_failure_precedes_the_effect_and_receipts_contain_no_credential(self):
        self.youtube_init()
        before = len(self.tape.requests)

        def disk_full(_):
            raise OSError("fixture disk full")

        with self.assertRaises(OSError):
            step(
                "youtube", "UCverified", TOKEN, self.path, self.opts, self.state, disk_full, transport=self.tape
            )
        self.assertEqual(before, len(self.tape.requests))
        self.assertNotIn(TOKEN, json.dumps(self.saves))
        with self.assertRaises(ProviderError) as err:
            require(reply({"error": {"message": TOKEN}}, 403), 200)
        self.assertNotIn(TOKEN, str(err.exception))

    def test_chunk_stream_reads_the_approved_file_and_transient_error_codes_are_sanitized(self):
        stat = identity(self.path.stat())
        stream = FileBody(self.path, stat, 1, self.path.stat().st_size)
        self.assertEqual(
            hashlib.sha256(b"".join(stream)).digest(), hashlib.sha256(self.path.read_bytes()[1:]).digest()
        )
        self.path.write_bytes(b"replacement")
        with self.assertRaises(ProviderError):
            b"".join(stream)
        for envelope in (
            {"error": {"code": 4, "message": TOKEN}},
            {"error": {"errors": [{"reason": "rateLimitExceeded"}], "message": TOKEN}},
        ):
            with self.assertRaises(ProviderError) as ctx:
                require(reply(envelope, 403), 200)
            self.assertTrue(ctx.exception.retryable)
            self.assertNotIn(TOKEN, str(ctx.exception))
        self.assertEqual(source_info(10 * MiB)["chunk_size"], 10 * MiB)

    def test_meta_proof_goes_only_to_graph_and_never_enters_the_upload_checkpoint(self):
        proof = "a" * 64
        client = Client(TOKEN, self.tape, proof)
        for url in (GRAPH + "me?fields=id", VIDEO + "123/videos", RUPLOAD + "333"):
            self.tape.queue = [reply({})]
            client.request("GET", url)
        self.assertTrue(all(proof in u for _, u, _, _ in self.tape.requests[:2]))
        self.assertFalse(proof in self.tape.requests[-1][1])
        self.opts.update(visibility="account")
        self.tape.queue = [reply({"instagram_business_account": {"id": "2799"}}), reply({"id": "555"})]
        step(
            "instagram",
            "2799",
            TOKEN,
            self.path,
            self.opts,
            {},
            self.save,
            transport=self.tape,
            app_secret_proof=proof,
        )
        self.assertNotIn(proof, json.dumps(self.saves))


if __name__ == "__main__":
    main()

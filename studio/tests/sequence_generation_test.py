"""Synthetic score fixtures. No client, model, media engine or network access."""
from fractions import Fraction
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sequence_generation as sg
from project_core import WorkspaceError
from sequence_store import SequenceStore


PROJECT = "a" * 32
NOTE = dict(pitch=60, at=0, duration=1, velocity=100)


def track(instrument="piano", **changes):
    return {"instrument": instrument, "notes": [NOTE | changes]}


def body(**details):
    return dict(action="generate", projectId=PROJECT, approved=True, requestId=str(uuid4()), engine="codex",
                mode="part", instrument="piano", bpm=123, beats=4, prompt="Тихий джаз із паузами") | details


class GenerationTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp).resolve()
        self.target = SequenceStore(PROJECT, self.root)
        self.generator = sg.SequenceGeneration()
        self.enterContext(patch("socket.create_connection", side_effect=AssertionError("network disabled")))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("external programs disabled")))
        self.cli = self.enterContext(patch.object(sg.stage_advisor, "codex_cli", return_value="fixture-cli"))
        self.provider = self.enterContext(patch.object(sg.subprocess, "run", side_effect=self.reply))
        self.ace = self.enterContext(patch.object(sg.ace, "run_section"))
        self.assemble = self.enterContext(patch.object(sg.ace, "assemble", side_effect=self.audio_fixture))
        self.comfy = self.enterContext(patch.object(sg.engine_catalog, "_local_json", return_value={"system":{}}))
        self.enterContext(patch.object(sg, "_encoder", return_value=object()))
        self.installed = self.enterContext(patch.object(sg.ace.package, "available", return_value=True))
        self.verified = self.enterContext(patch.object(sg.ace.package, "verify_install", return_value=True))
        self.checkpoint = self.enterContext(patch.object(sg.ace, "checkpoint_name", return_value="dummy-model"))
        self.raw = json.dumps({"tracks":[track()]})

    def reply(self, cmd, **kwargs):
        self.command = cmd
        self.message = kwargs["input"].decode("utf-8")
        self.schema = json.loads(Path(cmd[cmd.index("--output-schema") + 1]).read_text())
        self.assertNotEqual(kwargs["cwd"], self.target.assets)
        self.assertFalse(kwargs["cwd"].is_relative_to(self.root))
        self.assertEqual(kwargs["stdout"], subprocess.DEVNULL)
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
        self.assertNotIn("TELEGRAM_TOKEN", kwargs["env"])
        Path(cmd[cmd.index("--output-last-message") + 1]).write_text(self.raw, encoding="utf-8")
        return SimpleNamespace(returncode=0)

    @staticmethod
    def audio_fixture(film, paths, parts, target, seconds):
        with wave.open(str(target), "wb") as stream:
            stream.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
            stream.writeframes(struct.pack("<hh", 1000, -2000) * (48000 * seconds))

    def submit(self, payload):
        return self.generator.handle(payload, PROJECT, self.target.assets)

    def rejected(self, payload, expected=None):
        with self.assertRaises(WorkspaceError) as error:
            self.submit(payload)
        if expected:
            self.assertEqual(error.exception.code, expected)
        self.assertNotIn(str(self.root), str(error.exception))

    def test_inventory_does_not_invoke_provider_or_load_models(self):
        payload = dict(action="capabilities", projectId=PROJECT)
        self.assertEqual(self.submit(payload), {"ace":True,"codex":True})
        self.comfy.assert_called_once_with(8188, "/system_stats")
        self.comfy.return_value = None
        self.cli.return_value = None
        self.assertEqual(self.submit(payload), {"ace":False,"codex":False})
        self.provider.assert_not_called()
        self.ace.assert_not_called()
        self.verified.assert_not_called()
        self.assertFalse(list(self.target.assets.iterdir()))

    def test_explicit_scope_bounds_and_credential_rejection(self):
        for change in ({"projectId":"legacy"}, {"approved":1}, {"approved":False}, {"engine":"online"},
                       {"mode":"replace"}, {"instrument":"audio"}, {"tempo":100}, {"beats":0},
                       {"beats":257}, {"beats":True}, {"bpm":39}, {"bpm":241}, {"engine":"ace","bpm":79},
                       {"engine":"ace","bpm":169}, {"prompt":""}, {"prompt":"z " * 401},
                       {"prompt":"secret @somebody"}, {"prompt":"https://example.invalid"},
                       {"prompt":"C:\\Private\\song.wav"}, {"prompt":"token=private"},
                       {"requestId":"../asset"}, {"command":"play"}, {"file":"input.wav"}):
            with self.subTest(field=next(iter(change))):
                self.rejected(body(**change))
        self.assertFalse(list(self.target.assets.iterdir()))
        self.provider.assert_not_called()
        self.ace.assert_not_called()

    def test_one_sanitized_read_only_codex_request_and_project_isolation(self):
        user = body(prompt="  Джаз \n для піаніно  ")
        result = self.submit(user)
        self.assertEqual(result, {"tracks":[dict(name="Piano", **track())]})
        self.assertEqual(self.command[0], "fixture-cli")
        for flag in ("--ignore-user-config", "--ephemeral", "read-only", 'forced_login_method="chatgpt"',
                     'web_search="disabled"', "mcp_servers={}", "--ignore-rules"):
            self.assertIn(flag, self.command)
        direction = json.loads(self.message.splitlines()[-1])
        self.assertEqual(direction, dict(prompt="Джаз для піаніно", mode="part", instrument="piano", bpm=123, beats=4))
        for value in (str(self.root), PROJECT, user["requestId"]):
            self.assertNotIn(value, self.message)
        self.assertFalse(self.schema["additionalProperties"])
        self.assertEqual(self.schema["properties"]["tracks"]["maxItems"], 1)
        self.ace.assert_not_called()
        self.generator = sg.SequenceGeneration()
        self.rejected(user | {"requestId":user["requestId"].replace("-", "")}, "sequence_duplicate")
        self.rejected(user | {"engine":"ace"}, "sequence_duplicate")
        self.provider.assert_called_once()
        folder = self.root / "other"
        folder.mkdir()
        other = SequenceStore("b"*32, folder)
        self.generator.handle(user | {"projectId":"b"*32}, "b"*32, other.assets)
        self.assertEqual(self.provider.call_count, 2)
        for directory in (self.target.assets, other.assets):
            marker, = directory.iterdir()
            self.assertEqual(marker.read_bytes(), b"reserved\n")
            self.assertFalse(list(directory.parent.glob("*.json")))

    def test_optional_supporting_instruments_and_sorted_beats(self):
        self.raw = json.dumps({"tracks":[track("bass"), dict(instrument="piano",
                               notes=[NOTE | dict(at=3.75, duration=.25), NOTE])]})
        tracks = self.submit(body(mode="track", bpm=40, beats=256))["tracks"]
        self.assertEqual([x["instrument"] for x in tracks], ["bass","piano"])
        self.assertEqual([x["at"] for x in tracks[1]["notes"]], [0,3.75])
        self.provider.assert_called_once()

    def test_unsupported_output_never_changes_selection(self):
        invalid = [track("bass"), track("url"), track(at=-1), track(duration=0), track(at=3.5, duration=1),
                   track(pitch=128), track(velocity=0), track(at=True), track(at=float("nan")),
                   track(duration=float("inf")), track(path="../private"), track() | {"notes":[]},
                   track() | {"notes":[NOTE]*1025}]
        for item in invalid:
            self.raw = json.dumps({"tracks":[item]})
            self.rejected(body(), "sequence_output")
        for raw in ('{"tracks":[],"tracks":[]}', '{"tracks":[],"url":"https://example.invalid"}', "not JSON",
                    json.dumps({"tracks":[track(),track("lead")]})):
            self.raw = raw
            self.rejected(body(), "sequence_output")
        self.assertFalse(list(self.target.assets.glob("*.wav")))
        self.ace.assert_not_called()

    def test_lost_response_stays_reserved_across_restart(self):
        user = body()
        self.provider.side_effect = subprocess.TimeoutExpired("synthetic", 100)
        self.rejected(user, "sequence_failed")
        self.generator = sg.SequenceGeneration()
        self.rejected(user, "sequence_duplicate")
        self.provider.assert_called_once()

    def test_inflight_request_is_reserved_before_engine_and_cannot_switch_engines(self):
        started, release = Event(), Event()
        payload = body()

        def delayed(*args, **kwargs):
            started.set()
            release.wait(4)
            return self.reply(*args, **kwargs)

        self.provider.side_effect = delayed
        with ThreadPoolExecutor(max_workers=1) as pool:
            worker = pool.submit(self.submit, payload)
            try:
                self.assertTrue(started.wait(2))
                self.rejected(payload, "sequence_busy")
                self.generator = sg.SequenceGeneration()
                self.rejected(payload | {"engine":"ace"}, "sequence_duplicate")
            finally:
                release.set()
            self.assertIn("tracks", worker.result(3))
        self.provider.assert_called_once()
        self.ace.assert_not_called()

    def test_local_ace_uses_solo_recipe_and_exact_store_compatible_pcm(self):
        payload = body(engine="ace", beats=1, bpm=137, instrument="bass", prompt="Key D minor. Jazz")
        result = self.submit(payload)
        self.assertEqual(list(result), ["file"])
        self.assertRegex(result["file"], r"^[a-f0-9]{32}\.wav$")
        self.provider.assert_not_called()
        self.verified.assert_called_once()
        self.ace.assert_called_once()
        graph = self.ace.call_args.args[0]
        self.assertIn("Solo bass only", graph["2"]["inputs"]["tags"])
        self.assertEqual(graph["2"]["inputs"]["keyscale"], "D minor")
        self.assertNotIn("marimba", graph["2"]["inputs"]["tags"])
        self.assertEqual(graph["2"]["inputs"]["bpm"], 137)
        self.assertEqual(graph["5"]["inputs"]["batch_size"], 1)
        path = self.target.audio_path(result["file"])
        expected = round(Fraction(48000 * 60, 137))
        self.assertEqual(path.stat().st_size, 44 + expected * 4)
        with wave.open(str(path), "rb") as stream:
            self.assertEqual(stream.getparams()[:4], (2,2,48000,expected))
            self.assertEqual(stream.readframes(1), bytes(4))
            stream.setpos(expected // 2)
            self.assertEqual(stream.readframes(1), struct.pack("<hh", 1000, -2000))
            stream.setpos(expected - 1)
            self.assertEqual(stream.readframes(1), bytes(4))
        self.rejected(payload, "sequence_duplicate")
        self.assertEqual(list(self.target.assets.glob("*.wav")), [path])

    def test_ace_missing_or_failed_job_never_retries_or_reveals_identifiers(self):
        self.verified.return_value = False
        self.rejected(body(engine="ace"), "sequence_ace")
        self.ace.assert_not_called()
        self.verified.return_value = True
        payload = body(engine="ace")
        self.ace.side_effect = WorkspaceError("private ComfyUI job details", "stage_music_job", 422)
        self.rejected(payload, "sequence_ace")
        self.rejected(payload, "sequence_duplicate")
        self.ace.assert_called_once()
        self.assemble.assert_not_called()
        self.assertFalse(list(self.target.assets.glob("*.wav")))

    def test_long_ace_sequence_uses_each_native_section_once_and_one_output(self):
        request = body(engine="ace", beats=256, bpm=80, mode="track", instrument="lead")
        filename = self.submit(request)["file"]
        path = self.target.audio_path(filename)
        self.assertEqual(list(self.target.assets.glob("*.wav")), [path])
        self.assertEqual(path.stat().st_size, 44 + 192 * 48000 * 4)
        self.assemble.assert_called_once()
        self.assertEqual(self.ace.call_count, len(sg.ace.segment_plan(192, 80)))
        self.assertEqual(len({c.args[1] for c in self.ace.call_args_list}), self.ace.call_count)
        for call in self.ace.call_args_list:
            self.assertIn("Complete instrumental arrangement", call.args[0]["2"]["inputs"]["tags"])
        self.assertFalse([p for p in self.target.assets.iterdir() if p.is_dir()])

    def test_invalid_pcm_and_truncated_controller_result_never_publish_audio(self):
        def malformed(film, paths, parts, target, seconds):
            target.write_bytes(b"not audio")
        self.assemble.side_effect = malformed
        self.rejected(body(engine="ace"), "sequence_failed")
        self.assertFalse(list(self.target.assets.glob("*.wav")))


if __name__ == "__main__":
    unittest.main()

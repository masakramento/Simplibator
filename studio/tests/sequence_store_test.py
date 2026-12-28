"""Offline sequencer checks. All files and audio are local synthetic fixtures."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from io import BytesIO
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from project_core import WorkspaceError
from sequence_store import SequenceStore


def pcm(channels=2, rate=48000, width=2):
    out = BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(channels)
        file.setsampwidth(width)
        file.setframerate(rate)
        file.writeframes(bytes(rate * channels * width))
    return out.getvalue()


def song():
    return dict(name="Мелодія", bpm=120, beats=128, tracks=[
        dict(id=str(uuid4()), name="Keys", instrument="piano", volume=1, pan=-0.5,
             mute=False, solo=True, clips=[], notes=[dict(at=0.25, duration=0.5, pitch=60, velocity=100)])])


def attach(value, filename):
    value["tracks"].append(dict(id=uuid4().hex, name="Voice", instrument="audio", volume=2, pan=0,
                                mute=False, solo=False, notes=[],
                                clips=[dict(file=filename, at=1.5, duration=1, offset=0.25,
                                            gain=1, fadeIn=0.125, fadeOut=0.125)]))


class SequenceTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.a, self.b = self.store(), self.store()

    def store(self):
        project = uuid4().hex
        path = self.home / project
        path.mkdir()
        return SequenceStore(project, path)

    def call(self, store, action, **kwargs):
        return store.handle(dict(projectId=store.project_id, action=action, **kwargs))

    def save(self, data, revision=0, store=None):
        return self.call(store or self.a, "save", expectedRevision=revision, song=data)

    def test_reopen_history_restore_is_a_new_revision_and_isolation(self):
        empty = dict(revision=0, song=None)
        self.assertEqual(self.call(self.a, "load"), empty)
        self.assertEqual(self.call(self.a, "history"), {"revisions": []})
        first = self.save(song())
        changed = dict(first["song"], bpm=61.5)
        self.save(changed, 1)
        reopened = SequenceStore(self.a.project_id, self.a.root)
        self.assertEqual(self.call(reopened, "load"), dict(revision=2, song=changed))
        self.assertEqual(self.call(reopened, "load", revision=1), first)
        self.assertEqual(self.call(reopened, "load", revision=0), empty)
        self.assertEqual(self.save(first["song"], 2)["revision"], 3)
        history = self.call(self.a, "history")["revisions"]
        self.assertEqual([r["revision"] for r in history], [3, 2, 1])
        self.assertTrue(all(r["created"].endswith("+00:00") for r in history))
        self.assertEqual(self.call(self.b, "load"), empty)
        with self.assertRaises(WorkspaceError):
            self.a.handle(dict(projectId=self.b.project_id, action="save", expectedRevision=3, song=song()))
        with self.assertRaises(WorkspaceError):
            self.call(self.b, "load", revision=1)

    def test_parallel_saves_have_one_winner(self):
        def write(index):
            store = SequenceStore(self.a.project_id, self.a.root)
            try:
                return self.save(dict(song(), name=str(index)), store=store)["revision"]
            except WorkspaceError as exc:
                return exc.code
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertCountEqual(pool.map(write, range(4)), [1] + ["revision_conflict"] * 3)
        self.assertEqual(self.call(self.a, "load")["revision"], 1)

    def test_write_failure_does_not_destroy_original_or_advance_revision(self):
        first = self.save(song())
        with patch("sequence_store.os.fsync", side_effect=OSError), self.assertRaises(WorkspaceError):
            self.save(song(), 1)
        self.assertEqual(self.call(self.a, "load"), first)
        self.assertEqual(self.save(song(), 1)["revision"], 2)

    def test_ffmpeg_info_is_removed_without_changing_samples(self):
        data = pcm()[:-4] + b"\x10\x20\x30\x40"
        tag = b"LIST" + (18).to_bytes(4, "little") + b"INFOISFT" + (6).to_bytes(4, "little") + b"local\0"
        raw = data[:4] + (len(data) + len(tag) - 8).to_bytes(4, "little") + data[8:36] + tag + data[36:]
        name = self.a.import_audio(raw)["file"]
        self.assertEqual(self.a.audio_path(name).read_bytes(), data)
        with self.assertRaises(WorkspaceError):
            self.b.audio_path(name)
        for bad in (raw[:-1], raw[:40] + bytes(4) + raw[44:], raw.replace(b"INFO", b"XXXX"),
                    raw[:40] + (2**32-1).to_bytes(4, "little") + raw[44:]):
            with self.assertRaises(WorkspaceError):
                self.a.import_audio(bad)

    def test_small_audio_tail_keeps_timeline_and_rejects_larger_errors(self):
        value = song()
        attach(value, self.a.import_audio(pcm())["file"])
        event = value["tracks"][-1]["clips"][0]
        event["duration"] = 1.51
        self.assertEqual(self.save(value)["song"], value)
        event["duration"] = 1.512
        with self.assertRaises(WorkspaceError):
            self.save(value, 1)
        self.assertEqual(self.call(self.a, "load")["revision"], 1)

    def test_audio_is_local_and_names_are_opaque(self):
        data = pcm()
        filename = self.a.import_audio(data)["file"]
        self.assertRegex(filename, r"^[a-f0-9]{32}\.wav$")
        self.assertNotEqual(self.a.import_audio(data)["file"], filename)
        self.assertEqual(self.a.audio_path(filename).read_bytes(), data)
        hyphenated = str(uuid4()) + ".wav"
        (self.a.assets / hyphenated).write_bytes(pcm(1))
        value = song()
        for name in (filename, hyphenated):
            self.assertEqual(self.a.audio_path(name).parent, self.a.assets)
            attach(value, name)
            with self.assertRaises(WorkspaceError):
                self.b.audio_path(name)
        self.assertEqual(self.save(value)["song"], value)
        with self.assertRaises(WorkspaceError):
            self.save(value, store=self.b)
        for name in (None, {}, "test.wav", filename + ".txt", filename + ":stream", "../" + filename,
                     str(self.a.assets / filename), filename + "\n", "a" * 31 + ".wav"):
            with self.subTest(name=name), self.assertRaises(WorkspaceError):
                self.a.audio_path(name)

    def test_invalid_or_oversized_pcm_rejected_before_publication(self):
        data = pcm()
        for invalid in (None, b"", data[:-1], data + b"tag", pcm(3), pcm(rate=4000), pcm(width=1),
                        data[:20] + b"\x03" + data[21:], data[:28] + bytes(4) + data[32:]):
            with self.assertRaises(WorkspaceError):
                self.a.import_audio(invalid)
        for name, limit in (("MAX_SECONDS", 0), ("MAX_AUDIO_BYTES", len(data) - 1)):
            with patch("sequence_store." + name, limit), self.assertRaises(WorkspaceError):
                self.a.import_audio(data)
        self.assertEqual(list(self.a.assets.iterdir()), [])

    def test_reject_links_to_foreign_files(self):
        filename = self.b.import_audio(pcm())["file"]
        src = self.b.audio_path(filename)
        for path in (self.a.assets / filename, self.a.folder / "writer.lock"):
            os.link(src, path)
            with self.assertRaises(WorkspaceError):
                self.a.audio_path(filename) if path.name == filename else self.save(song())
            path.unlink()
        self.assertEqual(src.read_bytes(), pcm())

    def test_reject_redirected_asset_directory(self):
        self.a.assets.rmdir()
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(self.b.assets), str(self.a.assets))
        else:
            self.a.assets.symlink_to(self.b.assets, target_is_directory=True)
        with self.assertRaises(WorkspaceError):
            self.a.import_audio(pcm())
        with self.assertRaises(WorkspaceError):
            SequenceStore(self.a.project_id, self.a.root)
        self.assertEqual(list(self.b.assets.iterdir()), [])

    def test_schema_bounds_and_unknown_fields(self):
        value = song()
        attach(value, self.a.import_audio(pcm())["file"])
        for group, bad_values in enumerate((
                dict(name="x"*81, bpm=float("nan"), beats=5.5, extra="x", tracks=value["tracks"]*17),
                dict(id="1", volume=2.1, pan=-1.1, mute=0, solo=1, instrument="shell", extra="x"),
                dict(id="x", at=-1, duration=0, pitch=128, velocity=1.5),
                dict(id="x", at=128, duration=-1, offset=0.9, gain=float("inf"), fadeIn=2, fadeOut=-0.2))):
            for key, bad in bad_values.items():
                sample = deepcopy(value)
                track, audio = sample["tracks"]
                (sample, track, track["notes"][0], audio["clips"][0])[group][key] = bad
                with self.subTest(group=group, key=key), self.assertRaises(WorkspaceError):
                    self.save(sample)
        value["tracks"][1]["id"] = value["tracks"][0]["id"].replace("-", "")
        with self.assertRaises(WorkspaceError):
            self.save(value)
        for revision in (-1, False, None, "../"):
            with self.assertRaises(WorkspaceError):
                self.save(song(), revision)
        self.assertEqual(self.call(self.a, "history"), {"revisions": []})

    def test_note_count(self):
        value = song()
        value["tracks"][0]["notes"] *= 20_000
        self.save(value)
        value["tracks"][0]["notes"].append(value["tracks"][0]["notes"][0])
        with self.assertRaises(WorkspaceError):
            self.save(value, 1)


if __name__ == "__main__":
    unittest.main()

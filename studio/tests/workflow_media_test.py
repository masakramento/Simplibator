"""Offline end-to-end checks using only synthetic FFmpeg signals and temporary projects."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridges
from film_ffmpeg import FFmpegFilm
from peer_media import MediaLibrary
from peer_previews import PreviewStore
from project_core import MediaService, WorkspaceError
from project_storage import LocalWorkspaces, ProjectMedia
from store import Store
import workflow_media
from workflow_core import Job, RECIPES
from workflow_media import LocalLibrary


class WorkflowMediaTests(unittest.TestCase):
    @classmethod
    def ffmpeg(cls, *args):
        return subprocess.run([str(x) for x in (cls.renderer.encoder, "-nostdin", "-v", "error", *args)],
                              cwd=cls.signals, check=True, capture_output=True, timeout=30,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout

    @classmethod
    def setUpClass(cls):
        encoder = bridges.executable("FFmpeg", "ffmpeg.exe") or shutil.which("ffmpeg")
        cls.renderer = FFmpegFilm(encoder)
        if not cls.renderer.probe or not cls.renderer.probe.is_file():
            raise unittest.SkipTest("Local FFmpeg with FFprobe required")
        cls.signals = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        # A time-varying input with exactly 12 frames, plus a silent 6-frame input.
        cls.ffmpeg("-f", "lavfi", "-i", "testsrc2=s=160x96:r=12:d=1",
                   "-f", "lavfi", "-i", "sine=f=440:r=48000:d=1",
                   "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "one.mp4")
        cls.ffmpeg("-f", "lavfi", "-i", "color=black:s=96x160:r=12:d=0.5",
                   "-c:v", "libx264", "-pix_fmt", "yuv420p", "two.mp4")
        cls.ffmpeg("-f", "lavfi", "-i", "sine=f=880:r=48000:d=0.5", "-c:a", "pcm_s16le", "mix.wav")
        # A forced 25-frame GOP puts a safe non-second boundary immediately after frame 24.
        for name, image, frames, tone in [
                ("master", "testsrc2=s=160x96", 72, 440), ("new", "color=red:s=160x96", 47, 880),
                ("unsafe", "color=red:s=160x96", 70, 0), ("other", "color=blue:s=96x160", 47, 0),
                ("different", "color=blue:s=160x96", 47, 0)]:
            audio = ["-f", "lavfi", "-i", f"sine=f={tone}:r=48000:d=3", "-c:a", "aac"] if tone else []
            cls.ffmpeg("-f", "lavfi", "-i", image + ":r=24:d=3", *audio, "-frames:v", frames,
                       "-c:v", "libx264", "-g", 25, "-x264-params", "b-adapt=0:scenecut=0",
                       "-refs", 1 if name == "different" else 3,
                       "-video_track_timescale", 24 if name == "master" else 12288, name + ".mp4")

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.ws = LocalWorkspaces(Store(root / "legacy", root, seed_examples=False), root / "projects", root)
        self.a, self.b = self.ws.create("A", "film"), self.ws.create("B", "game")
        self.store = self.ws.open(self.a.id)[1]
        self.other = self.ws.open(self.b.id)[1]
        self.lib = LocalLibrary(self.a, self.store, self.renderer)
        self.other_lib = LocalLibrary(self.b, self.other, self.renderer)
        self.mobile = MediaLibrary(self.ws, (self.a.id, self.b.id), PreviewStore(self.ws),
                                   tracks=True, games=True)
        self.one, self.two, self.audio = [self.add(self.store, name) for name in ("one.mp4", "two.mp4", "mix.wav")]
        self.foreign = self.add(self.other, "two.mp4")

    def add(self, store, name):
        path = self.signals / name
        with path.open("rb") as stream:
            row = MediaService(ProjectMedia(store)).import_file(stream, path.stat().st_size, name)
        return "import:" + row["revision"]

    def call(self, recipe, *inputs, **options):
        return self.lib.handle(dict(projectId=self.a.id, recipe=recipe, inputs=list(inputs), **options))

    def path(self, key):
        return self.store.media / self.lib.sources()[key]["url"].removeprefix("/media/")

    def result(self, recipe, *keys, **options):
        row = self.call(recipe, *keys, **options)["result"]
        path = self.path(row["key"])
        self.assertEqual(row["size"], path.stat().st_size)
        self.assertEqual(row["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(row["recipe"], recipe)
        self.assertEqual(row["inputs"], list(keys))
        self.assertEqual(row["sources"], [self.lib.sources()[key]["sha256"] for key in keys])
        self.assertTrue(row["key"].startswith("result:"))
        return row["key"], path

    def info(self, path):
        data = self.renderer.inspect(path, self.signals)
        return {s["codec_type"]:s for s in data["streams"]}

    def test_all_recipes_and_private_non_destructive_results(self):
        self.assertEqual(set(RECIPES), {"verify", "phone", "conform", "frame", "sheet", "excerpt",
                                        "assemble", "soundtrack", "extract", "track", "replace-ending", "publisher-preview",
                                        "publisher-preview-audio"})
        originals = {self.path(key): self.path(key).read_bytes() for key in self.lib.sources()}
        untouched = self.other.db.read_bytes()
        before = self.mobile.list()
        verify = self.call("verify", self.one)
        self.assertTrue(verify["verified"])
        self.assertEqual((verify["seconds"], verify["width"], verify["height"], verify["audio"]),
                         (1, 160, 96, "aac"))
        self.assertEqual(len(self.lib.sources()), 3)
        _, phone = self.result("phone", self.one)
        details = self.info(phone)
        self.assertEqual((details["video"]["codec_name"], details["audio"]["codec_name"]), ("h264", "aac"))
        self.assertEqual((details["video"]["width"], details["video"]["height"]), (160, 96))
        _, conform = self.result("conform", self.one)
        self.assertEqual(self.info(conform)["video"]["avg_frame_rate"], "24/1")
        with patch.object(workflow_media, "run", wraps=workflow_media.run) as invoke:
            image, last = self.result("frame", self.one)
        render, = [c.args[0] for c in invoke.call_args_list if "-frames:v" in c.args[0]]
        self.assertEqual(render[render.index("-frames:v")+1], 1)
        self.assertIn("trim=start_frame=11,setpts=PTS-STARTPTS", render)
        self.assertTrue(self.call("verify", image)["verified"])
        rgb = ["-an", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
        decoded = self.ffmpeg("-i", self.path(self.one), *rgb)
        frame_bytes = 160 * 96 * 3
        self.assertEqual(len(decoded), 12 * frame_bytes)
        self.assertNotEqual(decoded[-frame_bytes:], decoded[-2*frame_bytes:-frame_bytes])
        self.assertEqual(self.ffmpeg("-i", last, *rgb), decoded[-frame_bytes:])
        _, sheet = self.result("sheet", self.two)
        still = self.info(sheet)["video"]
        self.assertEqual((still["width"], still["height"]), (1280, 720))
        _, clip = self.result("excerpt", self.one, startMs=250, lengthMs=500)
        self.assertAlmostEqual(float(self.info(clip)["video"]["duration"]), .5, delta=.05)
        _, piece = self.result("excerpt", self.audio, startMs=100, lengthMs=200)
        self.assertAlmostEqual(float(self.info(piece)["audio"]["duration"]), .2, delta=.001)
        _, mix = self.result("soundtrack", self.one, self.audio)
        mixed = self.info(mix)
        self.assertAlmostEqual(float(mixed["audio"]["duration"]), 1, delta=.05)
        samples = self.ffmpeg("-i", mix, "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-")
        self.assertTrue(any(samples[:4000]))
        self.assertFalse(any(samples[12000:15000]))
        extracted, sound = self.result("extract", self.one)
        self.assertEqual(self.info(sound)["audio"]["codec_name"], "pcm_s16le")
        _, track = self.result("track", extracted)
        self.assertEqual(self.info(track)["audio"]["codec_name"], "mp3")
        for path, data in originals.items():
            self.assertEqual(path.read_bytes(), data)
        self.assertEqual(self.other.db.read_bytes(), untouched)
        self.assertEqual(self.mobile.list(), before)
        self.assertFalse(any(row["key"].startswith("result:") for row in self.mobile.list()))
        with self.assertRaises(WorkspaceError):
            self.mobile.video(self.a.id, image)
        self.assertNotIn(image, self.other_lib.sources())

    def test_preview_limits_and_video_only_filter_order(self):
        job = Job(self.a.id, "publisher-preview", (self.one, self.two))

        def options(*seconds):
            streams = [({"width": 640, "height": 360, "duration": str(t)}, None, {}) for t in seconds]
            return workflow_media.operation(job, ["video", "video"], streams)

        for lengths in [(7.99, 6), (8, 5.99), (601, 6), (8, 601)]:
            with self.subTest(lengths=lengths), self.assertRaises(WorkspaceError):
                options(*lengths)
        suffix, args = options(8, 600)
        self.assertEqual(suffix, ".mp4")
        self.assertIn("-an", args)
        self.assertNotIn("-c:a", args)
        graph = args[args.index("-filter_complex")+1]
        self.assertIn("[0:V:0]setpts=PTS-STARTPTS,fps=30,trim=end_frame=240", graph)
        self.assertIn("[1:V:0]setpts=PTS-STARTPTS,fps=30,trim=end_frame=180", graph)
        self.assertIn("[v0][v1]concat=n=2:v=1:a=0", graph)

    def test_publisher_preview_from_ordered_game_revisions_is_private_and_silent(self):
        # Reuse the fixtures with and without audio, including a vertical capture.
        for src, name, seconds in (("one.mp4", "opening.mp4", 9), ("two.mp4", "play.mp4", 6)):
            self.ffmpeg("-stream_loop", -1, "-i", src, "-t", seconds, "-c:v", "libx264", name)
        first, next_clip = (self.add(self.other, name) for name in ("opening.mp4", "play.mp4"))
        untouched = self.store.db.read_bytes()
        before = self.mobile.list()
        sources = self.other_lib.sources()
        clips = [first, next_clip] * 3
        job = dict(projectId=self.b.id, recipe="publisher-preview", inputs=clips)
        for invalid in ([next_clip, first], [first, self.foreign]):
            with self.assertRaises(WorkspaceError) as err:
                self.other_lib.handle(job | {"inputs": invalid})
            self.assertEqual(err.exception.code, "workflow_preview_length")
        self.assertEqual(self.other_lib.sources(), sources)
        result = self.other_lib.handle(job)["result"]
        self.assertEqual(result["inputs"], clips)
        self.assertEqual(result["sources"], [sources[key]["sha256"] for key in clips])
        self.assertEqual(result["clipSeconds"], [8, 6, 6, 6, 6, 6])
        self.assertEqual((result["lengthMs"], result["fps"], result["frames"], result["silent"]),
                         (38000, 30, 1140, True))
        path = self.other.media / result["url"].removeprefix("/media/")
        info = self.info(path)
        self.assertEqual(set(info), {"video"})
        video = info["video"]
        self.assertEqual((video["codec_name"], video["width"], video["height"], video["avg_frame_rate"],
                          int(video["nb_frames"])), ("h264", 1280, 720, "30/1", 1140))
        self.assertEqual(result["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(self.store.db.read_bytes(), untouched)
        self.assertNotIn(result["key"], self.lib.sources())
        self.assertEqual(self.mobile.list(), before)
        for key in set(clips):
            source = self.other.media / sources[key]["url"].removeprefix("/media/")
            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), sources[key]["sha256"])

    def test_gameplay_preview_with_sound_uses_full_ordered_project_clips(self):
        self.ffmpeg("-i", "two.mp4", "-i", "mix.wav", "-map", "0:v", "-map", "1:a", "-c:v", "copy",
                    "-c:a", "aac", "-ar", 44100, "portrait.mp4")
        first, second = [self.add(self.other, name) for name in ("portrait.mp4", "one.mp4")]
        before = self.mobile.list()
        untouched = self.store.db.read_bytes()
        sources = self.other_lib.sources()
        clips = [first, second]
        result = self.other_lib.handle(dict(projectId=self.b.id, recipe="publisher-preview-audio", inputs=clips))["result"]
        self.assertEqual(result["inputs"], clips)
        self.assertEqual(result["sources"], [sources[key]["sha256"] for key in clips])
        self.assertEqual(result["clipSeconds"], [.5, 1])
        self.assertEqual((result["lengthMs"], result["fps"], result["frames"], result["silent"]),
                         (1500, 30, 45, False))
        path = self.other.media / result["url"].removeprefix("/media/")
        info = self.info(path)
        video, audio = info["video"], info["audio"]
        self.assertEqual((video["codec_name"], video["width"], video["height"], video["avg_frame_rate"],
                          int(video["nb_frames"])), ("h264", 1280, 720, "30/1", 45))
        self.assertEqual((audio["codec_name"], audio["sample_rate"], audio["channels"], audio["channel_layout"]),
                         ("aac", "48000", 2, "stereo"))
        self.assertAlmostEqual(float(audio["duration"]), 1.5, delta=.002)
        # Count crossings of the existing test signals away from the AAC splice.
        pcm = self.ffmpeg("-i", path, "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-")
        samples = memoryview(pcm).cast("h")
        for start, expected in [(800, 220), (4800, 110)]:
            crossings = sum(samples[i-1] < 0 <= samples[i] for i in range(start, start+2000))
            self.assertAlmostEqual(crossings, expected, delta=2)
        self.assertEqual(result["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(self.store.db.read_bytes(), untouched)
        self.assertNotIn(result["key"], self.lib.sources())
        self.assertEqual(self.mobile.list(), before)
        for key in clips:
            source = self.other.media / sources[key]["url"].removeprefix("/media/")
            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), sources[key]["sha256"])

    def test_gameplay_preview_requires_synchronized_mp4_tracks(self):
        self.ffmpeg("-i", "one.mp4", "-i", "mix.wav", "-map", "0:v", "-map", "1:a", "-c:v", "copy",
                    "-c:a", "aac", "short-audio.mp4")
        short = self.add(self.store, "short-audio.mp4")
        before = self.lib.sources()
        for key in [self.two, short]:
            with self.assertRaises(WorkspaceError) as err:
                self.call("publisher-preview-audio", self.one, key)
            self.assertEqual(err.exception.code, "workflow_preview_audio")
        with patch.object(self.lib, "sources", return_value={self.one: dict(before[self.one], url="/media/x.webm")}):
            with self.assertRaises(WorkspaceError) as err:
                self.call("publisher-preview-audio", self.one, self.one)
            self.assertEqual(err.exception.code, "workflow_preview_audio")
        self.assertEqual(self.lib.sources(), before)
        stream = dict(start_time="0", duration="301")
        with self.assertRaises(WorkspaceError) as err:
            workflow_media.gameplay_lengths([(stream, stream, {})]*2)
        self.assertEqual(err.exception.code, "workflow_preview_total")
        with self.assertRaises(WorkspaceError):
            workflow_media.gameplay_lengths([(stream, dict(stream, start_time=".9"), {})])

    def test_assembly_order_fps_duration_and_missing_audio(self):
        _, path = self.result("assemble", self.two, self.one)
        data = self.info(path)
        self.assertEqual(data["video"]["avg_frame_rate"], "24/1")
        self.assertEqual(int(data["video"]["nb_frames"]), 36)
        self.assertEqual((data["video"]["width"], data["video"]["height"]), (720, 1280))
        self.assertAlmostEqual(float(data["audio"]["duration"]), 1.5, delta=.04)
        samples = self.ffmpeg("-i", path, "-vn", "-ac", "1", "-ar", "8000", "-f", "s16le", "-")
        self.assertFalse(any(samples[:6000]))
        self.assertTrue(any(samples[10000:18000]))

    def test_replace_ending_keeps_exact_opening_and_entire_soundtrack(self):
        master, new = (self.add(self.store, name) for name in ("master.mp4", "new.mp4"))
        untouched = self.other.db.read_bytes()
        before = self.mobile.list()
        with patch.object(workflow_media, "run", wraps=workflow_media.run) as invoke:
            key, output = self.result("replace-ending", master, new, cutFrame=25)
        writes = [c.args[0] for c in invoke.call_args_list if "-fs" in c.args[0]]
        self.assertEqual(len(writes), 3)
        self.assertTrue(all(cmd[cmd.index("-c")+1] == "copy" for cmd in writes))
        record = self.lib.sources()[key]
        self.assertEqual((record["cutFrame"], record["frames"], record["fps"], record["streamCopy"]),
                         (25, 72, 24, True))
        rgb = ["-an", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
        opening = self.ffmpeg("-i", self.path(master), *rgb)[:25*160*96*3]
        ending = self.ffmpeg("-i", self.path(new), *rgb)
        self.assertEqual(self.ffmpeg("-i", output, *rgb), opening + ending)
        pcm = ["-vn", "-f", "s16le", "-"]
        self.assertEqual(self.ffmpeg("-i", output, *pcm), self.ffmpeg("-i", self.path(master), *pcm))
        for source, name in [(master, "master.mp4"), (new, "new.mp4")]:
            self.assertEqual(self.path(source).read_bytes(), (self.signals / name).read_bytes())
        self.assertEqual(self.other.db.read_bytes(), untouched)
        self.assertEqual(self.mobile.list(), before)
        self.assertNotIn(key, self.other_lib.sources())

    def test_replace_ending_denies_bad_formats_lengths_and_reordered_boundary(self):
        master, new, unsafe, other, different = (self.add(self.store, name + ".mp4")
                                                for name in ("master", "new", "unsafe", "other", "different"))
        for a, b, n, code in [(master, new, 24, "workflow_length"), (master, new, 26, "workflow_length"),
                             (master, unsafe, 2, "workflow_boundary"), (master, other, 25, "workflow_format"),
                             (unsafe, new, 23, "workflow_format"), (master, self.one, 60, "workflow_format"),
                             (master, different, 25, "workflow_format")]:
            with self.subTest(a=a, b=b, n=n), self.assertRaises(WorkspaceError) as err:
                self.call("replace-ending", a, b, cutFrame=n)
            self.assertEqual(err.exception.code, code)
        self.assertFalse(any(key.startswith("result:") for key in self.lib.sources()))

    def test_replace_ending_rejects_packet_changes_before_saving(self):
        master, new = (self.add(self.store, name) for name in ("master.mp4", "new.mp4"))
        original = workflow_media.packets

        def altered(ff, path, work, video):
            stream, rows = original(ff, path, work, video)
            if path.name == "result.mp4" and video == corrupt_video:
                rows.pop()
            return stream, rows

        for corrupt_video in (True, False):
            with patch.object(workflow_media, "packets", altered), self.assertRaises(WorkspaceError) as err:
                self.call("replace-ending", master, new, cutFrame=25)
            self.assertEqual(err.exception.code, "workflow_boundary")
            self.assertFalse(any(key.startswith("result:") for key in self.lib.sources()))

    def test_invalid_requests_and_foreign_revisions_never_reach_encoder(self):
        base = dict(projectId=self.a.id, recipe="phone", inputs=[self.one])
        with patch.object(self.renderer, "source_info", side_effect=AssertionError):
            for change in (dict(projectId=self.b.id), dict(recipe="run"), dict(recipe=["track"]),
                           dict(inputs=[self.foreign]), dict(inputs=["../../private.mp4"]),
                           dict(inputs=[self.audio]), dict(inputs=[]), dict(inputs=[self.one, self.two]),
                           dict(recipe="assemble", inputs=[self.one]*13), dict(recipe="soundtrack", inputs=[self.audio, self.one]),
                           *(dict(recipe="publisher-preview", inputs=keys) for keys in
                             ([self.one], [self.two]*7, [self.one, self.audio], [self.one, self.foreign],
                              [self.one, "../game.mp4"], [self.one, "https://example.invalid/video.mp4"])),
                           dict(recipe="publisher-preview", inputs=[self.one, self.two], command="ffmpeg"),
                           dict(recipe="publisher-preview", inputs=[self.one, self.two], title="Custom title"),
                           dict(recipe="publisher-preview", inputs=[self.one, self.two], lengthMs=99999),
                           *(dict(recipe="publisher-preview-audio", inputs=keys) for keys in
                             ([self.one], [self.one]*7, [self.one, self.foreign], [self.one, self.audio],
                              [self.one, "https://example.invalid/clip.mp4"])),
                           dict(recipe="publisher-preview-audio", inputs=[self.one]*2, command="ffmpeg"),
                           dict(recipe="publisher-preview-audio", inputs=[self.one]*2, lengthMs=500),
                           dict(recipe="excerpt", startMs=True, lengthMs=500),
                           dict(recipe="replace-ending", inputs=[self.one, self.foreign], cutFrame=1),
                           dict(recipe="replace-ending", inputs=[self.one, self.one], cutFrame=1),
                           *(dict(recipe="replace-ending", inputs=[self.one, self.two], cutFrame=n)
                             for n in (False, 1.5, None, "1", 0, -2, 14400)),
                           dict(recipe="replace-ending", inputs=[self.one, self.two], cutFrame=2, lengthMs=3),
                           dict(recipe="replace-ending", inputs=[self.one, self.two]),
                           dict(recipe="verify", cutFrame=1),
                           dict(recipe="excerpt", startMs=0, lengthMs=99), dict(command="unknown")):
                with self.subTest(change=change), self.assertRaises(WorkspaceError):
                    self.lib.handle(base | change)
        with self.assertRaises(WorkspaceError):
            self.call("extract", self.two)
        with self.assertRaises(WorkspaceError):
            self.call("excerpt", self.one, startMs=600, lengthMs=700)
        self.assertEqual(len(self.lib.sources()), 3)

    def test_file_tampering_and_hardlinks_denied(self):
        path = self.path(self.one)
        data = path.read_bytes()
        path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        with self.assertRaises(WorkspaceError):
            self.call("verify", self.one)
        path.write_bytes(data)
        os.link(path, self.other.root / "shared.mp4")
        with self.assertRaises(WorkspaceError):
            self.call("verify", self.one)
        self.assertEqual(len(self.lib.sources()), 3)

    def test_change_during_encode_does_not_publish(self):
        path = self.path(self.one)
        invoke = workflow_media.run
        def substitute(*args):
            result = invoke(*args)
            path.write_bytes((self.signals / "two.mp4").read_bytes())
            return result
        with patch.object(workflow_media, "run", side_effect=substitute), self.assertRaises(WorkspaceError):
            self.call("phone", self.one)
        self.assertEqual(len(self.lib.sources()), 3)

    def test_temporary_input_is_isolated_reused_and_deleted(self):
        source = self.path(self.one)
        before = source.read_bytes()
        observed = []
        invoke = workflow_media.run
        def verify(command, folder, *args):
            paths = [command[i+1] for i, flag in enumerate(command) if flag == "-i"]
            if len(paths) == 2:
                self.assertEqual(paths[0], paths[1])
                self.assertEqual(paths[0].parent, folder)
                self.assertNotEqual(paths[0], source)
                observed.append(paths[0])
                source.write_bytes((self.signals / "two.mp4").read_bytes())
                try:
                    self.assertEqual(paths[0].read_bytes(), before)
                    return invoke(command, folder, *args)
                finally:
                    source.write_bytes(before)
            return invoke(command, folder, *args)
        with patch.object(workflow_media, "run", side_effect=verify):
            _, assembly = self.result("assemble", self.one, self.one)
        self.assertEqual(int(self.info(assembly)["video"]["nb_frames"]), 48)
        self.assertEqual(len(observed), 1)
        self.assertFalse(observed[0].exists())
        with patch("workflow_media.shutil.disk_usage") as capacity, self.assertRaises(WorkspaceError) as error:
            capacity.return_value.free = 1
            self.call("verify", self.one)
        self.assertEqual(error.exception.code, "workflow_space")


if __name__ == "__main__":
    unittest.main()

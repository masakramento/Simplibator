"""Portrait directing, immutable native geometry, and earlier Film compatibility."""

from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from director_core import Plan, Shot, stable_hash
from director_engine import LtxDirector, directed_graph, english_prompt
from director_media import DirectorMedia
from director_storage import DirectorFiles
from film_blocking_templates import example_stories
from film_choreography import draft_shots, preview_transfer
from film_direction_routes import get_direction, post_direction
from project_core import WorkspaceError
from stage_api_worker import shot_result
from stage_graph_rules import derive
from stage_pipeline import StagePipeline
from store import Store


def shot(seconds=2, mode="shorts"):
    return {"id": uuid4().hex, "seconds": seconds, "prompt": "The paper bird rises.", "treatment": mode}


def settings(director, mode, revision=None, provider="builtin"):
    return post_direction(director, "/settings", {"selected": mode, "expectedRevision": revision,
                                                  "profile": {"provider": provider}})


class ShortsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.films = []
        for name in ("one", "two"):
            repository = DirectorFiles(Store(self.root / name, self.root, seed_examples=False))
            self.films.append(SimpleNamespace(scope=name, repo=repository, stages=StagePipeline(name, repository)))

    def test_three_mode_project_reopens_and_keeps_cas_and_film_isolation(self):
        film, other = self.films
        original = settings(film, "film")
        stored = {"selected": "film", "profiles": {key: value for key, value in original["profiles"].items()
                                                  if key != "shorts"}}
        with film.repo.store.connection() as con:
            con.execute("UPDATE film_direction_preferences SET body=? WHERE id=?",
                        (json.dumps(stored), original["revision"]))
        restored = get_direction(film)
        self.assertEqual(restored["revision"], original["revision"])
        self.assertEqual(restored["profiles"]["film"], stored["profiles"]["film"])
        self.assertIn("shorts", restored["profiles"])
        selected = settings(film, "shorts", restored["revision"])
        self.assertNotEqual(selected["revision"], original["revision"])
        timed = post_direction(film, "/settings", {"expectedRevision": selected["revision"], "selected": "shorts",
                                                    "profile": {"seconds": 42, "shotSeconds": 2}})
        self.assertEqual(get_direction(film)["profiles"]["shorts"]["seconds"], 42)
        self.assertEqual(get_direction(other)["profiles"]["shorts"]["seconds"], 30)
        with self.assertRaises(WorkspaceError):
            post_direction(film, "/settings", {"expectedRevision": timed["revision"], "selected": "shorts",
                                               "profile": {"seconds": 181}})
        self.assertEqual(get_direction(film)["profiles"]["shorts"]["provider"], "builtin")
        with self.assertRaises(WorkspaceError):
            settings(film, "film", original["revision"])
        self.assertEqual(get_direction(other)["selected"], "cartoon")
        self.assertIsNone(film.repo.snapshot()[0]["plan"])

    def test_bilingual_example_has_an_immediate_action_and_a_separate_payoff(self):
        params = dict(treatment="shorts", intensity=35, provider="builtin", style="", spans=[(0, 2), (2, 4)])
        for locale in ("uk", "en"):
            params["story"] = example_stories()["shorts"][locale]
            first, last = draft_shots(None, **params)
            self.assertIn("vertical 9:16", first["direction"]["camera"])
            self.assertEqual(first["direction"]["beats"][0]["frame"], 0)
            self.assertIn("wings", first["direction"]["beats"][0]["action"])
            self.assertIn("lifts off", last["prompt"])
            self.assertNotIn("snaps", last["prompt"])
            self.assertIn("Hold the result", last["direction"]["continuity"])
        packet = preview_transfer(None, **{**params, "provider": "codex"})
        self.assertIn("opening second", packet["parts"][0]["system"])
        self.assertIn("9:16", packet["parts"][0]["system"])
        self.assertTrue(packet["requiresConsent"])

    def test_language_model_keeps_authored_camera_and_portrait_framing(self):
        story = example_stories()["shorts"]["en"]
        params = dict(treatment="shorts", intensity=35, provider="builtin", style="", spans=[(0, 3)], story=story)
        proposal = draft_shots(None, **params)
        proposal[0]["prompt"] = "A crane opens its wings. It lifts into the light. Its shadow follows. Its wings settle."
        proposal[0]["direction"]["camera"] = "Track the crane from a low angle."
        with patch("film_choreography_models.generate", return_value=proposal):
            directed = draft_shots(None, **{**params, "provider": "ollama"})[0]
        self.assertIn("vertical 9:16", directed["prompt"])
        self.assertIn("Track the crane from a low angle.", directed["direction"]["camera"])
        self.assertIn("lower and right", directed["direction"]["camera"])
        self.assertEqual(directed["directionProvenance"]["provider"], "ollama")
        lid = draft_shots(None, **{**params, "treatment": "film", "story": "The baker lifts off the lid."})[0]
        self.assertIn("thumb", lid["direction"]["contact"])

    def test_duration_cap_at_each_input_and_legacy_render_keys(self):
        film, _ = self.films
        rev = settings(film, "shorts")["revision"]
        profile = {"expectedRevision": rev, "style": ""}
        with self.assertRaisesRegex(WorkspaceError, "180 seconds"):
            post_direction(film, "/draft", {**profile, "mode": "story", "seconds": 181, "shotSeconds": 4,
                                            "script": "One cloud changes shape."})
        script = "\n".join(f"{start}-{min(181, start + 4)} | The cloud changes shape." for start in range(0, 181, 4))
        with self.assertRaisesRegex(WorkspaceError, "180 seconds"):
            post_direction(film, "/draft", {**profile, "mode": "timed", "script": script})
        rows = [shot(4) for _ in range(45)]
        raw = {"title": "Vertical", "treatment": "shorts", "shots": rows}
        plan = Plan.parse(raw)
        takes = {s.id: {"id": uuid4().hex} for s in plan.shots}
        cut = plan.cut(takes)
        self.assertEqual((cut.frames, cut.ratio, cut.dimensions), (4320, "9:16", (720, 1280)))
        self.assertGreater(cut.caption_bottom, 150)
        with self.assertRaisesRegex(WorkspaceError, "180 seconds"):
            Plan.parse({**raw, "shots": [*rows, shot(1)]})
        old = shot(2, None)
        classic = Plan.parse({"title": "Legacy", "shots": [old]})
        self.assertEqual(classic.cut({old["id"]: {"id": "take"}}).dimensions, (1280, 720))
        self.assertEqual(classic.shots[0].key(""), stable_hash(
            ["ltx25-director-576-v1", "", 2, old["prompt"], None, None, None]))
        self.assertNotEqual(classic.shots[0].key(""), Shot.parse({**old, "treatment": "shorts"}).key(""))

    def test_both_native_passes_keep_frame_geometry_across_guide_variants(self):
        weights = {role: role for role in ("transformer", "encoder", "video_vae", "audio_vae", "upscaler")}
        for first, last in ((None, None), ("first.png", None), ("first.png", "last.png")):
            graph = directed_graph("A bird rises.", 42, "Test", 48, first, last, weights=weights, treatment="shorts")
            self.assertEqual(graph["356"]["inputs"], {"width": 288, "height": 512, "length": 49, "batch_size": 1})
            self.assertEqual(graph["348"]["class_type"], "LTXVLatentUpsampler")
            self.assertEqual(graph["366"]["inputs"]["frames_number"], 49)
            changed = deepcopy(graph)
            changed["356"]["inputs"]["height"] = 160
            with self.assertRaises(WorkspaceError):
                derive(graph, changed)
        legacy = directed_graph("A bird rises.", 42, "Test", 48, weights=weights)
        self.assertEqual(legacy["356"]["inputs"]["height"], 160)
        self.assertIn("vertical 9:16", english_prompt("", "The paper bird rises.", 48, "shorts"))
        self.assertNotIn("animated shot", english_prompt("", "The paper bird rises.", 48, "shorts"))

    def test_wrong_take_orientation_and_hosted_template_fail_before_publication_and_transfer(self):
        source = self.root / "source.mp4"
        video = {"codec_name": "h264", "nb_frames": "49", "avg_frame_rate": "24/1", "width": 576, "height": 320}
        media = DirectorMedia(SimpleNamespace(source_info=lambda *_: {source: (video, {"codec_name": "aac"}, {})}))
        with self.assertRaises(WorkspaceError):
            media.inspect_take(source, 48, self.root, expected_size=(576, 1024))
        with patch.object(media, "frame"):
            self.assertEqual(media.inspect_take(source, 48, self.root)["width"], 576)
        pipeline = self.films[0].stages
        plan = Plan.parse({"title": "Portrait", "treatment": "shorts", "shots": [shot()]})
        pipeline.settings["video"]["template"] = "ltx-api"
        director = SimpleNamespace(shot_rows=lambda *_: [{"state": "pending"}])
        with self.assertRaisesRegex(WorkspaceError, "portrait"):
            pipeline.affected(director, "render", plan, {}, None)
        self.assertEqual(pipeline.affected(director, "export", plan, {}, None), [])
        pipeline.settings["video"]["template"] = "cog-api"
        self.assertEqual(pipeline.affected(director, "render", plan, {}, None), list(plan.shots))

    def test_scoped_cog_worker_preserves_short_geometry_and_native_prompt(self):
        for verbatim in (True, False):
            prompt = "A paper bird rises."
            data = {"prompt": prompt, "style": "", "seconds": 1, "seed": 84, "treatment": "shorts", "verbatim": verbatim}
            if not verbatim:
                data["sourcePrompt"] = prompt
            with patch.object(LtxDirector, "available"), patch.object(LtxDirector, "render", return_value={}) as render:
                shot_result(data, {}, self.root)
            source = render.call_args.args[2]
            self.assertEqual(source.treatment, "shorts")
            self.assertEqual(source.bound_prompt("") or source.prompt, prompt)


if __name__ == "__main__":
    unittest.main()

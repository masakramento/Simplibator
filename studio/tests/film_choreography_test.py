"""Portable choreography contracts, timecode, original characters and review-before-transfer."""

import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from film_blocking_templates import example_stories, handoff_example
from film_choreography import draft_shots, preview_transfer, sentences
from project_core import WorkspaceError


class ChoreographyTest(unittest.TestCase):
    def data(self, treatment="cartoon", provider="builtin", **kwargs):
        return {
            "treatment": treatment,
            "intensity": 82,
            "provider": provider,
            "story": example_stories()[treatment]["en"],
            "style": "",
            "spans": [(0, 2), (2, 4)],
            **kwargs,
        }

    def test_half_second_exchanges_across_shots_and_preserves_handed_contact(self):
        params = self.data(story=handoff_example()["uk"])
        rows = draft_shots(None, **params)
        beats = [(i * 48 + b["frame"], b["action"]) for i, r in enumerate(rows) for b in r["direction"]["beats"]]
        first = next(t for t, a in beats if "takes the full weight" in a)
        returned = next(t for t, a in beats if "takes back" in a)
        self.assertEqual(returned - first, 12)
        self.assertTrue(first < 48 <= returned)
        self.assertIn("Miri", rows[0]["prompt"])
        self.assertIn("Tavi", rows[1]["prompt"])
        self.assertIn("thumb", rows[0]["prompt"])
        self.assertIn("half a second", rows[1]["prompt"])
        self.assertIn("smear", " ".join(s for t, s in beats))
        for row in rows:
            self.assertTrue(4 <= len(sentences(row["prompt"])) <= 8)
            self.assertEqual(len(row["id"]), 32)
            frames = [b["frame"] for b in row["direction"]["beats"]]
            self.assertEqual(frames, sorted(set(frames)))

    def test_film_preserves_physical_action_and_clip_uses_local_vocal_and_rest_frames(self):
        film = draft_shots(
            None, **self.data("film", intensity=100, spans=[(0, 4)], story=example_stories()["film"]["uk"])
        )[0]
        self.assertIn("shoe", film["direction"]["contact"])
        self.assertNotRegex(film["prompt"].lower(), r"smear|cake|cartoon")
        cues = [
            {"kind": "lyric", "start": 1.5, "end": 2.5, "text": "Я тут"},
            {"kind": "rest", "start": 3, "end": 4, "text": ""},
        ]
        rows = draft_shots(None, **self.data("clip", cues=cues))
        self.assertIn("Я тут", rows[0]["caption"])
        self.assertIn(36, [b["frame"] for b in rows[0]["direction"]["beats"]])
        beats = {b["frame"]: b["action"] for b in rows[1]["direction"]["beats"]}
        self.assertIn("Я тут", beats[0])
        self.assertIn("lips", beats[24])
        instrument = draft_shots(
            None,
            **self.data(
                "clip",
                story="The blue paper shapes rotate in time.",
                cues=[{"kind": "beat", "start": 2, "end": 2.1}],
                spans=[(0, 4)],
            ),
        )[0]
        self.assertNotRegex(instrument["prompt"].lower(), r"\b(?:mouth|vocals?|sing|singer|lips?)\b")
        self.assertEqual(instrument["direction"]["contact"], "")

    def test_unchanged_shot_ids_captions_and_no_automatic_media_in_transfer(self):
        secret = "PRIVATE STUDIO REFERENCE THAT WAS NEVER APPROVED"
        records = [
            {
                "id": "a" * 32,
                "prompt": "The blue toy stands still.",
                "caption": "Ось так.",
                "media": secret,
                "direction": secret,
            },
            {"id": "b" * 32, "prompt": "The blue toy turns around.", "caption": "", "characterDescription": secret},
        ]
        args = self.data("film", "codex", source_rows=records)
        packet = preview_transfer(object(), **args)
        self.assertNotIn(secret, json.dumps(packet))
        self.assertNotIn("a" * 32, json.dumps(packet))
        self.assertTrue(packet["external"])
        self.assertIn("read", packet["parts"][0]["system"].lower())
        with patch("film_choreography_models.generate") as cloud:
            with self.assertRaisesRegex(WorkspaceError, "Approve"):
                draft_shots(object(), **args, consent=False)
            with self.assertRaisesRegex(WorkspaceError, "Approve"):
                draft_shots(object(), **args, consent=True)
            with self.assertRaisesRegex(WorkspaceError, "Approve"):
                draft_shots(object(), **{**args, "style": "A changed style."}, consent=packet["sha256"])
            cloud.assert_not_called()
            filled = draft_shots(None, **{**args, "provider": "builtin"})
            cloud.return_value = filled
            response = draft_shots(object(), **args, consent=packet["sha256"])
            self.assertEqual([r["id"] for r in response], [r["id"] for r in records])
            self.assertEqual(response[0]["caption"], records[0]["caption"])
            self.assertEqual(cloud.call_args.args[2], packet["parts"][0])

    def test_invalid_local_retries_once_and_remote_does_not_substitute_a_planner(self):
        args = self.data(spans=[(0, 3)])
        valid = draft_shots(None, **args)
        with patch("film_choreography_models.generate", side_effect=[[], valid]) as local:
            self.assertEqual(len(draft_shots(None, **{**args, "provider": "ollama"})), 1)
            self.assertEqual(local.call_count, 2)
        with patch("film_choreography_models.generate", return_value=[]) as cloud:
            with self.assertRaisesRegex(WorkspaceError, "one choreography"):
                cloud_args = {**args, "provider": "codex"}
                draft_shots(None, **cloud_args, consent=preview_transfer(None, **cloud_args)["sha256"])
            self.assertEqual(cloud.call_count, 1)

    def test_explicit_timing_is_previewed_and_kept_in_the_generated_plan(self):
        args = self.data(provider="codex", story=handoff_example()["en"])
        packet = preview_transfer(None, **args)
        shots = json.loads(packet["parts"][0]["input"])["shots"]
        pins = [(s["startSeconds"] * 24 + p["frame"], p) for s in shots for p in s["requiredBeats"]]
        self.assertEqual([p["kind"] for t, p in pins], ["handoff", "return"])
        self.assertEqual(pins[1][0] - pins[0][0], 12)
        candidate = draft_shots(None, **self.data("film", story="The tree sways in the wind."))
        with patch("film_choreography_models.generate", return_value=candidate):
            output = draft_shots(None, **args, consent=packet["sha256"])
        for s, r in zip(shots, output):
            actions = {b["frame"]: b["action"] for b in r["direction"]["beats"]}
            for pin in s["requiredBeats"]:
                self.assertEqual(actions[pin["frame"]], pin["action"])

    def test_courier_returns_with_the_cake_on_the_twelfth_frame(self):
        args = self.data(
            story=example_stories()["cartoon"]["uk"], style="Яскрава лялькова анімація.", language="uk"
        )
        rows = draft_shots(None, **args)
        packet = preview_transfer(None, **{**args, "provider": "codex"})
        timed = json.loads(packet["parts"][0]["input"])["shots"]
        pins = [(s["startSeconds"] * 24 + p["frame"], p) for s in timed for p in s["requiredBeats"]]
        self.assertEqual([p["kind"] for f, p in pins], ["exit", "return-with-cake"])
        self.assertEqual(pins[1][0] - pins[0][0], 12)
        self.assertIn("empty-handed", pins[0][1]["action"])
        self.assertIn("carrying the cake tray", pins[1][1]["action"])
        visible = " ".join(r["prompt"] + " " + " ".join(b["action"] for b in r["direction"]["beats"]) for r in rows)
        for word in ("fox", "scarf", "flour", "paws", "Right away"):
            self.assertIn(word, visible)
        self.assertNotIn("finger", visible.lower())
        self.assertIn("Зараз", rows[0]["caption"])
        self.assertEqual(rows[0]["directionProvenance"]["timing"], "authored")

    def test_baker_grip_preserves_side_and_changes_with_treatment(self):
        subject = "The baker grabs the cake tray with her left hand while walking."
        a = draft_shots(None, **self.data("cartoon", story=subject, spans=[(0, 3)], intensity=65))[0]
        b = draft_shots(None, **self.data("film", story=subject, spans=[(0, 3)], intensity=35))[0]
        for x in (a, b):
            for word in ("thumb", "index", "middle", "left hand"):
                self.assertIn(word, x["direction"]["contact"])
        self.assertNotEqual(a["direction"]["performance"], b["direction"]["performance"])
        self.assertIn("anticipation", a["direction"]["performance"])
        self.assertNotIn("anticipation", b["direction"]["performance"])
        cart = draft_shots(
            None, **self.data("film", story="The delivery cart holds the cake tray.", spans=[(0, 3)])
        )[0]
        self.assertNotRegex(cart["direction"]["contact"], r"finger|thumb|hand")

    def test_instrumental_singer_uses_lyrics_as_markers_without_asking_for_mouth_work(self):
        args = self.data(
            "clip",
            clip_preset="instrumental",
            story="The singer looks across the stage.",
            spans=[(0, 3)],
            cues=[{"kind": "lyric", "start": 1, "end": 2, "text": "Sing to me"}],
        )
        shot = draft_shots(None, **args)[0]
        self.assertNotRegex(str(shot["direction"]).lower(), r"mouth|syllable|lips")
        self.assertFalse(shot["caption"])
        public = preview_transfer(None, **{**args, "provider": "codex"})
        self.assertEqual(json.loads(public["parts"][0]["input"])["clipPreset"], "instrumental")
        self.assertIn("section marker", public["parts"][0]["system"])

    def test_even_spacing_uses_only_real_model_action_text_and_declares_provenance(self):
        from film_choreography_models import timed_model_actions

        words = ["Hold the composition.", "The actor steps forward.", "The actor stops.", "The coat settles."]
        model = {"beats": [{"frame": 0, "action": "Shift weight."}, {"frame": 0, "action": "Press the heel down."}]}
        notes, mode = timed_model_actions(model, words, 24)
        self.assertEqual(mode, "distributed-model-actions")
        self.assertEqual(
            notes["beats"],
            [{"frame": 0, "action": "Shift weight."}, {"frame": 23, "action": "Press the heel down."}],
        )
        notes, mode = timed_model_actions({"beats": []}, words, 24)
        self.assertEqual(mode, "distributed-model-sentences")
        self.assertEqual([b["action"] for b in notes["beats"]], words[1:])

    def test_visible_frames_bound_the_last_native_clip_and_every_cue(self):
        args = self.data(
            "clip",
            spans=[(0, 5), (5, 10)],
            visible_frames=[120, 105],
            clip_preset="instrumental",
            story="The blue silhouettes turn to the beat.",
            cues=[{"kind": "beat", "start": 9.25, "end": 9.9, "text": ""}],
        )
        packet = preview_transfer(None, **args)
        last = json.loads(packet["parts"][0]["input"])["shots"][-1]
        self.assertEqual((last["nativeFrames"], last["visibleFrames"], last["frames"]), (120, 105, 105))
        self.assertEqual(last["cues"][0]["last"], 104)
        rendered = draft_shots(None, **args)
        self.assertEqual(rendered[-1]["direction"]["beats"][-1]["frame"], 104)
        with self.assertRaises(WorkspaceError):
            draft_shots(None, **{**args, "visible_frames": [120, 140]})

    def test_one_millisecond_tail_has_exactly_one_visible_action(self):
        args = self.data(
            "clip",
            spans=[(0, 4), (4, 5)],
            visible_frames=[96, 1],
            clip_preset="instrumental",
            story="The blue silhouettes turn to the beat.",
        )
        packet = preview_transfer(None, **args)
        last = json.loads(packet["parts"][0]["input"])["shots"][-1]
        self.assertEqual((last["nativeFrames"], last["visibleFrames"]), (24, 1))
        schema = packet["parts"][0]["responseSchema"]["properties"]["shots"]["items"]["properties"]["direction"]
        self.assertEqual(schema["properties"]["beats"]["minItems"], 1)
        rows = draft_shots(None, **args)
        self.assertEqual([b["frame"] for b in rows[-1]["direction"]["beats"]], [0])
        from film_choreography_models import timed_model_actions

        notes, source = timed_model_actions({"beats": [{"frame": 9, "action": "Finish turning."}]}, [], 1)
        self.assertEqual(notes["beats"], [{"frame": 0, "action": "Finish turning."}])

    def test_every_provider_keeps_the_authors_specific_grip_and_respects_absent_contact(self):
        exact = "Right thumb on the upper rim, index and middle fingers tucked under it."
        source = "The baker grabs the cake tray. " + exact
        base = self.data("film", story="The tree sways in the wind.", spans=[(0, 4)])
        answer = draft_shots(None, **base)
        self.assertEqual(answer[0]["direction"]["contact"], "")
        for provider in ("builtin", "ollama", "codex"):
            args = self.data("film", provider, story=source, spans=[(0, 4)])
            with patch("film_choreography_models.generate", return_value=answer):
                rows = draft_shots(None, **args, consent=preview_transfer(None, **args)["sha256"])
            self.assertEqual(rows[0]["direction"]["contact"], exact)
            self.assertIn("Right thumb", rows[0]["prompt"])

    def test_alignment_preserves_a_single_courier_return_and_does_not_redesign_the_scarf(self):
        args = self.data(provider="ollama", spans=[(0, 4)])
        bad = draft_shots(None, **{**args, "provider": "builtin"})
        bad[0]["prompt"] = (
            "The fox in the red scarf stands in a wide view. The courier finds the cake in the middle of the frame. "
            "The fox bursts back carrying the cake. The fox places the cake tray on the ground and then bursts back."
        )
        with patch("film_choreography_models.generate", return_value=bad):
            shot = draft_shots(None, **args)[0]
        self.assertNotIn("red scarf", shot["prompt"])
        self.assertNotIn("on the ground", shot["prompt"])
        self.assertIn("empty-handed", shot["prompt"])
        self.assertEqual(shot["prompt"].lower().count("bursts back"), 1)
        self.assertIn("paws", shot["prompt"])
        self.assertEqual(shot["directionProvenance"]["timing"], "authored")

    def test_instrumental_enforces_the_master_when_a_model_invents_articulation(self):
        args = self.data(
            "clip",
            "ollama",
            story="The singer tilts toward the audience.",
            spans=[(0, 2)],
            clip_preset="instrumental",
        )
        bad = draft_shots(None, **{**args, "provider": "builtin"})
        bad[0]["prompt"] = (
            "Hold the singer in frame. She sings a line. Her lips articulate the words. The singer turns to the crowd."
        )
        bad[0]["caption"] = "Invented sung line."
        bad[0]["direction"]["beats"][0]["action"] = "Articulate the first syllable."
        with patch("film_choreography_models.generate", return_value=bad):
            shot = draft_shots(None, **args)[0]
        self.assertNotRegex(shot["prompt"].lower(), r"\bsings?\b|lips|syllab")
        self.assertIn("singer", shot["prompt"])
        self.assertEqual(shot["caption"], "")
        self.assertNotIn("syllable", shot["direction"]["beats"][0]["action"])

    def test_input_limits_and_untranslated_builtin_requests_are_honest(self):
        for changes in (
            {"spans": [(0, 3), (4, 7)]},
            {"spans": [(0, 9)]},
            {"intensity": True},
            {"cues": [{"kind": "lyric", "start": -1, "end": 1, "text": "x"}]},
            {"source_rows": [{}, {"id": "secret/path"}]},
        ):
            with self.subTest(changes=changes), self.assertRaises(WorkspaceError):
                draft_shots(None, **self.data(**changes))
        for source in ("Дуб хилиться до струмка.", "Die Eiche neigt sich zum Bach."):
            with self.subTest(source=source), self.assertRaisesRegex(WorkspaceError, "local Ollama"):
                draft_shots(None, **self.data("film", story=source))


if __name__ == "__main__":
    unittest.main()

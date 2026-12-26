"""Integration tests for author input, cost planning and emitted native directions."""
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from core import generate_omni_reel as engine
from core.omni_events import resolve_event, tokens
from core.omni_prompt import prepare
from core.omni_safety_linter import lint_scene
from core.omni_timing import TimingError
from core.studio_common import ROOT, StudioError, read_json, save_json


def sample(**changes):
    m = read_json(ROOT / engine.SAMPLE)
    m["schema_version"] = "omni-2.3.1"
    s = m["scenes"][0]
    m["scenes"] = [s]
    s.pop("end_tail_sec")
    if "dialogue_turns" in changes:
        for field in ("speaker", "dialogue", "tts_text"):
            s.pop(field)
    if "dialogue" in changes and "tts_text" not in changes:
        s.pop("tts_text")
    s.update(changes)
    return m


def shot(**changes):
    return prepare(sample(**changes))["scenes"][0]


def exchange():
    return [dict(speaker="romanbhau", dialogue="Bhai, ee thaali amma ki hai!",
                 vocal_direction="Whisper, stress the last word.", emphasis_words=["amma"]),
            dict(speaker="kodibhai", dialogue="Achha! Ab yaad aaya?", pause_before_sec=.35,
                 vocal_direction="Start quiet, finish triumphant.", emotion_to="relieved")]


def response(**changes):
    cue = dict(character="kodibhai", speaker="romanbhau", trigger_phrase="amma ki hai",
               reaction="Eyes widen briefly.", delay_sec=.15)
    return [dict(cue, **changes)]


class Timing(unittest.TestCase):
    def test_timing_hard_failure_preserves_line(self):
        m = sample(dialogue=" ".join(["babua"]*33), duration_sec=13)
        before = json.dumps(m)
        with self.assertRaisesRegex(TimingError, "33 spoken words.*13s.*17s.*15s") as caught:
            prepare(m)
        self.assertEqual(caught.exception.timing["status"], "BLOCKED")
        self.assertEqual(json.dumps(m), before)
        m["scenes"][0].pop("duration_sec")
        with self.assertRaises(TimingError):
            prepare(m)
        m["schema_version"] = "omni-2.3"
        self.assertIn("word budget", prepare(m)["warnings"][0])

    def test_exact_spoken_source_and_multilingual_counts(self):
        self.assertEqual(tokens("अरे… बबुआ! Kahe, रे?"), ["अरे", "बबुआ", "kahe", "रे"])
        s = shot(dialogue="A longer transcription than the voice", tts_text="अरे बबुआ!")
        self.assertEqual(s["_timing"]["words"], 2)
        self.assertEqual(s["seconds"], 3)
        self.assertEqual(s["prompt"].count("अरे बबुआ!"), 1)
        self.assertNotIn("transcription", s["prompt"])

    def test_slow_delivery_and_speed_hold(self):
        standard = shot(dialogue="बबुआ " * 10)
        slow = shot(dialogue="बबुआ " * 10, delivery_style="emotional")
        self.assertGreater(slow["seconds"], standard["seconds"])
        held = shot(dialogue="अरे बबुआ!", reaction_hold_sec=2., speed_multiplier=1.15)
        self.assertEqual(held["seconds"], 4)
        self.assertAlmostEqual(held["_timing"]["estimated_edited_sec"], 4/1.15, places=3)
        with self.assertRaises(StudioError):
            shot(speed_multiplier=1.5)
        with self.assertRaises(StudioError):
            prepare(dict(sample(), delivery_rates={"natural": 100}))

    def test_silent_and_preallocated_post_action(self):
        s = shot(speaker=None, dialogue="", action_type="reaction", action_seconds=5)
        self.assertEqual(s["seconds"], 5)
        self.assertEqual(s["_timing"]["speaker_count"], 0)
        self.assertIn("No dialogue", s["prompt"])
        with self.assertRaises(TimingError):
            shot(dialogue="अरे बबुआ!", duration_sec=3, post_speech_action=True, action_seconds=3)
        s = shot(dialogue="अरे बबुआ!", beat="punchline", reaction_action="Lift one eyebrow slowly.")
        self.assertEqual(s["_timing"]["hold_sec"], 1.)
        self.assertIn("Lift one eyebrow slowly", s["prompt"])

    def test_pause_triggers_and_character_binding(self):
        s = shot(dialogue_turns=exchange(), reaction_cues=response(), shot_type="over_the_shoulder")
        self.assertEqual(s["_shot"], "medium_two_shot")
        self.assertEqual(s["seconds"], 8)
        self.assertIn("words 4–6", s["prompt"])
        self.assertIn("Stress spoken word numbers 4", s["prompt"])
        self.assertIn("pause 0.35s", s["prompt"])
        self.assertIn("RIGHT Kodibhai keeps mouth firmly closed", s["prompt"])
        self.assertIn("LEFT Romanbhau keeps mouth firmly closed", s["prompt"])
        self.assertEqual(s["prompt"].count("amma ki hai"), 1)
        self.assertLess(s["prompt"].index("Bhai,"), s["prompt"].index("Achha!"))
        self.assertEqual(s["_state"]["characters"]["kodibhai"]["emotion"], "relieved")
        self.assertAlmostEqual(s["_events"][0]["at_sec"], .3 + 6/2.2, places=3)
        with self.assertRaises(TimingError):
            shot(dialogue_turns=exchange(), duration_sec=5)

    def test_unknown_duplicate_and_unsafe_triggers(self):
        for change in ({"trigger_phrase": "wrong"}, {"turn": 2}, {"speaker": "kodibhai"},
                       {"character": "gatar"}, {"delay_sec": 1.}, {"reaction": "add crowds"},
                       {"reaction": "attack"}, {"occurrence": True}):
            with self.subTest(change=change), self.assertRaises(StudioError):
                shot(dialogue_turns=exchange(), reaction_cues=response(**change))
        with self.assertRaisesRegex(StudioError, "occurrence"):
            shot(dialogue="Ae bhai, ae bhai!", reaction_cues=response(trigger_phrase="ae bhai"))
        s = shot(dialogue="Ae bhai, ae bhai!",
                 reaction_cues=response(trigger_phrase="ae bhai", occurrence=2))
        self.assertIn("words 3–4", s["prompt"])
        s["reaction_cues"][0]["reaction"] = "add music"
        with self.assertRaises(StudioError):
            lint_scene(s, sample()["prop_locks"])

    def test_authored_and_measured_cues(self):
        cue = dict(type="punch_in", trigger="dialogue_word", turn=1, phrase="amma", delay_sec=.1)
        s = shot(dialogue_turns=exchange(), camera_fx=cue, event_times={"prop_contact": 2.4},
                 bgm_freeze_drop=dict(trigger="prop_contact", duration_sec=.8))
        self.assertEqual(resolve_event(s, dict(trigger="prop_contact")), (2.4, "authored_prop_contact"))
        self.assertEqual(resolve_event(s, cue)[1], "estimated_word_end")
        s["_alignment"] = {"words": [dict(start=n*.5, end=n*.5+.3) for n in range(10)]}
        stamp, source = resolve_event(s, cue)
        self.assertEqual(source, "measured_word_end")
        self.assertAlmostEqual(stamp, 1.9)
        self.assertEqual(resolve_event(s, dict(trigger="turn_start", turn=2))[0], 3.)
        self.assertEqual(resolve_event(s, dict(trigger="turn_end", turn=2))[0], 4.8)

    def test_shot_conflicts_and_edit_only_cache(self):
        stable = shot(stable_camera=True, camera_fx="none")
        self.assertEqual(stable["camera_fx"], [])
        self.assertIn("locked off", stable["prompt"])
        for options in (dict(stable_camera=True, camera_fx="punch_in"),
                        dict(camera_fx="unclear"), dict(camera_fx={"type": "punch_in", "at_sec": 14}),
                        dict(camera_fx={"type": "punch_in", "trigger": "speech_end", "at_sec": 1}),
                        dict(camera_fx={"type": "punch_in", "target_character": "gatar"}),
                        dict(emphasis_words=["missing"])):
            with self.subTest(options=options), self.assertRaises(StudioError):
                shot(**options)
        self.assertEqual(shot(shot_type="85mm", prop_focus=True)["_shot"], "medium_two_shot")
        local = shot(camera_fx="none", bgm_mood="tense", bgm_freeze_drop=True)
        self.assertEqual(shot()["prompt"], local["prompt"])
        self.assertNotEqual(local["prompt"], shot(vocal_direction="Lower the pitch.")["prompt"])

    def test_running_and_silent_chase(self):
        options = dict(runner="kodibhai", travel_direction="left_to_right", action_type="running_dialogue",
                       shot_type="diagonal_track", emotion="panicked",
                       visual_prompt="Romanbhau follows Kodibhai down the dusty lane with a scowl. "
                       "Kodibhai glances back briefly with worried eyes while both keep sprinting past the old bamboo fence with grounded strides.")
        for extra in (dict(dialogue="Aage dekh babua!"), dict(dialogue_turns=exchange())):
            s = shot(**options, **extra)
            self.assertIn("Keep running", s["prompt"])
            self.assertEqual(s["_timing"]["turns"][0]["profile"], "breathless")
            self.assertEqual(s["speed_multiplier"], 1.)
        for change in ({"shot_type": "side_profile_track"}, {"runner": "romanbhau"},
                       {"stable_camera": True}, {"action_type": "chase"}):
            with self.subTest(change=change), self.assertRaises(StudioError):
                shot(**dict(options, **change))
        m = sample(**dict(options, action_type="chase", speaker=None, dialogue="", shot_type="side_profile_track"))
        second = sample(**options, dialogue_turns=exchange())["scenes"][0]
        second.update(scene_id=2, background_crop_mode="crop_b")
        m["scenes"].append(second)
        self.assertEqual(prepare(m)["scenes"][1]["action_type"], "running_dialogue")
        second["travel_direction"] = "right_to_left"
        second["runner"] = "romanbhau"
        with self.assertRaises(StudioError):
            prepare(m)


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("network")))
        self.generate = self.enterContext(patch.object(engine.omni_client, "generate_clip"))
        self.send = self.enterContext(patch.object(engine, "deliver"))
        self.log = self.enterContext(redirect_stdout(StringIO()))

    def tearDown(self):
        self.generate.assert_not_called()
        self.send.assert_not_called()

    def test_hard_failure_writes_blocked_evidence(self):
        for m, check in ((sample(dialogue="बबुआ " * 33, duration_sec=13), "dialogue_timing"),
                         (sample(continuity_from_prev=True), "continuity"),
                         (sample(), "budget")):
            manifest = self.root / "manifest.json"
            save_json(manifest, m)
            args = engine.parse_args(["--dry-run", "--max-cost-usd", "0.01"])
            with patch.object(engine, "project_path", return_value=manifest), self.assertRaises(StudioError):
                engine.execute(args, self.root)
            plan = read_json(self.root / "plan.json")
            self.assertEqual(plan["checks"][check], "BLOCKED")
            self.assertNotIn("FULL PREFLIGHT PASS", self.log.getvalue())

    def test_timing_rejected_before_paid_submission_even_with_authorization_mock(self):
        manifest = self.root / "manifest.json"
        save_json(manifest, sample(dialogue="बबुआ " * 33, duration_sec=13))
        args = engine.parse_args(["--run-mode", "full_paid"])
        with patch.object(engine, "authorize"), patch.object(engine, "project_path", return_value=manifest):
            with self.assertRaises(TimingError):
                engine.execute(args, self.root)

    def test_new_template_offline_and_under_cap(self):
        path = "reels/template_omni_v231.json"
        engine.execute(engine.parse_args(["--dry-run", "--manifest", path]), self.root)
        plan = read_json(self.root / "plan.json")
        self.assertEqual(plan["schema_version"], "omni-2.3.1")
        self.assertEqual(plan["checks"]["dialogue_timing"], "PASS")
        self.assertLessEqual(float(plan["estimated_usd"]), 8.)
        self.assertEqual(plan["checks"]["creative_review"], "REVIEW_REQUIRED")
        self.assertTrue(any(x["depends_on"] for x in plan["shots"]))
        self.assertTrue(any(x["action"] == "running_dialogue" for x in plan["shots"]))

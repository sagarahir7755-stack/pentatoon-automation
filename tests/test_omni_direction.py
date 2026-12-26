"""Offline v2.3 dialogue, continuity, moderation and planning contracts."""
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from core import generate_omni_reel as engine
from core.omni_prompt import DRY_AUDIO, NO_TEXT, prepare
from core.omni_safety_linter import lint_scene
from core.studio_common import ROOT, StudioError, read_json, save_json


SAMPLE = read_json(ROOT / engine.SAMPLE)
DNA = read_json(ROOT / "config/character_dna.json")["characters"]


def conversation():
    m = deepcopy(SAMPLE)
    m["schema_version"] = "omni-2.3"
    m["scenes"] = m["scenes"][:1]
    scene = m["scenes"][0]
    for key in ("speaker", "dialogue", "tts_text"):
        scene.pop(key)
    scene.update(
        duration_sec=9,
        vocal_direction="Build tension slowly, then pause for the reveal.",
        dialogue_turns=[
            dict(speaker="kodibhai", dialogue="बबुआ, थाली का किराया कौन देगा?",
                 vocal_direction="Start low and finish with a booming challenge."),
            dict(speaker="romanbhau", dialogue="अरे, ये तो मेरी ही थाली है!",
                 pause_before_sec=.35, vocal_direction="Panicked, then nearly tearful on the last word."),
        ])
    return m


class DirectionTests(unittest.TestCase):
    def test_same_shot_voices_and_closed_mouth_roles_reverse(self):
        m = conversation()
        m["scenes"][0]["shot_type"] = "over_the_shoulder"
        scene = prepare(m)["scenes"][0]
        self.assertEqual([p.name for p in scene["references"]],
                         ["village_bg.png", "romanbhau.png", "kodibhai.png"])
        prompt = scene["prompt"]
        for phrase in ("One continuous 9s", "No internal cuts", "No overlap", "by 8.25s",
                       "exactly once", "Hindi with light Bhojpuri inflection", DRY_AUDIO, NO_TEXT,
                       scene["vocal_direction"], "overrides baseline pace", "medium two-shot"):
            self.assertIn(phrase, prompt)
        self.assertNotIn("listener mouth hidden", prompt)
        self.assertNotIn("No dialogue or vocalization", prompt)
        before, body = prompt.split("Turn 1.")
        first, second = body.split("Turn 2.")
        self.assertNotIn("silent reactive listening", before)
        self.assertIn("Pause 0.35s", second)
        for part, active, silent, turn in zip(
                [first, second], ["RIGHT Kodibhai", "LEFT Romanbhau"],
                ["LEFT Romanbhau", "RIGHT Kodibhai"], scene["dialogue_turns"]):
            self.assertIn(f"Only {active} speaks", part)
            self.assertIn(f"{silent}: mouth firmly closed, zero talking", part)
            self.assertIn("in sync", part)
            self.assertIn(DNA[turn["speaker"]]["voice_dna"], part)
            self.assertIn(turn["vocal_direction"], part)
            self.assertIn(turn["dialogue"], part)
            self.assertEqual(prompt.count(turn["dialogue"]), 1)

    def test_scene_direction_for_legacy_speech_and_one_turn(self):
        m = deepcopy(SAMPLE)
        s = m["scenes"][0]
        direction = "Start softly, then break into a breathless plea."
        s["vocal_direction"] = direction
        before = prepare(m)["scenes"][0]
        self.assertIn(DNA[s["speaker"]]["voice_dna"], before["prompt"])
        self.assertIn(direction, before["prompt"])
        self.assertIn("0.75s", before["prompt"])
        s["dialogue_turns"] = [dict(speaker=s.pop("speaker"), dialogue=s.pop("tts_text"))]
        s.pop("dialogue")
        after = prepare(m)["scenes"][0]
        self.assertEqual(before["prompt"], after["prompt"])
        self.assertEqual(before["seconds"], after["seconds"])

    def test_turn_schema_and_distinct_visible_speakers(self):
        turns = conversation()["scenes"][0]["dialogue_turns"]
        for invalid in (None, [], "two", [None], [{}], [turns[0]] * 2, turns * 2):
            m = conversation()
            m["scenes"][0]["dialogue_turns"] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(StudioError):
                prepare(m)
        for delta in (dict(speaker="absent"), dict(speaker=["romanbhau"]), dict(dialogue=" "),
                      dict(voice_dna="override"), dict(vocal_direction=42),
                      *(dict(pause_before_sec=v) for v in (-.1, True, "1", float("nan"), float("inf"), 9))):
            m = conversation()
            m["scenes"][0]["dialogue_turns"][1].update(delta)
            with self.subTest(change=delta), self.assertRaises(StudioError):
                prepare(m)
        for delta in (dict(speaker="romanbhau"), dict(dialogue="other"), dict(tts_text="other"),
                      dict(shot_type="side_profile_track"), dict(bgm_mood="unexpected")):
            m = conversation()
            m["scenes"][0].update(delta)
            with self.subTest(change=delta), self.assertRaises(StudioError):
                prepare(m)
        with patch("core.omni_prompt.approved_hindi_profile", side_effect=[True, False]), \
                self.assertRaisesRegex(StudioError, "locked Hindi profile"):
            prepare(conversation())

    def test_turn_and_direction_safety_before_submission(self):
        prepared = prepare(conversation())
        scene, locks = prepared["scenes"][0], prepared["prop_locks"]
        lint_scene(scene, locks)
        for index in (0, 1):
            for key, bad in (("dialogue", "हमला"), ("vocal_direction", "add music"),
                             ("vocal_direction", "bad@outside"), ("dialogue", "लड्डू")):
                s = deepcopy(scene)
                s["dialogue_turns"][index][key] = bad
                with self.subTest(index=index, key=key), self.assertRaises(StudioError):
                    lint_scene(s, locks)
        for key, bad in (("entry_continuity", "A crowd gathers."), ("exit_state", 'A sign reads "Hello"'),
                         ("prop_state", "Reference 3 changes."), ("emotional_state", "attack"),
                         ("vocal_direction", "Offscreen voice"), ("vocal_direction", ""),
                         ("visual_prompt", scene["visual_prompt"] + " " + scene["dialogue_turns"][1]["dialogue"])):
            m = conversation()
            m["scenes"][0][key] = bad
            with self.subTest(key=key), self.assertRaises(StudioError):
                prepare(m)

    def test_continuity_carries_only_to_matching_staging_and_respects_explicit_entry(self):
        m = deepcopy(SAMPLE)
        first, second = m["scenes"][:2]
        state = dict(entry_continuity="Elbows bent.", prop_state="Plate at waist level.",
                     emotional_state="Growing alarm.", exit_state="Left hand rests on hip.")
        first.update(state)
        second["continuity_from_prev"] = True
        a, b = prepare(m)["scenes"][:2]
        self.assertIn("CONTINUITY", a["prompt"])
        self.assertIn("\n".join(f"{k}: {v}" for k, v in state.items()), a["prompt"])
        self.assertIn("entry_continuity: " + first["exit_state"], b["prompt"])
        self.assertIn("Reference 4 = previous final frame", b["prompt"])
        self.assertNotIn("entry_continuity", second)
        second["entry_continuity"] = "Right hand held low."
        self.assertIn(second["entry_continuity"], prepare(m)["scenes"][1]["prompt"])
        second.pop("entry_continuity")
        second.update(continuity_from_prev=False, background="village_bg4.png")
        self.assertNotIn(first["exit_state"], prepare(m)["scenes"][1]["prompt"])

    def test_location_advisory_never_overrides_lighting(self):
        m = deepcopy(SAMPLE)
        m["scenes"][1]["background"] = "village_bg3.png"
        default = prepare(m)
        self.assertIs(default["allow_location_changes"], False)
        self.assertIn("Background changes at scenes 2, 3", default["warnings"][0])
        m["allow_location_changes"] = True
        self.assertEqual(prepare(m)["warnings"], [])
        m["scenes"][1]["background"] = "village_bg2.png"
        with self.assertRaisesRegex(StudioError, "lighting_lock"):
            prepare(m)
        with self.assertRaises(StudioError):
            prepare(dict(SAMPLE, allow_location_changes=1))

    def test_auto_duration_counts_both_lines_and_pauses(self):
        m = conversation()
        s = m["scenes"][0]
        s.pop("duration_sec")
        self.assertEqual(prepare(m)["scenes"][0]["seconds"], 8)
        s["dialogue_turns"][0]["pause_before_sec"] = 1.5
        self.assertEqual(prepare(m)["scenes"][0]["seconds"], 10)
        s["dialogue_turns"][1]["dialogue"] = "बबुआ " * 34
        prepared = prepare(m)
        self.assertEqual(prepared["scenes"][0]["seconds"], 15)
        self.assertIn("40 words, 1.85s pauses", prepared["warnings"][0])

    def test_real_offline_plan_reports_cramped_turns_without_extra_requests(self):
        m = conversation()
        m["scenes"][0].update(duration_sec=5, bgm_mood="twist_silence", bgm_freeze_drop=True)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=True), \
                patch("socket.socket.connect", side_effect=AssertionError("Network disabled")), \
                patch.object(engine.omni_client, "generate_clip") as provider, redirect_stdout(StringIO()) as log:
            folder = Path(tmp)
            manifest = folder / "dialogue.json"
            save_json(manifest, m)
            args = engine.parse_args(["--dry-run", "--manifest", "reels/dialogue.json"])
            with patch.object(engine, "project_path", return_value=manifest):
                engine.execute(args, folder)
            plan = read_json(folder / "plan.json")
            self.assertEqual((len(plan["shots"]), plan["seconds"], plan["estimated_usd"]), (1, 5, "0.39"))
            self.assertIn("13 words, 0.35s pauses", plan["warnings"][0])
            self.assertIn("WARN Scene 1 word budget", log.getvalue())
            self.assertIn("FULL PREFLIGHT PASS", log.getvalue())
            provider.assert_not_called()

"""Reel memory tests. No providers, credentials or model weights."""
from copy import deepcopy
import json
import unittest

from core.omni_direction import staging
from core.omni_state import StateTracker
from core.omni_safety_linter import lint_scene
from core.studio_common import ROOT, read_json, StudioError

SAMPLE = read_json(ROOT / 'reels/omni_smoke.json')


def shot(sid, cast=("romanbhau", "kodibhai"), props=("steel_plate",), **overrides):
    sides = ["CENTER"] if len(cast) == 1 else ["LEFT", "RIGHT"]
    s = dict(scene_id=sid, cast=list(cast), screen_positions=dict(zip(cast, sides)),
             public_names={k: k.title() for k in cast}, background="village_bg.png",
             visual_prompt="Eyebrows lift.", action_type="reaction", shot_type="medium_two_shot",
             emotion="normal", props=list(props))
    s.update(overrides)
    return s


class TestReelMemory(unittest.TestCase):
    def setUp(self):
        self.tracker = StateTracker()
        self.warnings = []
        self.first = shot(1, character_state={
            "romanbhau": {"left_hand": "grips rope", "posture": "crouching", "gaze_target": "kodibhai",
                          "held_props": ["steel_plate"], "emotion": "suspicious", "emotion_intensity": .8}
        }, prop_state={"steel_plate": {"owner": "romanbhau", "position": "front",
                                       "geometry": "round", "color": "silver", "visible": True}})
        self.apply(self.first, None)

    def apply(self, scene, prior):
        self.tracker.apply(scene, prior, self.warnings)
        return scene["_state"]

    def test_reentry_memory_does_not_summon_previous_actor_or_prop(self):
        cutaway = shot(2, ("kodibhai",), props=())
        self.apply(cutaway, self.first)
        self.assertNotIn("romanbhau", json.dumps(cutaway).casefold())
        self.assertNotIn("steel_plate", json.dumps(cutaway))
        third = shot(3)
        report = self.apply(third, cutaway)
        self.assertEqual(report["reentries"], ["romanbhau"])
        self.assertIn("left_hand", report["inherited"]["romanbhau"])
        self.assertEqual(report["characters"]["romanbhau"]["emotion"], "suspicious")
        self.assertIn("front", third["prop_state"])
        self.assertIn("grips rope", " ".join(third["_state_lines"]))
        self.assertEqual(self.warnings, [])

    def test_transition_and_immutable_previous_snapshot(self):
        before = deepcopy(self.first["_state"])
        second = shot(2, prop_state={"steel_plate": {"position": "lower back"}},
                      state_transitions={"steel_plate": "The rope slips around the waist."})
        report = self.apply(second, self.first)
        self.assertEqual(report["status"], "PASS")
        self.assertIn("position", report["changed"]["steel_plate"])
        self.assertIn("rope slips", " ".join(second["_state_lines"]))
        self.assertEqual(self.first["_state"], before)
        third = shot(3, prop_state={"steel_plate": {"position": "side"}})
        self.assertEqual(self.apply(third, second)["status"], "WARNING")
        self.assertIn("state_transitions", self.warnings[0])

    def test_handoff_requires_visible_participants_and_explicit_change(self):
        for invalid in (
            shot(2, prop_state={"steel_plate": {"owner": "kodibhai"}}),
            shot(2, prop_state={"steel_plate": {"owner": "absent"}}),
            shot(2, character_state={k: {"held_props": ["steel_plate"]} for k in self.first["cast"]}),
            shot(2, prop_state={"steel_plate": {"geometry": "square"}}),
            shot(2, ("kodibhai",), prop_state={"steel_plate": {"owner": "kodibhai"}},
                 state_transitions={"steel_plate": "Catches the plate."}),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(StudioError):
                self.apply(invalid, self.first)
        good = shot(2, character_state={"kodibhai": {"held_props": ["steel_plate"]}},
                    state_transitions={"steel_plate": "Romanbhau hands it to Kodibhai."})
        report = self.apply(good, self.first)
        self.assertNotIn("steel_plate", report["characters"]["romanbhau"].get("held_props", []))
        self.assertEqual(report["props"]["steel_plate"]["owner"], "kodibhai")

    def test_affect_and_breath_progression(self):
        second = shot(2, speaker="romanbhau", emotion_to="panic", breathing_style="short breaths",
                      emotion_intensity=.65, emotional_state={"kodibhai": {"emotion_to": "relieved"}})
        report = self.apply(second, self.first)
        self.assertIn("suspicious to panic", second["emotional_state"])
        self.assertIn("short breaths", second["emotional_state"])
        self.assertEqual(report["characters"]["kodibhai"]["emotion"], "relieved")
        self.assertEqual(report["characters"]["romanbhau"]["emotion_intensity"], .65)
        third = shot(3, speaker="romanbhau", emotion="relief")
        self.apply(third, second)
        self.assertIn("panic to relief", third["emotional_state"])

    def test_reset_and_orientation(self):
        for invalid in (shot(2, reset_state=True, continuity_from_prev=True),
                        shot(2, ("kodibhai", "romanbhau")),
                        shot(2, background="village_bg3.png", continuity_from_prev=True),
                        shot(2, reset_state="true")):
            with self.assertRaises(StudioError):
                self.apply(invalid, self.first)
        reset = shot(2, ("kodibhai", "romanbhau"), reset_state=True)
        self.assertEqual(self.apply(reset, self.first)["props"], {})
        self.assertNotIn("grips rope", str(reset))
        self.assertEqual(self.warnings, [])

    def test_conflicts_and_direction_checks(self):
        for override in (
            dict(character_state={"romanbhau": {"screen_position": "RIGHT"}}),
            dict(character_state={"romanbhau": {"gaze_target": "camera"}}),
            dict(character_state={"romanbhau": {"gaze_target": "romanbhau"}}),
            dict(character_state={"romanbhau": {"left_hand": "look at the camera"}}),
            dict(emotional_state={"kodibhai": {"confidence": 1.1}}),
            dict(emotional_state={"kodibhai": {"emotion_to": "attack"}}),
            dict(prop_state={"steel_plate": {"owner": []}}),
            dict(state_transitions={"absent": "winks"}),
            dict(state_transitions={"romanbhau": "add music"}),
            dict(emotion_intensity=True),
            dict(action_type="running_dialogue", visual_prompt="Both standing still."),
            dict(shot_type="tight_closeup_reaction", visual_prompt="Full body framing."),
            dict(speaker="romanbhau", visual_prompt="Both mouths closed throughout the clip."),
            dict(speaker="romanbhau", visual_prompt="Romanbhau keeps his mouth hidden for the whole shot."),
            dict(action_type="running_dialogue", visual_prompt="Romanbhau grins as he sprints."),
        ):
            with self.subTest(override=override), self.assertRaises(StudioError):
                self.apply(shot(2, **override), self.first)

    def test_silence_during_a_pause_is_valid(self):
        scene = shot(2, speaker="romanbhau", visual_prompt="Both mouths closed throughout the pause.")
        self.apply(scene, self.first)

    def test_legacy_direction_text_preserved_and_checked(self):
        scene = deepcopy(SAMPLE["scenes"][0])
        scene.update(public_names={k:k.title() for k in scene["cast"]},
                     emotional_state="Raised brows.", prop_state="Plate at waist height.")
        self.apply(scene, None)
        self.assertIn("Plate at waist height.", scene["prop_state"])
        self.assertIn("Raised brows.", scene["emotional_state"])
        lint_scene(scene, SAMPLE["prop_locks"])

    def test_turn_direction_takes_priority_and_persists(self):
        second = shot(2, emotion_to="worried", breathing_style="slow",
                      dialogue_turns=[{"speaker": "romanbhau", "dialogue": "Kya hua?",
                                       "emotion_to": "relieved", "breathing_style": "calm"},
                                      {"speaker": "kodibhai", "dialogue": "Kuch nahi.",
                                       "emotion_to": "nervous", "emotion_intensity": .9}])
        actors = self.apply(second, self.first)["characters"]
        self.assertEqual(actors["romanbhau"]["emotion"], "relieved")
        self.assertEqual(actors["romanbhau"]["breathing_style"], "calm")
        self.assertEqual(actors["kodibhai"]["emotion"], "nervous")
        third = shot(3, speaker="romanbhau", emotion="puzzled")
        actors = self.apply(third, second)["characters"]
        self.assertIn("relieved to puzzled", third["emotional_state"])
        self.assertEqual(actors["kodibhai"]["emotion_intensity"], .9)

    def test_absent_name_allowed_only_in_spoken_dialogue(self):
        bad = shot(2, visual_prompt="Gatar walks in from behind them.")
        with self.assertRaisesRegex(StudioError, "visible cast"):
            self.apply(bad, self.first)
        good = shot(2, speaker="romanbhau", dialogue="Gatar kahan hai?")
        self.apply(good, self.first)

    def test_running_preserves_direction_not_static_pose(self):
        second = shot(2, action_type="chase", runner="kodibhai", travel_direction="left_to_right")
        report = self.apply(second, self.first)
        self.assertEqual(report["characters"]["kodibhai"]["emotion"], "panicked")
        self.assertNotIn("posture", report["characters"]["romanbhau"])
        third = shot(3, action_type="running_dialogue", runner="kodibhai", speaker="romanbhau",
                     travel_direction="right_to_left")
        self.apply(third, second)
        with self.assertRaisesRegex(StudioError, "travel direction"):
            staging(third, second, third["shot_type"], self.warnings)

    def test_named_prop_cannot_teleport_from_lower_back_to_chest(self):
        s = shot(2, visual_prompt="The steel plate is strapped across his chest.",
                 prop_state={"steel_plate": {"position": "lower_back"}})
        with self.assertRaisesRegex(StudioError, "positions disagree"):
            self.apply(s, self.first)

    def test_compiler_emits_inherited_state_without_mutating_the_author_input(self):
        from core.omni_prompt import prepare
        source = deepcopy(SAMPLE)
        source.update(schema_version="omni-2.3.1", scenes=source["scenes"][:2])
        first, second = source["scenes"]
        first.update(character_state={"kodibhai": {"held_props": ["steel_plate"],
                                                  "left_hand": "steady", "emotion": "proud"}},
                     prop_state={"steel_plate": {"owner": "kodibhai", "position": "waist level"}},
                     exit_state="A steady plate with both hands visible.")
        second.update(continuity_from_prev=True, emotion_from="proud", emotion_to="sarcastic",
                      breathing_style="calm")
        saved = deepcopy(source)
        compiled = prepare(source)["scenes"][1]
        self.assertEqual(source, saved)
        for phrase in ("held props steel_plate", "proud to sarcastic", "owner Kodibhai",
                       first["exit_state"], "left hand steady", "breathing style calm"):
            self.assertIn(phrase, compiled["prompt"])
        self.assertEqual(compiled["prompt"].count(second["tts_text"]), 1)

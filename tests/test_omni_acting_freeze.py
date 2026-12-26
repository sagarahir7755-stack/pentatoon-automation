"""Native acting and cache regressions, with no provider dependencies."""
from copy import deepcopy
import unittest

from core.omni_direction import compile_directed, forbidden_boilerplate, voice_identity
from core.omni_prompt import DRY_AUDIO, NO_TEXT, prepare
from core.studio_common import ROOT, StudioError, input_hash, read_json

DNA = read_json(ROOT / "config/character_dna.json")["characters"]
REEL = read_json(ROOT / "reels/hawa_lagi_hai_bhau.json")


class ActingFreeze(unittest.TestCase):
    def test_73ba319_compiler_still_reconstructs_both_reel_hashes(self):
        for name, digest in (
            ("hawa_lagi_hai_bhau", "86876010a02864251f36eae400b1136f37c2f749101492af6d7e238f876b71da"),
            ("template_omni_v231", "e0fa1acc07f66ce414eaf7fc07c03b71cd67f09fb88dd43f05ee0b9bb97571ed"),
        ):
            reel = prepare(read_json(ROOT / f"reels/{name}.json"))
            shots = reel["scenes"]
            old = [compile_directed(s, reel["lighting_lock"], DNA, DRY_AUDIO, NO_TEXT, frozen=True)
                   for s in shots]
            self.assertEqual(input_hash(old), digest)
            for s, prior in zip(shots, old):
                self.assertFalse(forbidden_boilerplate(s["prompt"]))
                self.assertLess(len(s["prompt"]), len(prior))

    def test_all_registered_voice_identities_keep_pitch_timbre_and_dialect(self):
        for actor, row in DNA.items():
            full = row["voice_dna"]
            self.assertEqual(voice_identity({}, {}, full), full)
            with self.subTest(actor=actor):
                active = voice_identity({}, {"delivery_style": "argument"}, full)
                self.assertIn(", ".join(full.split(", ")[:4]) + ".", active)
                self.assertIn("Hindi with light Bhojpuri inflection", active)
                self.assertNotIn(" pace.", active)
                self.assertNotIn(" energy,", active)

    def test_one_expressive_turn_does_not_overwrite_its_listener(self):
        m = deepcopy(REEL)
        first, second = m["scenes"][1]["dialogue_turns"]
        second["vocal_direction"] = "High-energy whisper with a startled gasp."
        prompt = prepare(m)["scenes"][1]["prompt"]
        one, two = prompt.split("Turn 2.")
        self.assertIn(DNA[first["speaker"]]["voice_dna"], one)
        self.assertIn("soft textured baritone", two)
        self.assertIn(second["vocal_direction"], two)
        self.assertNotIn("measured with short pauses pace", two)
        self.assertNotIn("natural at about 2.2", two)
        self.assertIn("pause 0.3s", two)
        self.assertIn("words 5–5", two)
        self.assertEqual(prompt.count(second["dialogue"]), 1)

    def test_shared_direction_is_emitted_once_without_dropping_voice_bindings(self):
        m = deepcopy(REEL)
        scene = m["scenes"][1]
        scene["vocal_direction"] = "Frantic, with a rising pitch at the end."
        for turn in scene["dialogue_turns"]:
            turn.pop("vocal_direction")
        prompt = prepare(m)["scenes"][1]["prompt"]
        self.assertEqual(prompt.count(scene["vocal_direction"]), 1)
        self.assertEqual(prompt.count("Voice identity:"), 2)
        for baseline in ("steady pace", "measured with short pauses pace", "words per second"):
            self.assertNotIn(baseline, prompt)

    def test_expressive_scene_styles_and_scene_direction_work_on_single_speaker(self):
        m = deepcopy(REEL)
        scene = m["scenes"][4]
        for style in ("argument", "emotional", "breathless", "reveal", "natural"):
            scene.update(delivery_style=style, vocal_direction="Frantic!" if style == "natural" else "Plead.")
            with self.subTest(style=style):
                prompt = prepare(m)["scenes"][4]["prompt"]
                self.assertNotIn("restrained energy, clipped pace", prompt)
                self.assertNotIn("words per second", prompt)
                self.assertIn(scene["vocal_direction"], prompt)

    def test_boilerplate_cannot_leak_from_directions_or_mutate_dialogue(self):
        scene = prepare(REEL)["scenes"][1]
        scene["visual_prompt"] += " ZERO violence, no physical CONTACT."
        text = compile_directed(scene, "midday", DNA, DRY_AUDIO, NO_TEXT)
        self.assertNotIn("zero violence", text.casefold())
        self.assertNotIn("physical contact", text.casefold())
        self.assertIn("no touch", text)
        scene["dialogue_turns"][0]["dialogue"] = "Physical contact"
        with self.assertRaises(StudioError):
            compile_directed(scene, "midday", DNA, DRY_AUDIO, NO_TEXT)

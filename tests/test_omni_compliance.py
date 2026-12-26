"""Offline preflight, opt-in behavior and recovery guarantees."""
from contextlib import redirect_stdout
from copy import deepcopy
from io import BytesIO, StringIO
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from PIL import Image

from core import generate_omni_reel as engine
from core.omni_audit import audit_inputs, check_submission
from core.omni_events import lines
from core.omni_prompt import prepare
from core.omni_recovery import OmniCache
from core.studio_common import ROOT, StudioError, input_hash, read_json, save_json

HAWA = read_json(ROOT / "reels/hawa_lagi_hai_bhau.json")
MODEL = engine.omni_client.DEFAULT_MODEL
RULES = set("""single_bg continuity_lock prop_memory vocal_energy shot_variety reaction_cue
dead_air_guard bgm_shift sfx_events anti_400_clean safe_zone""".split())


class Compliance(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Network unavailable")))

    def preflight(self, manifest, *opts):
        self.work = self.root / manifest["schema_version"]
        source = self.work / "sample.json"
        save_json(source, manifest)
        log = StringIO()
        with patch.object(engine, "project_path", return_value=source), redirect_stdout(log):
            engine.execute(engine.parse_args(["--dry-run", *opts]), self.work)
        plan = read_json(self.work / "plan.json")
        self.assertEqual(plan["checks"]["provider_moderation"], "NOT_CHECKED")
        self.assertEqual(plan["checks"]["creative_review"], "REVIEW_REQUIRED")
        for shot in plan["shots"]:
            matrix = shot["rule_compliance"]
            self.assertEqual(set(matrix), RULES)
            self.assertLessEqual(set(matrix.values()), {"APPLIED", "WARN", "N/A"})
            self.assertEqual(set(shot["rule_notes"]), {k for k in matrix if matrix[k] == "WARN"})
            summary = " | ".join(f"{name}={value}" for name, value in matrix.items())
            self.assertIn(f"Scene {shot['scene']} | {summary}", log.getvalue())
        return plan

    def test_full_reel_and_inherited_directions(self):
        plan = self.preflight(HAWA)
        self.assertEqual(plan["pacing_profile"], "legacy")
        self.assertEqual(len(plan["shots"]), 15)
        rows = [shot["rule_compliance"] for shot in plan["shots"]]
        self.assertTrue(all(row["sfx_events"] == "N/A" for row in rows))
        self.assertTrue(all(row["safe_zone"] == row["single_bg"] == "APPLIED" for row in rows))
        self.assertEqual(rows[0]["dead_air_guard"], "WARN")
        self.assertEqual(rows[1]["reaction_cue"], "APPLIED")
        self.assertEqual(rows[2]["continuity_lock"], "APPLIED")
        self.assertEqual(rows[6]["prop_memory"], "APPLIED")
        self.assertEqual(rows[6]["bgm_shift"], "APPLIED")
        self.assertEqual(rows[10]["vocal_energy"], "N/A")
        self.assertEqual(rows[10]["anti_400_clean"], "WARN")
        self.assertEqual(rows[13]["bgm_shift"], "WARN")
        self.assertEqual(plan["shots"][4]["input_review"]["energetic_turns"], [1])

    def test_single_scene_advisory_uses_reel_context(self):
        m = dict(HAWA, pacing_profile="viral_engaging")
        plan = self.preflight(m, "--run-mode", "single_scene_test", "--test-scene-id", "4")
        self.assertEqual(len(plan["shots"]), 1)
        self.assertEqual(plan["shots"][0]["rule_compliance"]["shot_variety"], "WARN")

    def test_nested_risk_terms_do_not_rewrite_spoken_dialogue(self):
        m = deepcopy(HAWA)
        m["scenes"] = m["scenes"][:2]
        s = m["scenes"][1]
        s["dialogue_turns"][1]["vocal_direction"] = "Conspiratorial with a wicked smile."
        s["reaction_cues"][0]["reaction"] = "Comic horror turns to terror."
        row = self.preflight(m)["shots"][1]
        self.assertEqual(row["rule_compliance"]["anti_400_clean"], "WARN")
        for term in ("conspiratorial", "wicked", "horror", "terror"):
            self.assertIn(term, row["rule_notes"]["anti_400_clean"])
        prompt = (self.work / "scene_002/prompt.txt").read_text()
        for turn in lines(s):
            self.assertEqual(prompt.count(turn["dialogue"]), 1)

    def test_speed_constraints_no_change_to_story_or_default_holds(self):
        original = deepcopy(HAWA)
        base = prepare(original)["scenes"]
        profiled = prepare(dict(original, pacing_profile="viral_engaging"))["scenes"]
        self.assertEqual(HAWA, original)
        for old, new in zip(base, profiled):
            self.assertEqual(lines(old), lines(new))
            self.assertEqual(old["seconds"], new["seconds"])
            self.assertEqual(old["_timing"]["turns"], new["_timing"]["turns"])
            if lines(old):
                self.assertEqual(old["speed_multiplier"], 1.)
                self.assertTrue(1.06 <= new["speed_multiplier"] <= 1.12)
            else:
                self.assertEqual(old["speed_multiplier"], new["speed_multiplier"])
        self.assertEqual(base[0]["_timing"]["hold_sec"], .4)
        self.assertEqual(profiled[0]["_timing"]["hold_sec"], .35)
        self.assertEqual(profiled[-1]["_timing"]["hold_sec"], 1.1)
        for speed, expected in ((1., 1.06), (1.09, 1.09), (1.2, 1.12)):
            original["scenes"][0]["speed_multiplier"] = speed
            m = prepare(dict(original, pacing_profile="viral_engaging"))
            self.assertEqual(m["scenes"][0]["_timing"]["speed"], expected)
        with self.assertRaisesRegex(StudioError, "pacing_profile"):
            prepare(dict(original, pacing_profile="viral_fast"))

    def test_legacy_prompts_and_opt_in(self):
        smoke = read_json(ROOT / engine.SAMPLE)
        for schema, digest in (
            ("omni-2.2", "e8074c37c37eb6bf1a61d20c0dff136274435fb878d35c20421c552fd9c63bcb"),
            ("omni-2.3", "c89f5e2f9afc83aa45ac357d587e7a0940050f445b5a9615ace769b0fd535983"),
        ):
            m = dict(smoke, schema_version=schema)
            self.assertEqual(input_hash([s["prompt"] for s in prepare(m)["scenes"]]), digest)
            plan = self.preflight(dict(m, pacing_profile="viral_engaging"))
            self.assertTrue(all(1.06 <= row["timing"]["speed"] <= 1.12 for row in plan["shots"]))

    def test_archived_prompt_only_on_exact_done_match_never_on_repair(self):
        for fmt in ("_previous_prompt", "_frozen_prompt"):
            shot = prepare(HAWA, recovering=True)["scenes"][0]
            fresh = shot["prompt"]
            cache = OmniCache(self.root / fmt)
            cache.plan([dict(shot, prompt=shot[fmt])], {1}, MODEL, "720p")
            path = cache.raw(1)
            path.write_bytes(b"offline fixture")
            cache.mark(path, cache.data["scenes"]["1"]["generation_hash"], "done")
            with patch("core.omni_recovery.validate_clip"):
                self.assertEqual(cache.plan([shot], {1}, MODEL, "720p"), set())
            audit_inputs([shot], [])
            self.assertTrue(shot["_input_review"]["historical_cache_only"])
            with self.assertRaisesRegex(StudioError, "archival"):
                check_submission(shot, shot["references"])
            cache.regenerate = {1}
            self.assertEqual(cache.plan([shot], {1}, MODEL, "720p"), {1})
            self.assertEqual(shot["prompt"], fresh)
            audit_inputs([shot], [])
            check_submission(shot, shot["references"])

    def test_only_pixel_identical_png_encodings_are_interchangeable_on_restore(self):
        cache = OmniCache(self.root)
        anchor = cache.raw(1).with_name("last.png")
        anchor.parent.mkdir()
        image = Image.new("RGB", (32, 32), "orange")
        raw = BytesIO()
        image.save(raw, format="PNG", compress_level=9)
        cache._archive = self.root / "backup.zip"
        with zipfile.ZipFile(cache._archive, "w") as archive:
            archive.writestr(cache.name(anchor), raw.getvalue())
        image.save(anchor, compress_level=0)
        self.assertNotEqual(anchor.read_bytes(), raw.getvalue())
        cache._match_saved_frame(anchor)
        self.assertEqual(anchor.read_bytes(), raw.getvalue())
        image.putpixel((0, 0), (1, 2, 3))
        image.save(anchor)
        changed = anchor.read_bytes()
        cache._match_saved_frame(anchor)
        self.assertEqual(anchor.read_bytes(), changed)

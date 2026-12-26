"""Offline checks for the final request, moderation stops and exact RAW recovery."""
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from core import generate_omni_reel as engine, omni_client as client
from core.omni_audit import audit_inputs, check_submission
from core.omni_events import lines
from core.omni_prompt import prepare
from core.omni_recovery import OmniCache
from core.studio_common import ROOT, StudioError, file_hash, input_hash, read_json

REEL = read_json(ROOT / "reels/hawa_lagi_hai_bhau.json")
MODEL = client.DEFAULT_MODEL


def response(data, status=200):
    return Mock(status=status, read=Mock(return_value=json.dumps(data).encode()))


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("No network")))
        self.enterContext(patch.dict(os.environ, {"GEMINI_API_KEY": "offline-key"}))
        self.m = prepare(REEL)
        self.shots = self.m["scenes"]

    def test_all_shots_preserve_the_reviewed_spoken_script_and_cues(self):
        audit_inputs(self.shots, self.m["warnings"])
        self.assertFalse(self.m["warnings"])
        self.assertEqual(len(self.shots), 15)
        self.assertEqual(sum(s["seconds"] for s in self.shots), 90)
        script = [[t["speaker"], t["dialogue"]] for s in self.shots for t in lines(s)]
        self.assertEqual(len(script), 19)
        # Original 19 lines with their speaker IDs in order, from commit 5969cdc.
        self.assertEqual(input_hash(script), "92a7d35b0fcfc2c9833f2625dacb2149c9c94bd04127d070391f9cea60a9c751")
        self.assertEqual(self.shots[1]["_input_review"]["speakers"], ["kenowins", "seminobren"])
        self.assertIn("words 5–5", self.shots[1]["prompt"])
        self.assertIn("wooden doorway", self.shots[1]["prompt"])
        for shot in self.shots:
            self.assertNotIn("tree-side framing", shot["prompt"])
            self.assertNotIn("Pixar", shot["prompt"])
            if len(shot["cast"]) == 3:
                self.assertNotIn("medium two-shot", shot["prompt"])
            if 4 <= shot["scene_id"] <= 8:
                self.assertNotIn("tries to push Kodibhai", shot["prompt"])
        self.assertEqual(self.shots[6]["bgm_freeze_drop"]["phrase"], "एक ही टीम")
        self.assertEqual(self.shots[10]["event_times"]["action_peak"], 2.4)
        self.assertEqual(self.shots[13]["reaction_cues"][0]["occurrence"], 1)
        self.assertEqual(self.shots[14]["camera_fx"][0]["phrase"], "कच्चा है")

    def test_ref_order_dialogue_and_voice_drift_are_blocked(self):
        for change in ("references", "voice", "dialogue", "slot", "speaker"):
            s = deepcopy(self.shots[1])
            if change == "references":
                s["references"][1:] = reversed(s["references"][1:])
            elif change == "voice":
                voices = [v for v in s["prompt"].splitlines() if v.startswith("Voice identity: ")]
                s["prompt"] = s["prompt"].replace(voices[0], voices[1])
            else:
                old = {"dialogue": "गटरवा", "slot": "Reference 2: LEFT", "speaker": "Only LEFT"}[change]
                s["prompt"] = s["prompt"].replace(old, "changed")
            with self.subTest(change=change), self.assertRaisesRegex(StudioError, "Scene 2"):
                audit_inputs([s], [])

    def test_reentry_alert_and_pre_submit_integrity(self):
        s = self.shots[3]
        s["character_state"]["gatar"].pop("right_hand")
        s["_state"]["inherited"]["gatar"].append("right_hand")
        warnings = []
        audit_inputs([s], warnings)
        self.assertIn("review inherited hand pose", warnings[0])
        s["prompt"] += " extra"
        with self.assertRaisesRegex(StudioError, "changed after preflight"):
            check_submission(s, s["references"])

    def test_linked_anchor_must_exist_and_match(self):
        s = self.shots[2]
        audit_inputs([s], [])
        anchor = self.root / "last.png"
        anchor.write_bytes(b"original")
        s["_anchor"] = {"sha256": file_hash(anchor)}
        with self.assertRaisesRegex(StudioError, "reference count"):
            check_submission(s, s["references"])
        check_submission(s, [*s["references"], anchor])
        anchor.write_bytes(b"changed")
        with self.assertRaisesRegex(StudioError, "digest mismatch"):
            check_submission(s, [*s["references"], anchor])

    def test_previous_format_reuses_only_a_done_exact_match(self):
        template = read_json(ROOT / "reels/template_omni_v231.json")
        shots = prepare(template, recovering=True)["scenes"]
        self.assertEqual(input_hash([s["_previous_prompt"] for s in shots]),
                         "869d1711fadaabd94b599d30b57fe949a342edea1078a252e9663f6ebb84c6a0")
        old = dict(shots[0], prompt=shots[0]["_previous_prompt"])
        cache = OmniCache(self.root)
        cache.plan([old], {1}, MODEL, "720p")
        path = cache.raw(1)
        path.write_bytes(b"verified earlier clip")
        cache.mark(path, cache.data["scenes"]["1"]["generation_hash"], "done")
        with patch("core.omni_recovery.validate_clip") as validate:
            self.assertEqual(cache.plan(shots, {1}, MODEL, "720p"), set())
            validate.assert_called_once_with(path)
        self.assertEqual(shots[0]["prompt"], old["prompt"])
        changed = prepare(template, recovering=True)["scenes"]
        with self.assertRaisesRegex(StudioError, "inputs changed"):
            cache.plan(changed, {1}, MODEL, "1080p")
        cache.regenerate = {1}
        self.assertEqual(cache.plan(changed, {1}, MODEL, "720p"), {1})
        self.assertNotEqual(changed[0]["prompt"], old["prompt"])

    def simulate(self, replies):
        cache = OmniCache(self.root)
        cache.plan(self.shots, {2}, MODEL, "720p")
        budget = engine.Budget("8.00", MODEL, "720p", [self.shots[1]])
        with patch.object(client.http.client, "HTTPSConnection") as http, patch.object(client.time, "sleep"):
            conn = http.return_value
            conn.getresponse.side_effect = replies
            with self.assertRaises(client.OmniError) as exc:
                engine.render_one(self.shots[1], self.m, MODEL, "720p", cache, budget)
            methods = [c.args[0] for c in conn.request.call_args_list]
            self.assertEqual(methods.count("POST"), 1)
        self.assertFalse(cache.raw(2).exists())
        evidence = read_json(self.root / "scene_002/failure.json")
        self.assertEqual(evidence["attempts"], 1)
        self.assertFalse(evidence["automatic_retry"])
        self.assertEqual(evidence["billing"], "UNVERIFIED")
        for item in ("offline-key", "गटरवा", "Say exactly in Hindi:", "https://"):
            self.assertNotIn(item, str(exc.exception) + json.dumps(evidence, ensure_ascii=False))
        return cache, evidence

    def test_actual_scene_two_rejection_is_terminal_and_reported(self):
        reason = "Request blocked due to prohibited content guidelines. Please modify your input and retry."
        cache, evidence = self.simulate([response({"error": {"message": reason}}, 400)])
        self.assertEqual(evidence["category"], "content_review")
        self.assertEqual(evidence["http_status"], 400)
        self.assertEqual(evidence["phase"], "submit")
        self.assertEqual(evidence["speakers"], ["kenowins", "seminobren"])
        self.assertEqual(evidence["references"], ["village_bg.png", "kenowins.png", "seminobren.png"])
        self.assertEqual(evidence["cache_status"], "failed")
        with self.assertRaisesRegex(StudioError, "refusal"):
            cache.plan(self.shots, {2}, MODEL, "720p")

    def test_ambiguous_poll_is_locked_even_if_http_400(self):
        cache, evidence = self.simulate([response({"status": "queued", "id": "mock"}),
                                         response({"error": {"message": "unknown operation"}}, 400)])
        self.assertEqual(evidence["phase"], "poll")
        self.assertEqual(evidence["cache_status"], "submitting")
        cache.regenerate = {2}
        with self.assertRaisesRegex(StudioError, "Ambiguous"):
            cache.plan(self.shots, {2}, MODEL, "720p")

    def test_timeout_and_unavailable_result_do_not_claim_moderation(self):
        cache, evidence = self.simulate([TimeoutError("offline-key")])
        self.assertEqual(evidence["category"], "unconfirmed")
        self.assertEqual(evidence["cache_status"], "submitting")
        with self.assertRaises(client.OmniError) as exc:
            client._video_part({"status": "completed", "steps": []})
        self.assertEqual(exc.exception.category, "unconfirmed")

    def test_filter_signals_win_even_if_video_present(self):
        for data in ({"promptFeedback": {"blockReason": "SAFETY"}, "output_video": {"data": "YWJj"}},
                     {"steps": [{"type": "model_output", "content": [
                         {"type": "video", "data": "YWJj"}, {"finishReason": "PROHIBITED_CONTENT"}]}]}):
            with self.assertRaises(client.OmniError) as exc:
                client._video_part(data)
            self.assertEqual(exc.exception.category, "content_review")

    def test_mocked_full_reel_uses_checked_inputs_and_real_submission_guards(self):
        cache = OmniCache(self.root)
        ids = set(range(1, 16))
        self.assertEqual(cache.plan(self.shots, ids, MODEL, "720p"), ids)
        audit_inputs(self.shots, [])
        budget = engine.Budget("8.00", MODEL, "720p", self.shots)

        def anchor(path, cut, output):
            output.write_bytes(b"\x89PNG\r\n\x1a\n" + path.read_bytes())
            return {"sha256": file_hash(output)}

        with patch.object(client, "_download", return_value=b"mock") as download, \
             patch.object(client, "validate_clip"), patch("core.omni_master._cut"), \
             patch("core.omni_edit.write_anchor", side_effect=anchor):
            for s in self.shots:
                engine.render_one(s, self.m, MODEL, "720p", cache, budget)
                inputs = json.loads(download.call_args.args[1])["input"]
                self.assertEqual(inputs[-1]["text"], s["prompt"])
                self.assertEqual(len(inputs), len(s["cast"]) + 2 + bool(s.get("continuity_from_prev")))
        self.assertEqual(download.call_count, 15)
        self.assertEqual(str(budget.spent), "6.90")
        self.assertTrue(all(row["status"] == "done" for row in cache.data["stages"].values()))

"""End-to-end offline preflight and charge/recovery invariants for the manual Omni path."""
from contextlib import redirect_stdout
from copy import deepcopy
from decimal import Decimal
from io import StringIO
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

import yaml

from core import generate_omni_reel as engine
from core import omni_delivery
from core.omni_prompt import DRY_AUDIO, NO_TEXT, clip_seconds, prepare
from core.omni_recovery import OmniCache
from core.omni_safety_linter import FRAMING, lint_scene, lint_text
from core.script_validator import GRAMMAR
from core.studio_common import ROOT, StudioError, file_hash, read_json

MODEL = engine.omni_client.DEFAULT_MODEL
SAMPLE = read_json(ROOT / engine.SAMPLE)


def _test_args(argv):
    # Only explicit CLI options may request recovery in offline tests.
    with patch.dict(os.environ, {"REGENERATE_SCENES": "", "RESUME_RUN_ID": ""}, clear=True):
        return engine.parse_args(argv)


class TestEditor(unittest.TestCase):
    def test_jadooi_manifest_story_and_dry_run(self):
        path = "reels/jadooi_ghanti_aam.json"
        manifest = read_json(ROOT / path)
        prepared = prepare(manifest)
        scenes = prepared["scenes"]
        self.assertEqual([s["seconds"] for s in scenes], [6, 5, 5, 6, 6, 5, 5, 4, 6])
        self.assertEqual(len(scenes[6]["cast"]), 1)
        self.assertEqual(scenes[2]["props"], [])
        self.assertEqual(set(scenes[8]["props"]), {"golden_handbell", "ripe_mango"})
        self.assertTrue(all(s["allow_fourth_wall"] is False for s in scenes))
        self.assertEqual(omni_delivery.reviewed_titles(prepared), {
            "youtube": "Jhoot Pakadne Wali Jadooi Ghanti Aur Aam Ka Raaz",
            "instagram": "Romanbhau Ke Aam Kisne Khaye Dekho Twist",
            "facebook": "Pentabro Ki Jadooi Ghanti Ne Khol Di Kodibhai Ki Pol",
        })
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {}, clear=True), \
             patch("socket.socket.connect", side_effect=AssertionError("Network disabled")), \
             patch.object(engine.omni_client, "generate_clip") as provider:
            engine.execute(_test_args(["--manifest", path, "--max-cost-usd", "8.00", "--dry-run"]), Path(folder))
            plan = read_json(Path(folder) / "plan.json")
            self.assertEqual(plan["seconds"], 48)
            self.assertEqual(plan["estimated_usd"], "3.72")
            provider.assert_not_called()

    def test_duration_bounds_and_single_scene_test_ids(self):
        manifest = read_json(ROOT / "reels/jadooi_ghanti_aam.json")
        for invalid in (2, 16, 3.5, True):
            m = deepcopy(manifest)
            m["scenes"][0]["duration_sec"] = invalid
            with self.subTest(invalid=invalid), self.assertRaises(StudioError):
                prepare(m)
        for duration in (3, 15):
            m = deepcopy(manifest)
            m["scenes"][0]["duration_sec"] = duration
            self.assertEqual(prepare(m)["scenes"][0]["seconds"], duration)
        args = _test_args(["--run-mode", "single_scene_test", "--test-scene-id", "9"])
        selected, repairs = engine.select_ids(args, prepare(manifest)["scenes"])
        self.assertEqual(selected, {9})
        self.assertEqual(repairs, set())

    def test_single_scene_selection_ignores_workflow_recovery_inputs(self):
        leaked = {"REGENERATE_SCENES": "13,15,16", "RESUME_RUN_ID": "51820676192",
                  "TEST_SCENE_ID": "13", "RUN_MODE": "full_paid",
                  "MANIFEST_PATH": "reels/steel_thaali_kushti.json"}
        with patch.dict(os.environ, leaked):
            args = _test_args(["--run-mode", "single_scene_test", "--test-scene-id", "9"])
            self.assertEqual((args.regenerate_scenes, args.resume_run_id), ("", ""))
            self.assertEqual(args.manifest, engine.SAMPLE)
            manifest = read_json(ROOT / "reels/jadooi_ghanti_aam.json")
            self.assertEqual(engine.select_ids(args, prepare(manifest)["scenes"]), ({9}, set()))
            self.assertEqual({key: os.environ[key] for key in leaked}, leaked)

    def test_flexible_count_trio_and_custom_metadata(self):
        m = deepcopy(SAMPLE)
        solo = deepcopy(m)
        solo["scenes"] = solo["scenes"][:1]
        solo["scenes"][0].update(cast=["romanbhau"], screen_positions={"romanbhau": "CENTER"},
                                 dialogue="अच्छा!", tts_text="अच्छा!", duration_sec=3)
        only = prepare(solo)["scenes"][0]
        self.assertEqual(len(only["references"]), 2)
        self.assertEqual(only["seconds"], 3)
        m["scenes"] = [deepcopy(SAMPLE["scenes"][i % len(SAMPLE["scenes"])]) for i in range(30)]
        for i, scene in enumerate(m["scenes"], 1):
            scene["scene_id"] = i
            scene["background_crop_mode"] = "crop_a" if i % 2 else "crop_b"
        first = m["scenes"][0]
        first.update(cast=["romanbhau", "pentabro", "kodibhai"],
                     screen_positions={"romanbhau": "LEFT", "pentabro": "CENTER", "kodibhai": "RIGHT"},
                     emotion="delighted_and_curious", shot_type="wide_group", action_type="comic_chat",
                     camera_fx="zoom_reaction", duration_sec=15)
        scenes = prepare(m)["scenes"]
        self.assertEqual(len(scenes), 30)
        self.assertEqual(scenes[0]["seconds"], 15)
        self.assertEqual(len(scenes[0]["references"]), 4)
        self.assertIn("Reference 3 = Character CENTER", scenes[0]["prompt"])
        self.assertEqual(scenes[0]["camera_fx"][0]["type"], "dramatic_zoom")
        m["scenes"].append(deepcopy(m["scenes"][-1]))
        with self.assertRaises(StudioError):
            prepare(m)

    def test_custom_prop_survives_repeated_pre_submission_lint(self):
        m = deepcopy(SAMPLE)
        m["prop_locks"]["wooden_bell"] = "One small wooden bell stays identical throughout the shot."
        m["scenes"][0]["props"].append("wooden_bell")
        prepared = prepare(m)
        shot = prepared["scenes"][0]
        self.assertIn("wooden_bell", shot["resolved_props"])
        lint_scene(shot, prepared["prop_locks"])

    def test_references_lens_voice_and_native_dialogue(self):
        m = prepare(SAMPLE)
        dna = read_json(ROOT / "config/character_dna.json")["characters"]
        for s in m["scenes"]:
            text = s["prompt"]
            self.assertEqual([p.name for p in s["references"]],
                             ["village_bg.png", "romanbhau.png", "kodibhai.png"])
            for token in (DRY_AUDIO, NO_TEXT, FRAMING, "EXACTLY 2 characters only", "Reference 1 = Background",
                          "Reference 2 = Character LEFT", "Reference 3 = Character RIGHT", "22%–55%", "180-degree",
                          "mouth firmly closed, silent reactive listening expression, zero talking", "3/4 front",
                          "5-finger", "triangular pyramid", "midday", dna[s["speaker"]]["voice_dna"]):
                self.assertIn(token, text)
            for k in s["cast"]:
                self.assertIn(dna[k]["visual_dna"], text)
            self.assertIn("Only " + s["screen_positions"][s["speaker"]], text)
            self.assertEqual(text.count(s["tts_text"]), 1)
            self.assertNotIn("later lip-sync", text)
            self.assertNotIn("in post.", text)

    def test_moderation_has_word_boundaries_and_no_identity_echo(self):
        for bad in GRAMMAR["banned_terms"] + (
            "maarna todna phenk khoon gun weapon police bodyguard attack kill pant chaddi saala kutta "
            "kamina gandu pagal मारना तोड़ना फेंक पुलिस हमला पागल साला").split() + [
                "puncture karunga", "PunCtuRe-Karunga", "bad@other", "example branding", "#outside",
                "https://example.invalid", "अरे चड्डी", "गाली\u200dगलौज"]:
            with self.subTest(), self.assertRaises(StudioError) as caught:
                lint_text(bad)
            self.assertNotIn(bad.casefold(), str(caught.exception).casefold())
        lint_text("Painted cart turns beside a patient shopkeeper holding a pumpkin.")

    def test_visual_exclusions_do_not_permit_positive_cast_or_spoken_text(self):
        base = deepcopy(SAMPLE["scenes"][0])
        base["visual_prompt"] += " Zero bystanders and zero subtitles."
        lint_scene(deepcopy(base), SAMPLE["prop_locks"])
        safe = deepcopy(base)
        safe["visual_prompt"] += " He speaks with animated eyebrows and cheeky pride."
        lint_scene(safe, SAMPLE["prop_locks"])
        lint_text("Pankwa is excitedly spilling the secret.")
        for forbidden in ("secret token", "api key", "password"):
            with self.subTest(forbidden=forbidden), self.assertRaises(StudioError):
                lint_text(forbidden)
        for injected in (" A crowd gathers.", " A bystander enters.",
                         " She speaks the line hello there.", ' She speaks "hello there".'):
            s = deepcopy(base)
            s["visual_prompt"] += injected
            with self.subTest(injected=injected), self.assertRaises(StudioError):
                lint_scene(s, SAMPLE["prop_locks"])

    def test_unsafe_editor_fields_and_branding(self):
        for key in ("dialogue", "visual_prompt", "tts_text"):
            m = deepcopy(SAMPLE)
            m["scenes"][0][key] += " Saala!"
            with self.assertRaises(StudioError):
                prepare(m)
        for mutation in (dict(brand="@other"), dict(external_universe=True), dict(max_retries_per_scene=2),
                         dict(telegram_titles=["@other"]*3)):
            with self.assertRaises(StudioError):
                prepare(dict(SAMPLE, **mutation))
        for change in (dict(allow_fourth_wall=True), dict(speaker="absent"), dict(visual_prompt="Tiny beat"),
                       dict(speaker=["one", "two"]), dict(shot_type="side_profile_track"),
                       dict(visual_prompt=SAMPLE["scenes"][0]["visual_prompt"] + ' "text"'),
                       dict(cast=["romanbhau", "kodibhai", "pentabro"]), dict(continuity_from_prev=True),
                       dict(screen_positions={"kodibhai": "LEFT", "romanbhau": "RIGHT"})):
            m = deepcopy(SAMPLE)
            m["scenes"][0].update(change)
            with self.assertRaises(StudioError):
                prepare(m)

    def test_time_of_day_cannot_be_overridden(self):
        for bg in ("village_bg2.png", "village_bg7.png", "../other.png"):
            m = deepcopy(SAMPLE)
            m["scenes"][2]["background"] = bg
            with self.assertRaisesRegex(StudioError, "lighting_lock"):
                prepare(m)
        m = deepcopy(SAMPLE)
        m["scenes"][2]["background"] = "village_bg4.png"
        self.assertIn("midday", prepare(m)["scenes"][2]["prompt"])

    def test_language_and_duration(self):
        self.assertEqual([clip_seconds(n) for n in range(6, 15)], [5,5,6,6,7,7,7,8,8])
        self.assertEqual([clip_seconds(0, t) for t in (1, 3, 4, 9, 20)], [3,3,4,9,15])
        self.assertEqual(clip_seconds(1), 3)
        self.assertEqual(clip_seconds(100), 15)
        for text in ("only roman hindi letters in this line", "बबुआ बहुत कम",
                     "बबुआ काहे बबुआ तुम यह बात सोचते हो", "ये बात तुमने मुझे पहले क्यों नहीं बताई"):
            m = deepcopy(SAMPLE)
            m["scenes"][0].update(dialogue=text, tts_text=text)
            self.assertEqual(prepare(m)["scenes"][0]["dialogue"], text)

    def test_no_consecutive_chases(self):
        m = deepcopy(SAMPLE)
        chase = dict(archetype="chase", action_type="chase", shot_type="side_profile_track", runner="kodibhai",
                     speaker=None, dialogue="", tts_text="", travel_direction="left_to_right", speed=1.2)
        m["scenes"][1].update(chase)
        shot = prepare(m)["scenes"][1]
        self.assertIn("mid-stride", shot["prompt"])
        self.assertIn("ZERO smiling", shot["prompt"])
        self.assertEqual(shot["seconds"], 3)
        m["scenes"][2].update(chase)
        with self.assertRaisesRegex(StudioError, "Consecutive"):
            prepare(m)


class TestRun(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(folder)
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.shots = prepare(SAMPLE)["scenes"]

    def test_manual_workflow_and_pins(self):
        engine.verify_rules()
        self.assertRegex(engine.RULES_BLOB, r"^[0-9a-f]{40}$")
        text = (ROOT / ".github/workflows/pentatoon_omni_core.yml").read_text()
        workflow = yaml.safe_load(text)
        events = workflow.get("on", workflow.get(True))
        self.assertEqual(set(events), {"workflow_dispatch", "workflow_call"})
        reusable = events["workflow_call"]
        inputs = events["workflow_dispatch"]["inputs"]
        self.assertEqual(set(reusable["inputs"]), set(inputs))
        for key, item in inputs.items():
            called = reusable["inputs"][key]
            self.assertEqual(called["default"], item["default"])
            self.assertEqual(called["type"], "string" if item["type"] == "choice" else item["type"])
        self.assertEqual(set(reusable["secrets"]), {"GEMINI_API_KEY", "TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID"})
        self.assertEqual({k: v.get("default") for k, v in inputs.items()},
                         dict(manifest_path=engine.SAMPLE, run_mode="dry_run", approve_paid=False,
                              max_cost_usd="8.00", test_scene_id="1", resolution="720p",
                              resume_run_id="", regenerate_scenes=""))
        job = workflow["jobs"]["production"]
        self.assertEqual(job["env"]["RULES_BLOB"], engine.RULES_BLOB)
        self.assertEqual(job["steps"][-1]["if"], "always()")
        self.assertEqual(job["steps"][-1]["with"]["name"], "raw-clips-and-logs-backup")
        masters = [s for s in job["steps"] if s.get("with", {}).get("name") == "final-master-reel"]
        self.assertEqual(len(masters), 1)
        self.assertEqual(masters[0]["uses"], "actions/upload-artifact@v4")
        self.assertEqual(masters[0]["with"]["path"], "build/omni/final.mp4")
        self.assertEqual(masters[0]["with"]["compression-level"], 0)
        self.assertEqual(masters[0]["with"]["if-no-files-found"], "error")
        self.assertIn("success()", masters[0]["if"])
        for key in ("FAL_KEY", "ELEVENLABS_API_KEY"):
            self.assertNotIn(key, text)
            for path in (ROOT / "core").glob("*omni*.py"):
                self.assertNotIn(key, path.read_text())

    def test_three_manual_wrappers_are_safe_and_thin(self):
        cases = {
            "pentatoon_omni_preflight.yml": ("dry_run", {"manifest_path", "resolution", "max_cost_usd"}),
            "pentatoon_omni_single_test.yml": ("single_scene_test", {"manifest_path", "test_scene_id", "resolution", "max_cost_usd", "approve_paid"}),
            "pentatoon_omni_full_paid.yml": ("full_paid", {"manifest_path", "resolution", "resume_run_id", "regenerate_scenes", "max_cost_usd", "approve_paid"}),
        }
        for filename, (mode, required_inputs) in cases.items():
            with self.subTest(filename=filename):
                workflow = yaml.safe_load((ROOT / ".github/workflows" / filename).read_text())
                events = workflow.get("on", workflow.get(True))
                self.assertEqual(list(events), ["workflow_dispatch"])
                inputs = events["workflow_dispatch"]["inputs"]
                self.assertEqual(set(inputs), required_inputs)
                self.assertEqual(inputs["manifest_path"]["default"], "reels/doodh_peena_mehnga_pad_gaya.json")
                self.assertEqual(inputs["resolution"]["default"], "720p")
                self.assertEqual(inputs["max_cost_usd"]["default"], "8.00")
                job = workflow["jobs"]["run"]
                self.assertEqual(job["uses"], "./.github/workflows/pentatoon_omni_core.yml")
                self.assertEqual(job["secrets"], "inherit")
                self.assertEqual(job["with"]["run_mode"], mode)
                self.assertEqual(job["with"]["manifest_path"], "${{ inputs.manifest_path }}")
                self.assertEqual(job["with"]["resolution"], "${{ inputs.resolution }}")
                self.assertEqual(job["with"]["max_cost_usd"], "${{ inputs.max_cost_usd }}")
                self.assertEqual(workflow["permissions"], {"contents": "read", "actions": "read"})
                if mode == "dry_run":
                    self.assertIs(job["with"]["approve_paid"], False)
                else:
                    self.assertIs(inputs["approve_paid"]["default"], False)
                    self.assertEqual(inputs["approve_paid"]["type"], "boolean")
                    self.assertEqual(job["with"]["approve_paid"], "${{ inputs.approve_paid }}")
                if mode == "single_scene_test":
                    self.assertEqual(inputs["test_scene_id"]["default"], "1")
                    self.assertEqual(job["with"]["test_scene_id"], "${{ inputs.test_scene_id }}")
                if mode == "full_paid":
                    for key in ("resume_run_id", "regenerate_scenes"):
                        self.assertEqual(inputs[key]["default"], "")
                        self.assertEqual(job["with"][key], "${{ inputs." + key + " }}")

    def test_paid_workflow_caller_whitelist_and_fail_closed(self):
        base = dict(
            APPROVE_PAID="true", GITHUB_ACTIONS="true", GITHUB_EVENT_NAME="workflow_dispatch",
            GITHUB_REPOSITORY=engine.REPO, GITHUB_REF="refs/heads/main",
            GITHUB_RUN_ATTEMPT="1", GEMINI_API_KEY="offline-only",
            TELEGRAM_TOKEN="offline-only", TELEGRAM_CHAT_ID="11")
        refs = {
            "core": engine.WORKFLOW,
            "preflight": engine.REPO + "/.github/workflows/pentatoon_omni_preflight.yml@refs/heads/main",
            "single": engine.REPO + "/.github/workflows/pentatoon_omni_single_test.yml@refs/heads/main",
            "full": engine.REPO + "/.github/workflows/pentatoon_omni_full_paid.yml@refs/heads/main",
        }
        allowed = {
            "core": ("single_scene_test", "full_paid"),
            "preflight": (),
            "single": ("single_scene_test",),
            "full": ("full_paid",),
        }
        self.assertEqual(set(engine.PAID_WORKFLOW_MODES), set(refs.values()))
        # Positive approvals are mocked without touching the provider.
        with patch.object(engine.omni_client, "generate_clip") as generate:
            for name, ref in refs.items():
                for mode in ("single_scene_test", "full_paid"):
                    env = dict(base, GITHUB_WORKFLOW_REF=ref, RUN_MODE=mode)
                    args = _test_args(["--run-mode", mode, "--approve-paid"])
                    with self.subTest(workflow=name, mode=mode), patch.dict(os.environ, env, clear=True):
                        if mode in allowed[name]:
                            engine.authorize(args)
                        else:
                            with self.assertRaises(StudioError):
                                engine.authorize(args)
            # Reject unknown callers, non-dispatch origins and missing approval.
            safe = dict(base, GITHUB_WORKFLOW_REF=refs["single"], RUN_MODE="single_scene_test")
            cases = [
                {"GITHUB_WORKFLOW_REF": engine.REPO + "/.github/workflows/unknown.yml@refs/heads/main"},
                {"GITHUB_WORKFLOW_REF": refs["single"].replace("@refs/heads/main", "@refs/heads/other")},
                {"GITHUB_WORKFLOW_REF": refs["single"].replace(engine.REPO, "another/repository")},
                {"GITHUB_WORKFLOW_REF": ""},
                *({"GITHUB_EVENT_NAME": event} for event in ("push", "schedule", "pull_request", "workflow_call")),
                {"GITHUB_REPOSITORY": "another/repository"},
                {"GITHUB_REF": "refs/heads/other"},
                {"GITHUB_RUN_ATTEMPT": "2"},
                {"GITHUB_ACTIONS": "false"},
                {"APPROVE_PAID": "false"},
                {"RUN_MODE": "full_paid"},
            ]
            args = _test_args(["--run-mode", "single_scene_test", "--approve-paid"])
            for delta in cases:
                with self.subTest(denied=delta), patch.dict(os.environ, dict(safe, **delta), clear=True):
                    with self.assertRaises(StudioError):
                        engine.authorize(args)
            with patch.dict(os.environ, safe, clear=True):
                with self.assertRaises(StudioError):
                    engine.authorize(_test_args(["--run-mode", "single_scene_test"]))
            generate.assert_not_called()

    def test_reusable_job_guard_checks_manual_origins_and_modes(self):
        workflow = yaml.safe_load((ROOT / ".github/workflows/pentatoon_omni_core.yml").read_text())
        condition = workflow["jobs"]["production"]["if"]
        for required in ("github.event_name == 'workflow_dispatch'", "github.ref == 'refs/heads/main'",
                         "github.run_attempt == '1'", "github.repository == '" + engine.REPO + "'"):
            self.assertIn(required, condition)
        for name in ("pentatoon_omni_core.yml", "pentatoon_omni_preflight.yml",
                     "pentatoon_omni_single_test.yml", "pentatoon_omni_full_paid.yml"):
            self.assertIn(engine.REPO + "/.github/workflows/" + name + "@refs/heads/main", condition)
        for mode in ("dry_run", "single_scene_test", "full_paid"):
            self.assertIn("inputs.run_mode == '" + mode + "'", condition)
        self.assertIn("&&", condition)
        self.assertNotIn("github.event_name == 'workflow_call'", condition)

    def test_full_dry_run_and_single_scope_do_not_open_network(self):
        with patch("socket.socket.connect", side_effect=AssertionError("Network disabled")), \
             patch.object(engine.omni_client, "generate_clip") as provider, patch.object(engine, "deliver") as send:
            buf = StringIO()
            with redirect_stdout(buf):
                engine.execute(_test_args(["--dry-run"]), self.root)
            self.assertIn("FULL PREFLIGHT PASS", buf.getvalue())
            self.assertEqual(read_json(self.root / "plan.json")["estimated_usd"], "2.30")
            single = _test_args(["--run-mode", "single_scene_test", "--test-scene-id", "3",
                                        "--dry-run", "--resolution", "1080p"])
            engine.execute(single, self.root / "single")
            self.assertEqual(read_json(self.root / "single/plan.json")["estimated_usd"], "0.67")
            provider.assert_not_called()
            send.assert_not_called()

    def test_low_cap_and_wrong_workflow_cannot_submit(self):
        with patch.object(engine.omni_client, "generate_clip") as provider:
            for opts in (["--run-mode", "full_paid"], ["--approve-paid", "--run-mode", "single_scene_test"],
                         ["--manifest", "../other.json"], ["--max-cost-usd", "1.00"],
                         ["--max-cost-usd", "NaN"], ["--regenerate-scenes", "1"]):
                with self.assertRaises(StudioError):
                    engine.execute(_test_args(opts), self.root)
            with patch.dict(os.environ, {"OMNI_MODEL_ID": "unverified"}), self.assertRaises(StudioError):
                engine.execute(_test_args([]), self.root)
            provider.assert_not_called()

    def test_retry_cannot_spend_later_scenes_budget(self):
        budget = engine.Budget("2.30", MODEL, "720p", self.shots)
        budget.charge(1)
        with self.assertRaises(StudioError):
            budget.charge(1)
        for i in range(2, 6):
            budget.charge(i)
        self.assertEqual(budget.spent, Decimal("2.30"))

    def test_recovery_digest_reuse_and_selective_repair(self):
        original = dict(engine="omni", repo=engine.REPO, reel_id=SAMPLE["reel_id"], run="111",
                        mode="single_scene_test", commit="a"*40, test="1")
        first = OmniCache(self.root/"first", original)
        first.plan(self.shots, {1}, MODEL, "720p")
        path = first.raw(1)
        path.write_bytes(b"stand-in for validated bytes")
        first.mark(path, first.data["scenes"]["1"]["generation_hash"], "done")
        zpath = self.root / "cache.zip"
        with zipfile.ZipFile(zpath, "w") as z:
            z.write(first.path, first.path.name)
            z.write(path, first.name(path))
        target = dict(original, mode="full_paid", run="112", resume="111")
        receipt = dict(run="111", commit="a"*40, sha256=file_hash(zpath))
        cache = OmniCache(self.root/"next", target)
        for bad in (dict(receipt, sha256="0"*64), dict(receipt, run="123"), dict(receipt, commit="0"*40)):
            with self.assertRaises(StudioError):
                cache.restore_omni(zpath, bad)
        with patch("core.omni_recovery.validate_clip") as probe:
            cache.restore_omni(zpath, receipt)
            missing = cache.plan(self.shots, set(range(1,6)), MODEL, "720p")
            self.assertEqual(missing, {2,3,4,5})
            self.assertGreaterEqual(probe.call_count, 2)
            with self.assertRaises(StudioError):
                cache.plan(self.shots, {1}, MODEL, "1080p")
            cache.regenerate = {1}
            self.assertEqual(cache.plan(self.shots, {1}, MODEL, "1080p"), {1})
            self.assertTrue(list(cache.raw(1).parent.glob("*.previous.*.mp4")))

    def test_ambiguity_and_anchor_fail_closed(self):
        cache = OmniCache(self.root, {})
        self.shots[1]["continuity_from_prev"] = True
        with self.assertRaisesRegex(StudioError, "anchor unavailable"):
            cache.plan(self.shots, {2}, MODEL, "720p")
        cache.mark(cache.raw(1), cache.data["scenes"]["1"]["generation_hash"], "submitting")
        with self.assertRaisesRegex(StudioError, "Ambiguous"):
            cache.plan(self.shots, {1,2}, MODEL, "720p")

    def test_four_message_delivery_order_and_receipts(self):
        session = Mock()
        session.post.return_value.status_code = 200
        session.post.return_value.json.return_value = {"ok": True, "result": {"message_id": 12}}
        sample = deepcopy(SAMPLE)
        sample["telegram_titles"] = [title + " #PentaToon #pentatoon7\nDescription: omit"
                                     for title in SAMPLE["telegram_titles"]]
        with patch.dict(os.environ, {"TELEGRAM_TOKEN": "placeholder", "TELEGRAM_CHAT_ID": "11",
                                     "GITHUB_REPOSITORY": engine.REPO}):
            records = omni_delivery.deliver(dict(prepare(SAMPLE), telegram_titles=sample["telegram_titles"]), self.root, "130", Decimal("2.30"), session)
            with self.assertRaises(StudioError):
                omni_delivery.deliver(dict(prepare(SAMPLE), telegram_titles=sample["telegram_titles"]), self.root, "130", Decimal("2.30"), session)
        self.assertEqual([r["method"] for r in records], ["sendMessage"] * 4)
        self.assertEqual([r["file"] for r in records], [None] * 4)
        posts = [call.kwargs["data"]["text"] for call in session.post.call_args_list]
        self.assertEqual(posts[:3], [SAMPLE["telegram_titles"][i] for i in (0, 2, 1)])
        self.assertTrue(all("#" not in value and "\n" not in value for value in posts[:3]))
        self.assertEqual(posts[3], "https://github.com/" + engine.REPO +
                         "/actions/runs/130\nArtifact: final-master-reel")
        self.assertEqual(session.post.call_count, 4)
        self.assertTrue(all("files" not in call.kwargs for call in session.post.call_args_list))
        self.assertTrue(all(call.args[0].endswith("/sendMessage") for call in session.post.call_args_list))
        altered = deepcopy(SAMPLE)
        altered["telegram_titles"][0] += " @notpentatoon7"
        with self.assertRaises(StudioError):
            omni_delivery.reviewed_titles(dict(prepare(SAMPLE), telegram_titles=altered["telegram_titles"]))

    def test_mocked_single_scene_end_to_end(self):
        args = _test_args(["--run-mode", "single_scene_test", "--test-scene-id", "4", "--approve-paid"])
        env = dict(GITHUB_ACTIONS="true", GITHUB_EVENT_NAME="workflow_dispatch", GITHUB_WORKFLOW_REF=engine.WORKFLOW,
                   GITHUB_REPOSITORY=engine.REPO, GITHUB_REF="refs/heads/main", GITHUB_RUN_ATTEMPT="1",
                   GITHUB_RUN_ID="111", GITHUB_SHA="a"*40, APPROVE_PAID="true", RUN_MODE="single_scene_test",
                   GEMINI_API_KEY="offline-only", TELEGRAM_TOKEN="offline-only", TELEGRAM_CHAT_ID="11")
        with patch.dict(os.environ, env), patch("socket.socket.connect", side_effect=AssertionError("No HTTP")), \
             patch.object(engine.omni_client, "_download", return_value=b"mocked clip") as google, \
             patch.object(engine.omni_client, "validate_clip") as validate, \
             patch.object(engine, "master_reel", return_value=(None, None, {"pass": True})) as master, \
             patch.object(engine, "deliver") as post:
            engine.execute(args, self.root)
        google.assert_called_once()
        validate.assert_called_once()
        self.assertEqual([s["scene_id"] for s in master.call_args.args[0]["scenes"]], [4])
        self.assertEqual(post.call_args.args[-2:], ("111", Decimal("0.46")))
        cache = read_json(self.root / "cache_manifest.json")
        self.assertEqual(list(cache["stages"]), ["scene_004/raw.mp4"])
        self.assertEqual(cache["stages"]["scene_004/raw.mp4"]["status"], "done")

    def test_failed_scene_preserves_earlier_clip_and_blocks_resubmission(self):
        m = prepare(SAMPLE)
        c = OmniCache(self.root, {})
        budget = engine.Budget("4.50", MODEL, "720p", self.shots[:2])
        c.plan(self.shots, {1, 2}, MODEL, "720p")
        refusal = engine.omni_client.OmniError("HTTP 400 filtered")
        with patch.dict(os.environ, {"GEMINI_API_KEY": "offline-only"}), \
             patch.object(engine.omni_client, "_download", side_effect=[b"valid", refusal]) as google, \
             patch.object(engine.omni_client, "validate_clip"), patch("core.omni_recovery.validate_clip"):
            engine.render_one(self.shots[0], m, MODEL, "720p", c, budget)
            with self.assertRaisesRegex(engine.omni_client.OmniError, "Scene 2"):
                engine.render_one(self.shots[1], m, MODEL, "720p", c, budget)
            with self.assertRaisesRegex(StudioError, "refusal"):
                c.plan(self.shots, {1, 2}, MODEL, "720p")
        self.assertEqual(google.call_count, 2)
        self.assertEqual(c.raw(1).read_bytes(), b"valid")
        self.assertFalse(c.raw(2).exists())
        self.assertEqual(read_json(c.path)["stages"][c.name(c.raw(2))]["status"], "failed")

    def test_anchor_changes_generation_hash_without_moving_slots(self):
        from core.studio_common import ff
        m = deepcopy(SAMPLE)
        m["scenes"][1]["continuity_from_prev"] = True
        shot = prepare(m)["scenes"][1]
        self.assertIn("Reference 4 = previous final frame", shot["prompt"])
        cache = OmniCache(self.root, {})
        prev = self.root / "previous.mp4"
        keys = []
        for color in ("red", "blue"):
            ff("-f", "lavfi", "-i", f"color={color}:s=90x160:r=30:d=1.5", "-c:v", "libx264", prev)
            refs, key = cache.inputs(shot, MODEL, "720p", prev)
            self.assertEqual(refs[:-1], shot["references"])
            self.assertEqual(refs[-1].suffix, ".png")
            keys.append(key)
        self.assertNotEqual(*keys)

    def test_replanning_different_resolutions_needs_no_paid_repair(self):
        with patch.object(engine, "BUILD", self.root), patch.object(engine.omni_client, "generate_clip") as post:
            for res, amount in (("720p", "2.30"), ("1080p", "3.35")):
                with patch("sys.argv", ["omni", "--dry-run", "--resolution", res]):
                    self.assertEqual(engine.main(), 0)
                plan = read_json(self.root / "preflight/plan.json")
                self.assertEqual((plan["resolution"], plan["estimated_usd"]), (res, amount))
            post.assert_not_called()
            self.assertFalse((self.root / "cache_manifest.json").exists())

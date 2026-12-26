"""Manual PentaToon Omni entry point. The default path never opens a network connection."""
from __future__ import annotations

import argparse
from decimal import Decimal, ROUND_CEILING
import os
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from asset_catalog import validate_catalog
from asset_integrity import pins
from core import omni_client
from core.omni_audit import audit_inputs, check_submission
from core.omni_delivery import deliver, reviewed_titles
from core.omni_master import master_reel, validate_master
from core.omni_prompt import prepare
from core.omni_plan import blocked, describe, BudgetError
from core.omni_recovery import OmniCache
from core.omni_safety_linter import lint_scene
from core.studio_common import ROOT, StudioError, project_path, read_json, require, save_json

RULES_BLOB = "e97b8ded197138b8f4b9b3efa47ebc48dd1e4588"
REPO = "sagarahir7755-stack/pentatoon-automation"
WORKFLOW = REPO + "/.github/workflows/pentatoon_omni_core.yml@refs/heads/main"
# Exact manual caller identities. Preflight is intentionally never paid.
PAID_WORKFLOW_MODES = {
    WORKFLOW: ("single_scene_test", "full_paid"),
    REPO + "/.github/workflows/pentatoon_omni_preflight.yml@refs/heads/main": (),
    REPO + "/.github/workflows/pentatoon_omni_single_test.yml@refs/heads/main": ("single_scene_test",),
    REPO + "/.github/workflows/pentatoon_omni_full_paid.yml@refs/heads/main": ("full_paid",),
}
BUILD = ROOT / "build/omni"
SAMPLE = "reels/omni_smoke.json"
# Standard output rates rounded up, plus a per-request input/thinking allowance.
# https://aistudio.google.com/docs/pricing#gemini-omni-1.2-flash
RATES = {omni_client.DEFAULT_MODEL: {"720p": Decimal(".070"), "1080p": Decimal(".105")}}


class Budget:
    """Reserve every missing shot up front. A retry must fit alongside that reserve."""
    def __init__(self, cap, model, resolution, scenes):
        require(re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,4})?", str(cap)), "Invalid max_cost_usd")
        require(model in RATES and resolution in RATES[model], "Model or rate not verified")
        self.cap = Decimal(str(cap))
        self.spent = Decimal(0)
        def price(seconds):
            subtotal = RATES[model][resolution] * seconds + Decimal(".04")
            return subtotal.quantize(Decimal(".01"), rounding=ROUND_CEILING)

        self.prices = {s["scene_id"]: price(s["seconds"]) for s in scenes}
        self.timing_delta = sum((self.prices[s["scene_id"]] -
                                 price(s.get("_timing", {}).get("baseline_sec", s["seconds"]))
                                 for s in scenes), Decimal("0.00"))
        self.pending = set(self.prices)
        self.estimate = sum(self.prices.values(), Decimal(0))
        if self.estimate > self.cap:
            raise BudgetError(f"Estimated USD {self.estimate:.2f} exceeds cap USD {self.cap:.2f} "
                              f"(auto timing difference USD {self.timing_delta:+.2f})")

    def charge(self, sid):
        reserve = sum(self.prices[k] for k in self.pending - {sid})
        require(self.spent + self.prices[sid] + reserve <= self.cap, "Retry would exceed max_cost_usd")
        self.pending.discard(sid)
        self.spent += self.prices[sid]


def verify_rules():
    lock = read_json(ROOT / "config/studio_rules_lock.json")
    require(lock["status"] == "READ-ONLY" and lock["git_blob"] == RULES_BLOB ==
            pins((ROOT / "PRODUCTION_RULES.md").read_bytes())["git_blob"], "Rules pin mismatch")


def select_ids(args, scenes):
    all_ids = {s["scene_id"] for s in scenes}
    single = args.run_mode == "single_scene_test"
    if single:
        require(re.fullmatch(r"(?:[1-9]|[12][0-9]|30)", args.test_scene_id), "Invalid test_scene_id")
    selected = {int(args.test_scene_id)} if single else all_ids
    require(selected <= all_ids, "Unknown test scene")
    repairs = set()
    if args.resume_run_id:
        require(re.fullmatch("[1-9][0-9]{0,19}", args.resume_run_id), "Invalid resume_run_id")
    if args.regenerate_scenes:
        require(args.resume_run_id and re.fullmatch(r"(?:[1-9]|[12][0-9]|30)(?:,\s*(?:[1-9]|[12][0-9]|30))*", args.regenerate_scenes),
                "Specify resume_run_id and comma-separated scene IDs for repairs")
        repairs = set(map(int, args.regenerate_scenes.split(",")))
        require(repairs <= selected, "Unexpected regenerate_scenes selection")
    return selected, repairs


def authorize(args):
    caller = os.getenv("GITHUB_WORKFLOW_REF", "")
    require(args.approve_paid and os.getenv("APPROVE_PAID") == "true"
            and os.getenv("GITHUB_ACTIONS") == "true" and os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch"
            and caller in PAID_WORKFLOW_MODES and os.getenv("GITHUB_REPOSITORY") == REPO
            and os.getenv("GITHUB_REF") == "refs/heads/main" and os.getenv("GITHUB_RUN_ATTEMPT") == "1"
            and os.getenv("RUN_MODE") == args.run_mode
            and args.run_mode in PAID_WORKFLOW_MODES.get(caller, ()),
            "Paid mode requires explicit approval in a fresh manual main workflow")
    require(all(os.getenv(k, "").strip() for k in ("GEMINI_API_KEY", "TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID")),
            "Missing Gemini or Telegram credentials")


def render_one(scene, m, model, resolution, cache, budget):
    sid = scene["scene_id"]
    if "_input_review" not in scene:
        audit_inputs([scene], [])
    path = cache.raw(sid)
    refs, key = cache.inputs(scene, model, resolution, cache.raw(sid-1))
    cache.scene(sid, key)
    require(cache.lookup(path, key) is None, "Unexpected cached stage before submission")
    attempts = 0

    def before_submit():
        nonlocal attempts
        lint_scene(scene, m["prop_locks"])
        check_submission(scene, refs)
        budget.charge(sid)
        attempts += 1
        cache.mark(path, key, "submitting", attempts=attempts, estimated_run_usd=str(budget.spent))

    try:
        omni_client.generate_clip(scene_id=sid, prompt=scene["prompt"], references=refs,
                                  seconds=scene["seconds"], model=model, resolution=resolution,
                                  output=path, before_submit=before_submit,
                                  max_retries_per_scene=m["max_retries_per_scene"])
    except (omni_client.InvalidClip, omni_client.OmniError, StudioError) as exc:
        # A failed GET or a timeout may follow a successful POST. Keep its charge locked.
        if attempts:
            provider = isinstance(exc, omni_client.OmniError)
            pending = provider and not exc.definite_rejection
            status = "submitting" if pending else "failed"
            category = exc.category if provider else ("invalid_clip" if isinstance(
                exc, omni_client.InvalidClip) else "local_check")
            cache.mark(path, key, status, attempts=attempts, estimated_run_usd=str(budget.spent),
                       category=category)
            review = scene["_input_review"]
            advice = ("Check provider status and billing before any repair." if pending else
                      "Review the scene directions, dialogue and reference images before manual repair."
                      if category == "content_review" else "Review the failure before manual repair.")
            save_json(path.parent / "failure.json", {
                "scene_id": sid, "category": category, "phase": exc.phase if provider else "local",
                "http_status": exc.status if provider else None, "attempts": attempts,
                "automatic_retry": False, "billing": "UNVERIFIED", "cache_status": status,
                "generation_hash": key, "prompt_sha256": review["prompt_sha256"],
                "references": [p.name for p in refs], "speakers": review["speakers"],
                "completed_scenes": sorted(int(name.split("/")[0].split("_")[1])
                                           for name, row in cache.data["stages"].items()
                                           if row["status"] == "done"),
                "next_step": advice,
            })
            print(f"Scene {sid}: {category}. {advice} See {path.parent.name}/failure.json.", flush=True)
        raise
    cache.mark(path, key, "done", attempts=attempts, estimated_run_usd=str(budget.spent))


def _preflight(args, folder):
    verify_rules()
    paid = not args.dry_run and args.run_mode != "dry_run"
    if paid:
        authorize(args)
    require(re.fullmatch(r"reels/[a-zA-Z0-9_-]+\.json", args.manifest), "Use a manifest under reels/")
    validate_catalog()
    m = prepare(read_json(project_path(args.manifest)), recovering=bool(args.resume_run_id))
    validate_master(m)
    reviewed_titles(m)
    model = m.get("model_id") or os.getenv("OMNI_MODEL_ID") or omni_client.DEFAULT_MODEL
    require(model in RATES, "Unsupported or unpriced Omni model")
    selected, repairs = select_ids(args, m["scenes"])
    if paid:
        require(not (folder / "cache_manifest.json").exists(), "Use a clean workflow run for paid execution")
    binding = dict(engine="omni", repo=REPO, reel_id=m["reel_id"], mode=args.run_mode,
                   test=args.test_scene_id if args.run_mode == "single_scene_test" else None,
                   run=os.getenv("GITHUB_RUN_ID", "local"), commit=os.getenv("GITHUB_SHA", "local"),
                   resume=args.resume_run_id)
    cache = OmniCache(folder, binding=binding, regenerate=repairs)
    if args.resume_run_id:
        cache.restore_omni(ROOT / "build/resume.zip", read_json(ROOT / "build/resume.json"))
    misses = cache.plan(m["scenes"], selected, model, args.resolution)
    shots = [s for s in m["scenes"] if s["scene_id"] in selected]
    audit_inputs(m["scenes"], m["warnings"])
    print(f"Local prompt, speech and reference checks passed for {len(m['scenes'])} scenes. "
          "Provider moderation is not tested offline.", flush=True)
    budget = Budget(args.max_cost_usd, model, args.resolution, [s for s in shots if s["scene_id"] in misses])
    if not paid:
        # Build the real REST image parts offline. A new anchor can be added only
        # after its predecessor has been rendered and validated.
        for s in shots:
            if s["scene_id"] not in misses:
                continue
            omni_client.payload(s["references"], s["prompt"], s["seconds"], args.resolution, model)
    seconds = sum(s["seconds"] for s in shots)
    plan = describe(m, shots, misses, model, args.resolution, budget)
    save_json(folder / "plan.json", plan)
    for warning in plan["warnings"]:
        print("WARN " + warning, flush=True)
    print(f"Per-scene rule compliance | {plan['pacing_profile']} | offline inputs and edit plan only")
    for item in plan["shots"]:
        matrix = " | ".join(f"{name}={status}" for name, status in item["rule_compliance"].items())
        print(f"Scene {item['scene']} | {matrix}", flush=True)
    if m["schema_version"] == "omni-2.3.1":
        for item in plan["shots"]:
            t = item["timing"]
            print(f"Scene {item['scene']}: {t['words']} words | minimum {t['minimum_sec']}s | "
                  f"assigned {t['assigned_sec']}s | hold {t['hold_sec']:.2f}s | "
                  f"anchor {item['depends_on']} | {t['status']}")
    print("Preflight checks", plan["checks"], flush=True)
    print(f"FULL PREFLIGHT PASS | {model} | {len(shots)} scenes | {seconds}s | {args.resolution} 9:16 | "
          f"reuse {len(selected - misses)} | estimated USD {budget.estimate:.2f} | cap USD {budget.cap:.2f}", flush=True)
    return paid, shots, misses, m, model, cache, budget, binding


def execute(args, folder=BUILD):
    try:
        paid, shots, misses, m, model, cache, budget, binding = _preflight(args, folder)
    except StudioError as exc:
        if args.dry_run or args.run_mode == "dry_run":
            save_json(folder / "plan.json", blocked(exc, omni_client.redact(str(exc))))
        raise
    if not paid:
        print("Paid API calls: 0 | Workflow dispatches: 0 | Deleted files: 0")
        return
    for s in shots:
        if s["scene_id"] in misses:
            render_one(s, m, model, args.resolution, cache, budget)
    clips = [cache.raw(s["scene_id"]) for s in shots]
    _, _, report = master_reel(dict(m, scenes=shots), clips, folder)
    report["estimated_run_usd"] = str(budget.spent)
    save_json(folder / "qa_report.json", report)
    deliver(m, folder, binding["run"], budget.spent)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", "--manifest-path", default=os.getenv("MANIFEST_PATH", SAMPLE))
    parser.add_argument("--run-mode", choices=["dry_run", "single_scene_test", "full_paid"], default="dry_run")
    parser.add_argument("--test-scene-id", default=os.getenv("TEST_SCENE_ID", "1"))
    parser.add_argument("--resolution", choices=["720p", "1080p"], default=os.getenv("RESOLUTION", "720p"))
    parser.add_argument("--resume-run-id", default=os.getenv("RESUME_RUN_ID", ""))
    parser.add_argument("--regenerate-scenes", default=os.getenv("REGENERATE_SCENES", ""))
    parser.add_argument("--max-cost-usd", default=os.getenv("MAX_COST_USD", "8.00"))
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--approve-paid", action="store_true")
    return parser.parse_args(argv)


def main():
    args = parse_args()
    try:
        if args.dry_run or args.run_mode == "dry_run":
            # Independent plans may change resolution, manifest and scope freely.
            # Export the review evidence without persisting restored raw media twice.
            with TemporaryDirectory() as tmp:
                work = Path(tmp)
                try:
                    execute(args, work)
                finally:
                    for src in [work / "plan.json", work / "cache_manifest.json", *work.glob("scene_*/prompt.txt")]:
                        if src.is_file():
                            dest = BUILD / "preflight" / src.relative_to(work)
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copyfile(src, dest)
        else:
            execute(args)
    except Exception as exc:
        safe = str(exc) if isinstance(exc, (StudioError, omni_client.OmniError, omni_client.InvalidClip,
                                           RuntimeError)) else type(exc).__name__
        print("Stopped safely — " + omni_client.redact(safe), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

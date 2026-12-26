"""Serializable preflight evidence. Recovery and submission still use the original shot inputs."""
from core.omni_compliance import compliance
from core.omni_events import lines
from core.omni_performance import capabilities
from core.omni_timing import TimingError
from core.studio_common import StudioError


class ContinuityError(StudioError):
    pass


class BudgetError(StudioError):
    pass


def blocked(error, reason):
    result = {"engine_version": "2.3.1", "status": "BLOCKED", "errors": [reason],
              "checks": {"technical": "FAIL", "dialogue_timing": "NOT_CHECKED",
                         "continuity": "NOT_CHECKED", "budget": "NOT_CHECKED"}}
    if isinstance(error, TimingError):
        result["checks"]["dialogue_timing"] = "BLOCKED"
        result["timing"] = error.timing
    elif isinstance(error, ContinuityError):
        result["checks"]["continuity"] = "BLOCKED"
    elif isinstance(error, BudgetError):
        result["checks"]["budget"] = "BLOCKED"
    return result


def describe(m, shots, misses, model, resolution, budget):
    rows, warnings = [], list(m["warnings"])
    for s in shots:
        sid = s["scene_id"]
        anchor = s.get("continuity_from_prev", False)
        timing = s.get("_timing")
        if timing is None:
            # Legacy manifests use whitespace counts and advisory timing only.
            turns = lines(s)
            n = sum(len(t["dialogue"].split()) for t in turns)
            pauses = sum(t.get("pause_before_sec", 0) for t in turns)
            speed = s.get("speed_multiplier", s.get("speed", 1.15 if s["action_type"] in
                          ("run", "chase", "running", "chase_run", "slapstick") else 1.05))
            timing = dict(speed=speed, words=n, pauses_sec=pauses, speaker_count=len(turns),
                          minimum_sec=s["_recommended"], assigned_sec=s["seconds"],
                          estimated_edited_sec=round(s["seconds"] / speed, 3),
                          status="WARNING" if s["_recommended"] > s["seconds"] else "PASS")
        sfx_count = len(s.get("sfx_events", [])) + int(sid == 1 and bool(m.get("hook_stinger_sfx")))
        matrix, notes = compliance(m, s, timing, sfx_count)
        warnings.extend(f"Scene {sid} {rule}: {message}" for rule, message in notes.items())
        rows.append(dict(rule_compliance=matrix, rule_notes=notes, scene=sid, seconds=s["seconds"], timing=timing, reuse=sid not in misses,
                         input_review=s["_input_review"],
                         references=[p.name for p in s["references"]], anchor=anchor,
                         depends_on=sid-1 if anchor else None, continuity=s.get("_state", {}),
                         action=s["action_type"], shot=s.get("_shot", s["shot_type"]),
                         beat=s.get("beat", s.get("archetype")), camera_fx=s["camera_fx"],
                         event_plan=s.get("_events", []), bgm_mood=s.get("bgm_mood", "normal"),
                         bgm_freeze_drop=s.get("bgm_freeze_drop"), sfx_count=sfx_count))
    warning = any("word budget" in w for w in m["warnings"])
    state_warning = any("Background changes" in w for w in m["warnings"]) or any(
        s.get("_state", {}).get("warnings") for s in m["scenes"])
    return dict(engine_version="2.3.1", schema_version=m["schema_version"], model=model,
                resolution=resolution, seconds=sum(s["seconds"] for s in shots), scene_count=len(shots),
                estimated_edited_sec_before_trim=round(sum(r["timing"]["estimated_edited_sec"]
                                                          for r in rows), 3),
                pacing_profile=m.get("pacing_profile", "legacy"),
                compliance_scope="OFFLINE_INPUTS_AND_EDIT_PLAN",
                status="WARNING" if warnings else "PASS", warnings=warnings, errors=[],
                checks=dict(technical="PASS", provider_moderation="NOT_CHECKED",
                            dialogue_timing="WARNING" if warning else "PASS",
                            continuity="WARNING" if state_warning else "PASS", budget="PASS",
                            creative_review="REVIEW_REQUIRED", optional_semantic_qa=capabilities()),
                comedy_review=m.get("comedy_review", []), estimated_usd=str(budget.estimate),
                max_cost_usd=str(budget.cap), automatic_timing_delta_usd=str(budget.timing_delta), shots=rows)

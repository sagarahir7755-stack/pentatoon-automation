"""Evidence for validated offline inputs and planned edits, independent of render QA."""
import re

from core.camera_director import SAFE_FRAMING
from core.omni_direction import forbidden_boilerplate
from core.omni_events import lines


# Advisory only. A word match cannot predict a provider decision. Return only
# known matches, never arbitrary manifest text, identifiers or entire prompts.
_REVIEW = re.compile(
    r"\b(?:terror|terrified|terrifying|horror|horrific|wicked(?:ly)?|conspiratorial(?:ly)?|"
    r"menacing(?:ly)?|intimidating|threat(?:s|en(?:s|ing)?)?|violence|violent(?:ly)?)\b", re.I)


def review_terms(value):
    if isinstance(value, dict):
        value = value.values()
    elif isinstance(value, str):
        return {word.lower() for word in _REVIEW.findall(value.replace("_", " "))}
    elif not isinstance(value, list):
        return set()
    return {word for part in value for word in review_terms(part)}


def compliance(manifest, scene, timing, sfx_count):
    """Evaluate the effective shot against its full reel, even in a single-shot test."""
    scenes = manifest["scenes"]
    sid = scene["scene_id"]
    previous = scenes[sid - 2] if sid > 1 else None
    text, review = scene["prompt"], scene["_input_review"]
    state = scene.get("_state", {})
    status, notes = {}, {}

    def check(name, applies, ok, issue):
        status[name] = "N/A" if not applies else "APPLIED" if ok else "WARN"
        if status[name] == "WARN":
            notes[name] = issue

    check("single_bg", not manifest["allow_location_changes"],
          scene["background"] == scenes[0]["background"], "Background differs from the opening location")
    anchor = scene.get("continuity_from_prev")
    entry = scene.get("entry_continuity")
    continuity_ok = (not anchor or previous and previous["screen_positions"] == scene["screen_positions"]
                     and ("previous retained frame" in text or "previous final frame" in text))
    check("continuity_lock", anchor or entry or state.get("warnings") or review.get("pose_review"),
          continuity_ok and (not entry or entry in text) and not state.get("warnings")
          and not review.get("pose_review"), "Review the incoming pose, placement or state change")

    resolved = scene["resolved_props"]
    props = set(scene.get("props", [])) | resolved.keys()
    check("prop_memory", props or scene.get("prop_state"),
          bool(props) and all(key in resolved and resolved[key]["geometry"] in text and
                              resolved[key]["state"] in text for key in props)
          and (not scene.get("prop_state") or scene["prop_state"] in text)
          and not any("placement" in w or "prop" in w for w in state.get("warnings", [])),
          "Check the selected prop lock, state and visible handoff")

    speech = lines(scene)
    expressive = review["energetic_turns"]
    check("vocal_energy", speech, not expressive or
          (scene.get("_v231") or scene.get("_viral_engaging")) and not review["historical_cache_only"],
          "Original cached or legacy voice cadence retained on an expressive turn")
    repeated = sid >= 3 and all(s["_shot"] == "medium_two_shot" for s in scenes[sid-3:sid])
    check("shot_variety", previous, not repeated,
          "Three consecutive medium_two_shot framings. Consider a different angle at the next safe cut")
    cues = scene.get("reaction_cues", [])
    events = scene.get("_events", [])
    check("reaction_cue", cues,
          len(cues) == sum(e["kind"] == "reaction" for e in events)
          and all(c["reaction"] in text for c in cues),
          "Check each listener, phrase and compiled reaction")

    # Estimated surplus is footage to inspect, never evidence of silence.
    stop = timing.get("speech_end_sec", .15 + timing["pauses_sec"] + timing["words"] / 2.2)
    spare = (scene["seconds"] - stop) / timing["speed"] - timing.get("hold_sec", .5)
    check("dead_air_guard", speech, timing["status"] == "PASS" and spare < 2
          and all(t.get("pause_before_sec", 0) < 2 for t in speech),
          "Review speech budget and long pauses. Preserve audible endings and timed action")

    mood = scene.get("bgm_mood", "normal")
    drop = scene.get("bgm_freeze_drop")
    change = previous and previous.get("bgm_mood", "normal") != mood
    music_ok = not (drop and mood == "twist_silence")
    if isinstance(drop, dict) and mood != "twist_silence":
        start = next((e["at_sec"] for e in events if e["kind"] == "music"), drop.get("at_sec", 0))
        music_ok = start + drop.get("duration_sec", .8) * timing["speed"] <= scene["seconds"] + .0001
    check("bgm_shift", change or mood != "normal" or drop, music_ok,
          "Drop overlaps full-shot silence or exceeds the planned soundtrack window")
    # validate_master already resolves and probes each requested local file.
    check("sfx_events", sfx_count, not any(w.startswith(f"Scene {sid} sound may") for w in manifest["warnings"]),
          "Local SFX may extend past the retained cut")
    risks = set(scene["_review_terms"])
    if scene.get("_v231"):
        risks.update(review_terms(text))
    check("anti_400_clean", scene.get("_v231") or risks,
          not risks and not forbidden_boilerplate(text),
          "Review English wording: " + ", ".join(sorted(risks)) if risks else "Historical prompt for cached footage only")
    check("safe_zone", True, SAFE_FRAMING in text, "Mobile safe-zone instructions missing")
    return status, notes

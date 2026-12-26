"""Omni 2.3.1 staging and native acting. Editorial effects stay out of generation inputs."""
from __future__ import annotations

import re

from core.camera_director import LENSES, SAFE_FRAMING, SHOTS, camera_direction
from core.motion_rules import ACTIONS, motion_direction
from core.omni_events import lines, word_span
from core.omni_safety_linter import FRAMING
from core.studio_common import require

SCENE_FIELDS = set("""beat delivery_style emphasis_words character_state state_transitions reset_state
emotion_from emotion_to emotion_intensity breathing_style reaction_cues reaction_hold_sec
reaction_action event_times stable_camera prop_focus""".split())
TURN_FIELDS = set("delivery_style emphasis_words emotion_from emotion_to emotion_intensity breathing_style".split())
CHASE = ("run", "chase", "running", "chase_run")


def staging(s, previous, shot, warnings):
    action, cast = s["action_type"], s["cast"]
    require(type(s.get("stable_camera", False)) is bool, "Invalid stable_camera")
    require(type(s.get("prop_focus", False)) is bool and (not s.get("prop_focus") or s.get("props")),
            "prop_focus needs a selected prop")
    if action == "slapstick" or "actor" in s:
        require(s.get("actor") in cast, "Specify a visible actor")
    if "reaction_action" in s:
        require(lines(s), "Use visual_prompt for silent reactions")
    if action == "walk":
        require(s.get("travel_direction") in ("left_to_right", "right_to_left", "away", "toward"),
                "Walk needs a travel direction")
    if action in CHASE or action == "running_dialogue":
        direction = s.get("travel_direction")
        require(direction in ("left_to_right", "right_to_left"), "Specify lateral travel direction")
        require(not s.get("stable_camera"), "Tracking cannot use a locked-off camera")
        require(not (previous and previous["action_type"] == action == "running_dialogue"
                     and previous["cast"] == cast and previous["shot_type"] == s["shot_type"]),
                "Avoid consecutive identical running conversations")
        if previous and previous["action_type"] in (*CHASE, "running_dialogue") and (
                previous["background"] == s["background"] and not s.get("reset_state")):
            require(previous["travel_direction"] == direction, "Inconsistent travel direction")
        if action in ("chase", "running_dialogue"):
            require(len(cast) <= 2 and s.get("runner") ==
                    (cast[-1] if direction == "left_to_right" else cast[0]),
                    "Runner must lead in the travel direction")
        if action in CHASE:
            require(not lines(s), "Use running_dialogue for speaking runners")
            return "side_profile_track"
        require(lines(s) and shot != "side_profile_track" and not re.search(
            r"(?i)side[_ -]?profile|90.degree|pure profile|hidden mouth|obscured lips",
            s["shot_type"] + " " + s["visual_prompt"]), "Running dialogue needs visible three-quarter faces")
        return "medium_two_shot" if len(cast) == 2 else "establishing_wide"
    if lines(s):
        require(shot != "side_profile_track", "Speaking face cannot be hidden")
    if len(lines(s)) == 2 and shot in ("over_the_shoulder", "tight_closeup_reaction"):
        shot = "medium_two_shot"
    if s.get("prop_focus") or (s.get("props") and (s.get("post_speech_action") or
            re.search(r"(?i)\b(?:taps?|waist|hands? over|grips?|contact)\b", s["visual_prompt"]))):
        if shot in ("tight_closeup_reaction", "over_the_shoulder"):
            warnings.append(f"Scene {s['scene_id']}: widened framing for visible prop contact")
            shot = "medium_two_shot" if len(cast) > 1 else "establishing_wide"
    return shot


_EXPRESSIVE_STYLES = {"argument", "emotional", "breathless", "reveal"}
_HIGH_ENERGY = re.compile(
    r"\b(?:high[\W_]*energy|fast|loud(?:ly)?|frantic(?:ally)?|panic\w*|urgent(?:ly)?|"
    r"excit\w*|energetic\w*|angry|angrily|furious\w*|intense\w*|yell\w*|shout\w*|scream\w*|"
    r"argument\w*|emotional\w*|reveal|breathless\w*|booming|roar\w*|startled|shocked|explosive\w*|dramatic\w*|"
    r"wail\w*|overact\w*|melodramatic\w*|wild(?:ly)?|squeal\w*|squeak\w*|stunned|bellow\w*|"
    r"rapid\w*|thunderous|exclaim\w*|brisk\w*|terrified|trembling|desperate\w*|exaggerated|punchy)\b", re.I)
_UNWANTED = re.compile(r"\b(?:zero[\s_-]+violence|physical[\s_-]+contact)\b", re.I)
_FLAT = re.compile(r"\b(?:steady pace|measured with short pauses pace|"
                   r"natural at about 2\.2 words per second)\b", re.I)


def forbidden_boilerplate(text):
    return bool(_UNWANTED.search(text))


def is_energetic(s, turn):
    default = "breathless" if s.get("action_type") == "running_dialogue" else "natural"
    style = turn.get("delivery_style", s.get("delivery_style", default))
    direction = turn.get("vocal_direction", s.get("vocal_direction", ""))
    return style in _EXPRESSIVE_STYLES or bool(_HIGH_ENERGY.search(direction.replace("_", " ")))


def acting_direction(s, turn):
    value = turn.get("vocal_direction", s.get("vocal_direction", ""))
    if is_energetic(s, turn) and _FLAT.search(value):
        return _FLAT.sub("", value).strip(" ,.;")
    return value


def voice_identity(s, turn, voice_dna):
    """Separate the mutable performance clause from the locked register and timbre."""
    if not is_energetic(s, turn):
        return voice_dna
    # This exact clause is common to all pinned voices. Never split pitch or timbre
    # by character count, and never edit the underlying character registry.
    return re.sub(r", [^,.]+ energy, [^,.]+ pace(?=\.)", "", voice_dna, count=1)


def _acting(s, dna, *, frozen):
    result = []
    speech = lines(s)
    timing = s["_timing"]
    if not speech:
        silence = ("Silent action only. Closed mouths. No dialogue or vocalization. " if frozen
                   else "No dialogue or vocalization. Closed mouths. ")
        return [silence + s["acting"]]
    finish = s["seconds"] - timing["hold_sec"] * timing["speed"]
    result += [
        "Only one voice at a time. Keep mouths clear in front three-quarter view. Synchronize only "
        "the active mouth. Speak each line exactly once in order with no extra words or overlap.",
        "Natural Hindi, light Bhojpuri inflection. Keep each speaker's timbre. Match expression, "
        "breath and cadence to the turn. Turn directions override the scene mood and pace. "
        "Never read instructions aloud.",
        f"Allow 0.15s opening. Finish by {finish:.3f}s. Leave the remaining time for a silent, moving reaction.",
    ] if frozen else [
        "Speak each line exactly once in order, without overlap, extra words or reading directions. "
        "Keep the speaker's mouth visible in three-quarter view. Sync only the active mouth. "
        "Each turn directs expression, breath and cadence over the baseline. Listeners react silently on cue.",
        f"Allow 0.15s opening. Finish by {finish:.3f}s, then react silently.",
    ]
    directions = [turn.get("vocal_direction", s.get("vocal_direction", "")) if frozen
                  else acting_direction(s, turn) for turn in speech]
    if not frozen and len(speech) == 2 and directions[0] and directions[0] == directions[1]:
        result.append("Both voices: " + directions[0])
        directions = ["", ""]
    names = {k: f"{s['screen_positions'][k]} {s['public_names'][k]}" for k in s["cast"]}
    for i, (turn, plan) in enumerate(zip(speech, timing["turns"]), 1):
        who = turn["speaker"]
        delay = plan["pause_sec"]
        start = "After the opening" if i == 1 else "After the previous voice stops"
        wait = f"pause {delay:g}s with mouths closed" if delay else "begin immediately"
        result.append(f"Turn {i}. {start}, {wait}. Only {names[who]} speaks.")
        voice = dna[who]["voice_dna"]
        direction = directions[i - 1]
        if frozen:
            result.append("Voice identity: " + voice)
            result.append(f"Delivery: {plan['profile']} at about {plan['wps']:g} words per second. " + direction)
            details = [f"{k.replace('_',' ')} {turn[k]}" for k in
                       ("emotion_from", "emotion_to", "emotion_intensity", "breathing_style") if k in turn]
            if details:
                result.append("Turn overrides baseline: " + ", ".join(details))
        else:
            # The state tracker already includes each actor's emotional arc and breathing.
            # Numerical speech budgets still govern validation, not expressive performances.
            result.append("Voice identity: " + voice_identity(s, turn, voice))
            style = plan["profile"]
            if is_energetic(s, turn):
                delivery = "" if style == "natural" else style + ". "
            else:
                delivery = f"{style} at about {plan['wps']:g} words per second. "
            if delivery or direction:
                result.append(("Delivery: " + delivery + direction).rstrip())
        if plan["emphasis_positions"]:
            result.append("Stress spoken word numbers " + ", ".join(map(str, plan["emphasis_positions"])))
        for listener in (k for k in names if k != who):
            suffix = (" during this turn, listening with eyes and posture. Do not anticipate the reveal."
                      if frozen else ".")
            result.append(f"{names[listener]} keeps mouth firmly closed" + suffix)
        for cue in s.get("reaction_cues", []):
            index, first, end = word_span(s, cue)
            if index == i - 1:
                result.append(f"Only {cue.get('delay_sec', 0):g}s AFTER hearing words {first+1}–{end} "
                              f"of this line, {names[cue['character']]} reacts silently at intensity "
                              f"{cue.get('intensity', .5):g}/1: {cue['reaction']}")
        result.append("Say exactly in Hindi: " + turn["dialogue"])
    return result


def _camera(s, *, frozen):
    # Crop describes the field of view. The reference and acting establish the location.
    shot, count = s["_shot"], len(s["cast"])
    framing = SHOTS[shot]
    if not frozen and shot == "medium_two_shot":
        framing = "Crisp medium two-shot with readable hands, both figures in frame for broad movements."
    if shot == "medium_two_shot" and count != 2:
        framing = ("Medium three-shot, all three faces visible in separate lanes, one active "
                   "speaker at most." if count == 3 else "Medium single, face and hands visible.")
    slots = ", ".join(f"{s['public_names'][k]} stays {s['screen_positions'][k]}" for k in s["cast"])
    if s.get("continuity_from_prev"):
        crop = "Match the retained composition first. Preserve the camera side throughout."
    else:
        crop = ("Crop A: wider view of this setting." if s["background_crop_mode"] == "crop_a"
                else "Crop B: tighter view of this setting.")
    return f"{framing} {LENSES[shot]}. {SAFE_FRAMING} Keep the 180-degree axis. {slots}. {crop}"


def compile_directed(s, lighting, dna, dry_audio, no_text, *, previous_format=False, frozen=False):
    cast = s["cast"]
    # Both historical formats reconstruct exact cache keys only for completed clips.
    frozen = frozen or previous_format
    framing = FRAMING if previous_format else (
        "Original family-friendly 3D village cartoon comedy with fictional adult characters. "
        "Expressive, rounded features, warm material shading and playful staged acting.")
    result = [framing, f"One continuous {s['seconds']}s vertical shot, no internal cuts.",
              f"Reference 1: background. Preserve {lighting} lighting and shadows.",
              f"Exactly {len(cast)} visible characters. No bystanders or extra hands."]
    for i, k in enumerate(cast, 2):
        result.append(f"Reference {i}: {s['screen_positions'][k]} {s['public_names'][k]}. "
                      + dna[k]["visual_dna"])
    if s.get("continuity_from_prev"):
        result.append(f"Reference {len(cast)+2}: previous retained frame. Match pose, gaze, hands "
                      "and objects from frame zero before continuing the action.")
    result.append("Preserve faces, costumes, adult proportions and relative scale. Reference expressions "
                  "are temporary. Follow the current emotions and poses. Grounded feet. "
                  "Never face the lens. Stable object geometry and supported five-finger grips.")
    for key, rule in s["resolved_props"].items():
        result.append(key + ": " + " ".join(dict.fromkeys([rule["geometry"], rule["state"]])))
    for key in ("entry_continuity", "prop_state", "emotional_state"):
        if s.get(key):
            result.append(f"{key}: {s[key]}")
    result.extend(s["_state_lines"] if frozen else dict.fromkeys(s["_state_lines"]))
    if s["scene_id"] == 1:
        result.append("Start mid-action at 0.0s with a clear visual hook within two seconds.")
    result.append(s["visual_prompt"])
    action = s["action_type"]
    if action == "running_dialogue":
        lead = s["public_names"][s["runner"]]
        result.append(f"{lead} leads {s['travel_direction']} in panic. Track diagonally at matching "
                      "speed with clear front three-quarter faces. Any pursuer scowls behind. Keep running "
                      "through every breath and reply, no smiles. Alternate grounded strides and arm swings "
                      "with dust, swinging cloth and receding scenery. No sliding or stopping to talk.")
    else:
        kind = "run" if action in ("running", "chase_run") else (action if action in ACTIONS else "reaction")
        if kind == "slapstick":
            lead = s["public_names"][s["actor"]]
            result.append(lead + (" leads: prepare, playful action, contact, visible recoil, safe recovery."
                                  if frozen else " leads the gag."))
        if not frozen and kind in ("run", "chase"):
            runner = s["public_names"].get(s.get("runner"), "runner")
            result.append(f"At 0.0s already mid-stride, {runner} travels {s['travel_direction']}. "
                          "Grounded push-off, alternating strides, cloth swing and tiny footfall dust. "
                          "Scowling pursuer, panicked runner, ZERO smiling. Keep moving throughout.")
        elif kind in ("walk", "run", "chase", "slapstick"):
            result.append(motion_direction(dict(s, action_type=kind)))
    result.append("Subtle breathing, blinks and purposeful eye movement. Never freeze or bob mechanically."
                  if frozen else "Natural breaths, blinks and eye movement.")
    result.extend(_acting(s, dna, frozen=frozen))
    if s.get("reaction_action"):
        result.append("After speech: " + s["reaction_action"])
    if s.get("exit_state"):
        result.append("End pose: " + s["exit_state"])
    if s.get("event_times"):
        result.append("Action marks in native seconds: " +
                      ", ".join(f"{k} {v:g}" for k, v in sorted(s["event_times"].items())))
    result.append(camera_direction(dict(s, speaker=None, shot_type=s["_shot"]))
                  if previous_format else _camera(s, frozen=frozen))
    if s.get("stable_camera"):
        result.append("Keep camera locked off with stable composition.")
    if s.get("prop_focus"):
        result.append("Keep the prop, contact point and reacting face together within the safe zone.")
    result.extend([dry_audio, no_text])
    if not frozen:
        # Do not silently rewrite dialogue, pinned references or voice identities.
        for i, row in enumerate(result):
            if forbidden_boilerplate(row):
                require(not row.startswith(("Say exactly in Hindi:", "Reference ", "Voice identity:")),
                        "Review conflicting wording in locked dialogue or reference")
                result[i] = _UNWANTED.sub(lambda m: "gentle staged comedy" if m[0].lower().startswith("zero")
                                          else "touch", row)
    return "\n".join(result)

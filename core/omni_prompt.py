"""Normalize and compile the exact, ordered inputs for native Omni shots."""
from __future__ import annotations

from copy import deepcopy
import math
import re

from core.camera_director import camera_direction, validate_camera, SHOTS
from core.motion_rules import motion_direction, ACTIONS
from core.omni_compliance import review_terms
from core.omni_direction import (SCENE_FIELDS, TURN_FIELDS, compile_directed, is_energetic,
                                 staging, voice_identity)
from core.omni_events import FX, lines, validate_events
from core.omni_state import StateTracker
from core.omni_plan import ContinuityError
from core.omni_timing import plan_timing, validate_profiles, comedy_review
from core.omni_master import BGM_MOODS, FREEZE_SECONDS
from core.omni_safety_linter import FRAMING, lint_scene, lint_text
from core.prompt_compiler import WORLD_LOCK
from core.studio_common import ROOT, StudioError, file_hash, number, project_path, read_json, require
from core.voice_registry import approved_hindi_profile

DRY_AUDIO = ("CLEAN DRY HINDI DIALOGUE + SUBTLE NATURAL FOLEY ONLY — STRICTLY ZERO BACKGROUND MUSIC, "
             "ZERO SOUNDTRACK, ZERO LAUGH TRACK, ZERO CROWD CHATTER")
NO_TEXT = "ZERO subtitles, captions, speech bubbles, floating text, gibberish letters, logos, or stickers"
TOP = set("""schema_version reel_id brand model_id lighting_lock prop_locks mid_action_hook scenes
telegram_titles max_retries_per_scene watermark music_file hook_stinger_sfx allow_location_changes
pacing_profile""".split())
CONTINUITY = ("entry_continuity", "prop_state", "emotional_state", "exit_state")
TURN = {"speaker", "dialogue", "vocal_direction", "pause_before_sec"}
SCENE = set("""scene_id archetype action_type cast screen_positions background background_crop_mode
speaker dialogue tts_text emotion shot_type visual_prompt props camera_fx bgm_freeze_drop sfx_events
continuity_from_prev allow_fourth_wall end_tail_sec post_speech_action travel_direction runner actor
action_seconds speed duration_sec speed_multiplier dialogue_turns vocal_direction bgm_mood""".split()).union(CONTINUITY)


def _camera_shot(scene):
    shot = scene['shot_type']
    # Keep the replier's face visible when the speaking role switches.
    if len(scene.get("dialogue_turns", [])) == 2 and shot == "over_the_shoulder":
        return "medium_two_shot"
    if shot in SHOTS:
        return shot
    if scene['action_type'] in ('run', 'chase', 'running', 'chase_run'):
        return 'side_profile_track'
    if '85mm' in shot.casefold():
        return 'tight_closeup_reaction'
    if '35mm' in shot.casefold():
        return 'establishing_wide'
    return 'medium_two_shot'


def _speech_seconds(words, pauses):
    return math.ceil(words / 2.2 + 1.5 + pauses)


def clip_seconds(words, action_seconds=3, *, pauses=0):
    if words:
        require(type(words) is int and words > 0, "Expected a positive word count")
        return min(15, max(3, _speech_seconds(words, pauses)))
    require(type(action_seconds) is int, "Action duration must be integer seconds")
    return min(15, max(3, action_seconds))


def _voice(scene, speaker, voices):
    require(isinstance(speaker, str) and speaker in scene["cast"] and approved_hindi_profile(voices.get(speaker)),
            "One visible speaker with a locked Hindi profile required")


def _speech(scene, voices):
    """Validate one unambiguous source of speech and return spoken words and pauses."""
    if "dialogue_turns" in scene:
        turns = scene["dialogue_turns"]
        require(isinstance(turns, list) and 1 <= len(turns) <= 2, "Use one or two dialogue_turns")
        for key in ("speaker", "dialogue", "tts_text"):
            require(scene.pop(key, None) in (None, ""), "Do not mix dialogue_turns with legacy speech")
        words, pauses = 0, 0.
        for turn in turns:
            require(isinstance(turn, dict) and turn.keys() <= (TURN | TURN_FIELDS if scene.get("_v231") else TURN), "Invalid dialogue turn fields")
            _voice(scene, turn.get("speaker"), voices)
            line = turn.get("dialogue")
            require(isinstance(line, str) and line.strip(), "Each turn needs spoken dialogue")
            pause = turn.get("pause_before_sec", 0)
            require(number(pause, 0, 15), "Invalid pause_before_sec")
            words += len(line.split())
            pauses += pause
        if len(turns) == 2:
            require(len(scene["cast"]) == 2 and turns[0]["speaker"] != turns[1]["speaker"],
                    "Two turns need two different visible LEFT and RIGHT speakers")
        require(_camera_shot(scene) != "side_profile_track" and scene["action_type"] not in
                ("run", "chase", "running", "chase_run"), "Keep speaking faces in front three-quarter view")
        return words, pauses

    scene.setdefault("tts_text", scene.get("dialogue", ""))
    speaker = scene.get("speaker")
    native, line = scene.get("tts_text", ""), scene.get("dialogue", "")
    if speaker is None:
        require(not native and not line, "Silent action only")
        require("vocal_direction" not in scene, "Vocal direction needs speech")
        return 0, 0.
    _voice(scene, speaker, voices)
    require(scene["shot_type"] != "side_profile_track",
            "Speaker must be visible in a front three-quarter view")
    require(isinstance(line, str) and line.strip() and isinstance(native, str) and native.strip(), "Speaking scene needs dialogue")
    require(not re.search(r"[\u0900-\u097f]", line) or line == native, "Conflicting spoken text")
    return len(native.split()), 0.


def _engaging_pace(m, scene):
    """Adjust playback only. Native speech budgets are never divided by this speed."""
    scene["_viral_engaging"] = True
    hook = m.get("hook_stinger_sfx")
    if hook and scene["scene_id"] == 1:
        scene["_hook_stinger_sec"] = hook.get("duration_sec", .5) if isinstance(hook, dict) else .5
    speech = lines(scene)
    if not speech:
        return
    target = 1.10 if any(is_energetic(scene, t) for t in speech) else 1.08
    speed = scene.get("speed_multiplier", target)
    require(number(speed, .5, 1.2 if scene.get("_v231") else 2.), "Invalid speech speed_multiplier")
    scene["speed_multiplier"] = min(1.12, max(1.06, speed))
    if speed != scene["speed_multiplier"]:
        m["warnings"].append(f"Scene {scene['scene_id']}: viral_engaging adjusted speech playback "
                             f"from {speed:g}x to {scene['speed_multiplier']:g}x")


def prepare(manifest, *, recovering=False):
    m = deepcopy(manifest)
    strict = m.get("schema_version") == "omni-2.3.1"
    require(set(m) <= (TOP | {"delivery_rates"} if strict else TOP)
            and (strict or m["schema_version"] in ("omni-2.2", "omni-2.3")) and m["brand"] == "@pentatoon7",
            "Expected PentaToon Omni 2.2, 2.3 or 2.3.1 manifest")
    require("pacing_profile" not in m or m["pacing_profile"] == "viral_engaging",
            "Omit pacing_profile for legacy playback or use viral_engaging")
    tracker = StateTracker()
    profiles = validate_profiles(m.get("delivery_rates", {}))
    require(type(m.setdefault("allow_location_changes", False)) is bool, "allow_location_changes must be boolean")
    m["warnings"] = []
    location_changes = []
    require(re.fullmatch("[a-z0-9_]{1,64}", m["reel_id"]), "Invalid reel ID")
    lint_text(m["reel_id"])
    require(1 <= len(m["scenes"]) <= 30, "Use 1–30 scenes")
    retries = m.setdefault("max_retries_per_scene", 1)
    require(type(retries) is int and retries in (0, 1) and type(m.get("watermark", False)) is bool,
            "Invalid retry or watermark policy")
    require(isinstance(m["telegram_titles"], list) and len(m["telegram_titles"]) == 3, "Three titles required")
    for title in m["telegram_titles"]:
        lint_text(title)
    locks = m.setdefault("prop_locks", {})
    require(isinstance(locks, dict) and all(isinstance(k, str) and re.fullmatch(r"[a-z0-9_]+", k) and isinstance(v, str) and v.strip() for k, v in locks.items()), "Invalid prop locks")
    dna = read_json(ROOT / "config/character_dna.json")["characters"]
    voices = read_json(ROOT / "config/voices.json")["voices"]
    lights = read_json(ROOT / "config/background_lighting.json")
    bgs = {r["path"]: r["sha256"] for r in read_json(ROOT / "backgrounds_manifest.json")["backgrounds"]}
    emotions = read_json(ROOT / "config/emotion_presets.json")["presets"]
    axis, previous, checked = {}, None, set()
    for i, s in enumerate(m["scenes"], 1):
        require(set(s) <= (SCENE | SCENE_FIELDS if strict else SCENE) and type(s["scene_id"]) is int and s["scene_id"] == i,
                f"Scene {i} has unsupported fields or order")
        require(s.get("allow_fourth_wall") is False and type(s.get("continuity_from_prev", False)) is bool,
                "Require allow_fourth_wall false and boolean continuity")
        for field in ("emotion", "shot_type", "action_type"):
            require(isinstance(s.get(field), str) and bool(s[field].strip()), f"Invalid {field}")
            lint_text(s[field])
        require(s["background"] in lights and lights[s["background"]] == m["lighting_lock"],
                f"Scene {i} violates lighting_lock")
        if previous and previous["background"] != s["background"] and not m["allow_location_changes"]:
            location_changes.append(str(i))
        cast = s["cast"]
        require(isinstance(cast, list) and 1 <= len(cast) <= 3 and set(cast) <= dna.keys(),
                "Use one to three active characters")
        sides = s["screen_positions"]
        require(len(set(cast)) == len(cast) and set(sides) == set(cast), "Bind each character once")
        require([sides[x] for x in cast] in (["LEFT"], ["CENTER"], ["LEFT", "RIGHT"], ["LEFT", "CENTER", "RIGHT"]), "Bind cast left to right")
        if s.get("continuity_from_prev"):
            if not previous or previous["cast"] != cast or previous["background"] != s["background"]:
                raise ContinuityError("Continuity needs matching previous cast and setting")
        s["public_names"] = {k: dna[k]["public_name"] for k in cast}
        if strict:
            s["_v231"] = True
        words, pauses = _speech(s, voices)
        if strict:
            try:
                tracker.apply(s, previous, m["warnings"])
            except StudioError as exc:
                raise ContinuityError(f"Scene {i}: {exc}") from exc
        if (not s.get("reset_state") and previous and previous.get("exit_state") and previous["background"] == s["background"]
                and previous["screen_positions"] == sides):
            s.setdefault("entry_continuity", previous["exit_state"])
        if previous and (previous["cast"] != cast or previous["background"] != s["background"]
                         or s.get("reset_state") or s.get("state_transitions")):
            axis = {}
        shot = _camera_shot(s)
        if strict:
            shot = staging(s, previous, shot, m["warnings"])
        s["_shot"] = shot
        camera_scene = dict(s, shot_type=shot, action_type=s["action_type"] if s["action_type"] in ACTIONS else "reaction")
        validate_camera(camera_scene, previous, axis)
        action = s["action_type"]
        if action in ('run', 'chase', 'running', 'chase_run'):
            require(not previous or previous['action_type'] not in ('run', 'chase', 'running', 'chase_run'), 'Consecutive chase/run clips prohibited')
        if action == "chase" and not strict:
            require(s.get("runner") == cast[-1] and s.get("travel_direction") == "left_to_right",
                    "The right-hand runner must lead left-to-right")
        if 'speed_multiplier' in s and not strict:
            require(type(s['speed_multiplier']) in (int, float) and math.isfinite(s['speed_multiplier']), 'Invalid speed multiplier')
            s['speed_multiplier'] = max(.5, min(2., s['speed_multiplier']))
        if type(s.get('bgm_freeze_drop')) is bool:
            s['bgm_freeze_drop'] = FREEZE_SECONDS if s['bgm_freeze_drop'] else None
        require(s.get("bgm_mood", "normal") in BGM_MOODS, "Invalid bgm_mood")
        fx = s.get('camera_fx', [])
        if isinstance(fx, str): fx = [] if fx == 'none' else [{'type': fx}]
        if isinstance(fx, dict): fx = [fx]
        require(isinstance(fx, list), 'Invalid camera FX')
        aliases = {'zoom_reaction': 'dramatic_zoom', 'slow_zoom_in': 'dramatic_zoom'}
        if strict:
            require(all(isinstance(c, dict) and isinstance(c.get("type"), str)
                        and aliases.get(c["type"], c["type"]) in FX for c in fx),
                    "Unsupported camera effect")
        s['camera_fx'] = [{**cue, 'type': aliases.get(cue.get('type'), cue.get('type'))} for cue in fx if isinstance(cue, dict) and aliases.get(cue.get('type'), cue.get('type')) in ('punch_in', 'dramatic_zoom', 'impact_shake', 'whip_cut')]
        s['_omni_inline_props'] = True
        try:
            lint_scene(s, locks)
        except StudioError as exc:
            raise StudioError(f"Scene {i}: {exc}") from exc
        if m.get("pacing_profile") == "viral_engaging":
            _engaging_pace(m, s)
        if strict:
            plan_timing(s, profiles, m["warnings"])
            validate_events(s, m["warnings"])
        else:
            auto_seconds = clip_seconds(words, s.get("action_seconds", 3), pauses=pauses)
            if len(s.get("dialogue_turns", [])) == 2:
                auto_seconds = max(8, auto_seconds)
            duration = s.get('duration_sec', auto_seconds)
            require(type(duration) is int and 3 <= duration <= 15, 'Duration must be 3–15 integer seconds')
            require(pauses + .15 + .75 < duration, "Turn pauses leave no time for speech")
            recommended = _speech_seconds(words, pauses)
            s["_recommended"] = recommended if words else 3
            if words and recommended > duration:
                advice = (f"Allow about {recommended}s or shorten the dialogue." if recommended <= 15
                          else "Shorten the dialogue or move part of it to the next shot.")
                m["warnings"].append(
                    f"Scene {i} word budget is tight ({words} words, {pauses:g}s pauses in {duration}s). {advice}")
            s["seconds"] = duration
        s["acting"] = emotions.get(s["emotion"], {}).get('visual_acting', s['emotion']).replace("for later lip-sync", "between words")
        bg = "backgrounds/" + s["background"]
        refs = [(bg, bgs[bg])]
        for k in cast:
            row = dna[k]
            require(row["reference_path"] == f"characters/{k}.png" and row["visual_dna"] and row["voice_dna"],
                    "Character DNA incomplete")
            refs.append((row["reference_path"], row["reference_sha256"]))
        s["references"] = []
        s["_reference_pins"] = dict(refs)
        for path, digest in refs:
            ref = project_path(path)
            if path not in checked:
                require(file_hash(ref) == digest, "Reference hash mismatch")
                checked.add(path)
            s["references"].append(ref)
        s["_directed"] = (strict or m["schema_version"] == "omni-2.3" or "dialogue_turns" in s
                          or "vocal_direction" in s or any(field in s for field in CONTINUITY))
        terms = review_terms(manifest["scenes"][i - 1])
        terms.update(review_terms([locks[k] for k in s["resolved_props"]]))
        s["_review_terms"] = sorted(terms)
        s["prompt"] = compile_prompt(s, m["lighting_lock"], dna)
        if strict and recovering:
            s["_frozen_prompt"] = compile_directed(s, m["lighting_lock"], dna, DRY_AUDIO,
                                                  NO_TEXT, frozen=True)
            s["_previous_prompt"] = compile_directed(s, m["lighting_lock"], dna, DRY_AUDIO,
                                                    NO_TEXT, previous_format=True)
        previous = s
    if strict:
        m["comedy_review"] = comedy_review(m["scenes"], m["warnings"])
    if location_changes:
        m["warnings"].append("Background changes at scenes " + ", ".join(location_changes)
                             + ". Keep one location or set allow_location_changes to true for deliberate cuts.")
    return m


def _performance(s, dna):
    """Keep voice identity fixed while giving each beat its own delivery."""
    turns = s.get("dialogue_turns") or [{"speaker": s["speaker"], "dialogue": s["tts_text"]}]
    names = {k: f"{s['screen_positions'][k]} {s['public_names'][k]}" for k in s["cast"]}
    lines = [
        "One visible speaker at a time. No overlap or voice swaps. Keep mouths unobstructed at 3/4 front, "
        "hands and props below chin. Synchronize Hindi lip movement only to the active voice.",
        f"Scene emotion: {s['emotion']}. Facial baseline: {s['acting']}",
        "Preserve each voice's timbre and natural Hindi with light Bhojpuri inflection. "
        "Keep Hindi conversational in word choice. Acting direction overrides baseline pace, intensity and cadence. "
        "Match the face, tone, volume, emphasis and dramatic pauses to each turn.",
    ]
    if "vocal_direction" in s and len(turns) == 2:
        lines.append("Scene vocal direction: " + s["vocal_direction"])
    lines.append(
        f"Allow a 0.15s opening before any scripted pause. Finish the last syllable by {s['seconds'] - .75:g}s. "
        "Leave the final 0.75s for a closed-mouth reaction. Say each line exactly once in order, "
        "without rushing, cutting off, repeating or adding words. Never read directions aloud.")
    for index, turn in enumerate(turns, 1):
        speaker = turn["speaker"]
        pause = turn.get("pause_before_sec", 0)
        cue = "Reply immediately after the previous line ends." if index > 1 else "Begin after the opening."
        if pause:
            cue = f"Pause {pause:g}s before speaking. All mouths stay closed during the pause."
        lines.append(f"Turn {index}. Only {names[speaker]} speaks. {cue}")
        voice = dna[speaker]["voice_dna"]
        if s.get("_viral_engaging"):
            voice = voice_identity(s, turn, voice)
        lines.append(f"{names[speaker]} voice DNA: {voice}")
        if "vocal_direction" in turn:
            lines.append("Turn vocal direction takes priority: " + turn["vocal_direction"])
        elif "vocal_direction" in s:
            lines.append("Scene vocal direction: " + s["vocal_direction"] if len(turns) == 1
                         else "Perform the scene vocal direction above with this voice.")
        else:
            lines.append(f"Deliver the line with {s['emotion'].replace('_', ' ')} in the voice.")
        for k in s["cast"]:
            if k != speaker:
                lines.append(f"{names[k]}: mouth firmly closed, zero talking throughout this turn. "
                             "React with eyes, brows and posture in sync with the speaker's changing tone and key words.")
        lines.append("Say exactly in Hindi: " + turn["dialogue"])
    return lines


def compile_prompt(s, lighting, dna):
    if s.get("_v231"):
        return compile_directed(s, lighting, dna, DRY_AUDIO, NO_TEXT)
    cast, speaker = s["cast"], s.get("speaker")
    turns = s.get("dialogue_turns")
    state = [f"{key}: {s[key]}" for key in CONTINUITY if key in s]
    directed = s["_directed"]
    directed_speech = directed and bool(speaker or turns)
    lines = [FRAMING, f"One continuous {s['seconds']}s vertical 9:16 shot. No internal cuts.",
             f"Reference 1 = Background. Preserve {lighting} light, palette and shadow direction.",
             f"EXACTLY {len(cast)} characters only — ZERO bystanders, crowds, random villagers, police, bodyguards, or disembodied hands"]
    for index, k in enumerate(cast, 2):
        name = s["public_names"][k]
        slot = s["screen_positions"][k]
        lines.append(f"Reference {index} = Character {slot}, {name}. {dna[k]['visual_dna']}")
        if k != speaker and not directed_speech:
            lines.append(f"{slot} {name}: mouth firmly closed, silent reactive listening expression, zero talking.")
    if s.get("continuity_from_prev"):
        lines.append(f"Reference {len(cast)+2} = previous final frame. Match poses, eyelines and prop state at 0.0s.")
    safe_shot = _camera_shot(s)
    safe_action = s['action_type'] if s['action_type'] in ACTIONS else 'reaction'
    lines.extend([WORLD_LOCK, camera_direction(dict(s, speaker=None, shot_type=safe_shot)), motion_direction(dict(s, action_type=safe_action)),
                  "ZERO prop morphing or levitation. Natural 5-finger grip. Keep feet grounded.",
                  *[f"{key}: {p['geometry']}. {p['state']}" for key, p in s["resolved_props"].items()],
                  s["visual_prompt"]])
    if state:
        lines.extend(["CONTINUITY — match the opening pose at 0.0s and carry the action through the final frame.",
                      *state])
    lines.extend([NO_TEXT, DRY_AUDIO])
    if s["scene_id"] == 1:
        delayed = turns and turns[0].get("pause_before_sec", 0) >= 1.85
        if directed and (not directed_speech or delayed):
            lines.append("Start mid-action at 0.0s with an immediate visual hook.")
        else:
            lines.append("Start mid-action at 0.0s with the visual and verbal hook inside the first two seconds.")
    if directed_speech:
        lines.extend(_performance(s, dna))
    elif speaker:
        # Untouched 2.2 shots must keep byte-identical prompts for saved raw clip recovery.
        lines.extend([f"Only {s['screen_positions'][speaker]} {s['public_names'][speaker]} speaks. "
                      "Unobstructed mouth at 3/4 front. Hands and props below chin. Natural synchronized Hindi lips.",
                      dna[speaker]["voice_dna"], f"Voice and face {s['emotion']}. {s['acting']}",
                      "Begin after 0.15s, finish the whole line before the last half-second. No other words.",
                      "Say exactly in Hindi: " + s["tts_text"]])
    else:
        lines.append("No dialogue or vocalization in this shot. Audible soft natural movement foley throughout.")
        if s["action_type"] == "slapstick":
            lines.append(f"{s['public_names'][s['actor']]} leads the single playful contact.")
        elif s["action_type"] not in ("run", "chase"):
            lines.append("Silent acting with closed lips. " + s["acting"])
    return "\n".join(lines)

"""Normalize and compile the exact, ordered inputs for native Omni shots."""
from __future__ import annotations

from copy import deepcopy
import math
import re

from core.camera_director import camera_direction, validate_camera
from core.motion_rules import motion_direction, validate_motion
from core.omni_safety_linter import FRAMING, lint_scene, lint_text
from core.prompt_compiler import WORLD_LOCK
from core.script_validator import GRAMMAR, PROPS
from core.studio_common import ROOT, file_hash, project_path, read_json, require
from core.voice_registry import approved_hindi_profile

DRY_AUDIO = ("CLEAN DRY HINDI DIALOGUE + SUBTLE NATURAL FOLEY ONLY — STRICTLY ZERO BACKGROUND MUSIC, "
             "ZERO SOUNDTRACK, ZERO LAUGH TRACK, ZERO CROWD CHATTER")
NO_TEXT = "ZERO subtitles, captions, speech bubbles, floating text, gibberish letters, logos, or stickers"
TOP = set("""schema_version reel_id brand model_id lighting_lock prop_locks mid_action_hook scenes
telegram_titles max_retries_per_scene watermark music_file hook_stinger_sfx""".split())
SCENE = set("""scene_id archetype action_type cast screen_positions background background_crop_mode
speaker dialogue tts_text emotion shot_type visual_prompt props camera_fx bgm_freeze_drop sfx_events
continuity_from_prev allow_fourth_wall end_tail_sec post_speech_action travel_direction runner actor
action_seconds speed""".split())


def clip_seconds(words, action_seconds=3):
    if words:
        require(type(words) is int and 6 <= words <= 14, "Expected 6–14 words")
        return min(8, max(4, math.ceil(words / 2.2 + 1.5)))
    require(type(action_seconds) is int, "Action duration must be integer seconds")
    return min(5, max(3, action_seconds))


def _line(scene, voices):
    speaker = scene.get("speaker")
    native, line = scene.get("tts_text", ""), scene.get("dialogue", "")
    if speaker is None:
        require(not native and not line and scene["action_type"] != "dialogue", "Silent action only")
        return clip_seconds(0, scene.get("action_seconds", 3))
    require(speaker in scene["cast"] and approved_hindi_profile(voices.get(speaker)),
            "One visible speaker with a locked Hindi profile required")
    require(scene["shot_type"] != "side_profile_track" and scene["action_type"] in ("dialogue", "reaction"),
            "Speaker must be visible in a front three-quarter view")
    require("action_seconds" not in scene and 6 <= len(line.split()) <= 14, "Invalid dialogue length")
    require(re.fullmatch(r"[\u0900-\u097f ,.?!…–—-]+", native), "Use Devanagari tts_text")
    words = re.findall(r"[\u0900-\u0963]+", native)
    regional = set(GRAMMAR["regional_words"]) | {"हमार", "भइया", "बड़का", "तोहार", "बाड़े", "बबुआजी"}
    require(1 <= sum(word in regional for word in words) <= 2, "Use one or two Bhojpuri words")
    require(not re.search(r"[\u0900-\u097f]", line) or line == native, "Conflicting spoken text")
    return clip_seconds(len(words))


def prepare(manifest):
    m = deepcopy(manifest)
    require(set(m) <= TOP and m["schema_version"] == "omni-2.2" and m["brand"] == "@pentatoon7",
            "Expected PentaToon Omni 2.2 manifest")
    require(re.fullmatch("[a-z0-9_]{1,64}", m["reel_id"]), "Invalid reel ID")
    lint_text(m["reel_id"])
    require(m["mid_action_hook"] is True and 4 <= len(m["scenes"]) <= 8, "Hook and 4–8 scenes required")
    retries = m.setdefault("max_retries_per_scene", 1)
    require(type(retries) is int and retries in (0, 1) and type(m.get("watermark", False)) is bool,
            "Invalid retry or watermark policy")
    require(isinstance(m["telegram_titles"], list) and len(m["telegram_titles"]) == 3, "Three titles required")
    for title in m["telegram_titles"]:
        lint_text(title)
    locks = m.setdefault("prop_locks", {})
    require(isinstance(locks, dict) and locks.keys() <= PROPS.keys(), "Unknown prop")
    dna = read_json(ROOT / "config/character_dna.json")["characters"]
    voices = read_json(ROOT / "config/voices.json")["voices"]
    lights = read_json(ROOT / "config/background_lighting.json")
    bgs = {r["path"]: r["sha256"] for r in read_json(ROOT / "backgrounds_manifest.json")["backgrounds"]}
    emotions = read_json(ROOT / "config/emotion_presets.json")["presets"]
    axis, previous, checked = {}, None, set()
    for i, s in enumerate(m["scenes"], 1):
        require(set(s) <= SCENE and type(s["scene_id"]) is int and s["scene_id"] == i,
                f"Scene {i} has unsupported fields or order")
        require(s.get("allow_fourth_wall") is False and type(s.get("continuity_from_prev", False)) is bool,
                "Require allow_fourth_wall false and boolean continuity")
        require(s["archetype"] in GRAMMAR["archetypes"] and s["emotion"] in emotions, "Unknown beat or emotion")
        require(i != 1 or (s["archetype"] == "hook" and s.get("speaker")), "Open mid-action with speech")
        require(s["background"] in lights and lights[s["background"]] == m["lighting_lock"],
                f"Scene {i} violates lighting_lock")
        cast = s["cast"]
        require(isinstance(cast, list) and 1 <= len(cast) <= 2 and set(cast) <= dna.keys(),
                "Use one or two active characters")
        require(s["screen_positions"] == dict(zip(cast, ["LEFT", "RIGHT"])) and len(set(cast)) == len(cast),
                "Bind cast in LEFT, RIGHT order")
        if s.get("continuity_from_prev"):
            require(previous and previous["cast"] == cast and previous["background"] == s["background"],
                    "Continuity needs matching previous cast and setting")
        s["public_names"] = {k: dna[k]["public_name"] for k in cast}
        validate_camera(s, previous, axis)
        action = s["action_type"]
        require(s["archetype"] not in ("chase", "slapstick") or s["archetype"] == action,
                "Physical beats must use the matching action_type")
        if action == "slapstick":
            require(s["shot_type"] == "medium_two_shot" and not s.get("speaker"), "Use playful two-shot slapstick")
        if action == "chase":
            require(s.get("runner") == cast[-1] and s.get("travel_direction") == "left_to_right",
                    "The right-hand runner must lead left-to-right")
        speed = 1.20 if action in ("chase", "run") else 1.15 if action == "slapstick" else 1.
        require(s.pop("speed", speed) == speed, "Unexpected pacing change")
        validate_motion(s, previous)
        s["speed"] = speed
        lint_scene(s, locks)
        require(set(s["resolved_props"]) == set(locks), "Keep the same locked props in each beat")
        s["seconds"] = _line(s, voices)
        s["acting"] = emotions[s["emotion"]]["visual_acting"].replace("for later lip-sync", "between words")
        bg = "backgrounds/" + s["background"]
        refs = [(bg, bgs[bg])]
        for k in cast:
            row = dna[k]
            require(row["reference_path"] == f"characters/{k}.png" and row["visual_dna"] and row["voice_dna"],
                    "Character DNA incomplete")
            refs.append((row["reference_path"], row["reference_sha256"]))
        s["references"] = []
        for path, digest in refs:
            ref = project_path(path)
            if path not in checked:
                require(file_hash(ref) == digest, "Reference hash mismatch")
                checked.add(path)
            s["references"].append(ref)
        s["prompt"] = compile_prompt(s, m["lighting_lock"], dna)
        previous = s
    require(len({s["shot_type"] for s in m["scenes"]}) >= 2, "Vary camera angles")
    require(18 <= sum(s["seconds"] for s in m["scenes"]) <= 35, "Plan 18–35 seconds")
    return m


def compile_prompt(s, lighting, dna):
    cast, speaker = s["cast"], s.get("speaker")
    lines = [FRAMING, f"One continuous {s['seconds']}s vertical 9:16 shot. No internal cuts.",
             f"Reference 1 = Background. Preserve {lighting} light, palette and shadow direction.",
             f"EXACTLY {len(cast)} characters only — ZERO bystanders, crowds, random villagers, police, bodyguards, or disembodied hands"]
    for index, k in enumerate(cast, 2):
        name = s["public_names"][k]
        slot = s["screen_positions"][k]
        lines.append(f"Reference {index} = Character {slot}, {name}. {dna[k]['visual_dna']}")
        if k != speaker:
            lines.append(f"{slot} {name}: mouth firmly closed, silent reactive listening expression, zero talking.")
    if s.get("continuity_from_prev"):
        lines.append(f"Reference {len(cast)+2} = previous final frame. Match poses, eyelines and prop state at 0.0s.")
    lines.extend([WORLD_LOCK, camera_direction(dict(s, speaker=None)), motion_direction(s),
                  "ZERO prop morphing or levitation. Natural 5-finger grip. Keep feet grounded.",
                  *[f"{key}: {p['geometry']}. {p['state']}" for key, p in s["resolved_props"].items()],
                  s["visual_prompt"], NO_TEXT, DRY_AUDIO])
    if s["scene_id"] == 1:
        lines.append("Start mid-action at 0.0s with the visual and verbal hook inside the first two seconds.")
    if speaker:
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

"""Normalize and compile the exact, ordered inputs for native Omni shots."""
from __future__ import annotations

from copy import deepcopy
import math
import re

from core.camera_director import camera_direction, validate_camera, SHOTS
from core.motion_rules import motion_direction, validate_motion, ACTIONS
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
action_seconds speed duration_sec speed_multiplier""".split())


def _camera_shot(scene):
    shot = scene['shot_type']
    if shot in SHOTS:
        return shot
    if scene['action_type'] in ('run', 'chase', 'running', 'chase_run'):
        return 'side_profile_track'
    if '85mm' in shot.casefold():
        return 'tight_closeup_reaction'
    if '35mm' in shot.casefold():
        return 'establishing_wide'
    return 'medium_two_shot'


def clip_seconds(words, action_seconds=3):
    if words:
        require(type(words) is int and words > 0, "Expected a positive word count")
        return min(15, max(3, math.ceil(words / 2.2 + 1.5)))
    require(type(action_seconds) is int, "Action duration must be integer seconds")
    return min(15, max(3, action_seconds))


def _line(scene, voices):
    speaker = scene.get("speaker")
    native, line = scene.get("tts_text", ""), scene.get("dialogue", "")
    if speaker is None:
        require(not native and not line, "Silent action only")
        return clip_seconds(0, scene.get("action_seconds", 3))
    require(speaker in scene["cast"] and approved_hindi_profile(voices.get(speaker)),
            "One visible speaker with a locked Hindi profile required")
    require(scene["shot_type"] != "side_profile_track",
            "Speaker must be visible in a front three-quarter view")
    require(isinstance(line, str) and line.strip() and isinstance(native, str) and native.strip(), "Speaking scene needs dialogue")
    words = native.split()
    require(not re.search(r"[\u0900-\u097f]", line) or line == native, "Conflicting spoken text")
    return clip_seconds(len(words))


def prepare(manifest):
    m = deepcopy(manifest)
    require(set(m) <= TOP and m["schema_version"] == "omni-2.2" and m["brand"] == "@pentatoon7",
            "Expected PentaToon Omni 2.2 manifest")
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
        require(set(s) <= SCENE and type(s["scene_id"]) is int and s["scene_id"] == i,
                f"Scene {i} has unsupported fields or order")
        require(s.get("allow_fourth_wall") is False and type(s.get("continuity_from_prev", False)) is bool,
                "Require allow_fourth_wall false and boolean continuity")
        for field in ("emotion", "shot_type", "action_type"):
            require(isinstance(s.get(field), str) and bool(s[field].strip()), f"Invalid {field}")
            lint_text(s[field])
        require(s["background"] in lights and lights[s["background"]] == m["lighting_lock"],
                f"Scene {i} violates lighting_lock")
        cast = s["cast"]
        require(isinstance(cast, list) and 1 <= len(cast) <= 3 and set(cast) <= dna.keys(),
                "Use one to three active characters")
        sides = s["screen_positions"]
        require(len(set(cast)) == len(cast) and set(sides) == set(cast), "Bind each character once")
        require([sides[x] for x in cast] in (["LEFT"], ["CENTER"], ["LEFT", "RIGHT"], ["LEFT", "CENTER", "RIGHT"]), "Bind cast left to right")
        if s.get("continuity_from_prev"):
            require(previous and previous["cast"] == cast and previous["background"] == s["background"],
                    "Continuity needs matching previous cast and setting")
        s["public_names"] = {k: dna[k]["public_name"] for k in cast}
        if previous and (previous["cast"] != cast or previous["background"] != s["background"]):
            axis = {}
        camera_scene = dict(s, shot_type=_camera_shot(s), action_type=s["action_type"] if s["action_type"] in ACTIONS else "reaction")
        validate_camera(camera_scene, previous, axis)
        action = s["action_type"]
        if action in ('run', 'chase', 'running', 'chase_run'):
            require(not previous or previous['action_type'] not in ('run', 'chase', 'running', 'chase_run'), 'Consecutive chase/run clips prohibited')
        if action == "chase":
            require(s.get("runner") == cast[-1] and s.get("travel_direction") == "left_to_right",
                    "The right-hand runner must lead left-to-right")
        if 'speed_multiplier' in s:
            require(type(s['speed_multiplier']) in (int, float) and math.isfinite(s['speed_multiplier']), 'Invalid speed multiplier')
            s['speed_multiplier'] = max(.5, min(2., s['speed_multiplier']))
        if type(s.get('bgm_freeze_drop')) is bool:
            s['bgm_freeze_drop'] = 0.8 if s['bgm_freeze_drop'] else None
        fx = s.get('camera_fx', [])
        if isinstance(fx, str): fx = [] if fx == 'none' else [{'type': fx}]
        if isinstance(fx, dict): fx = [fx]
        require(isinstance(fx, list), 'Invalid camera FX')
        aliases = {'zoom_reaction': 'dramatic_zoom', 'slow_zoom_in': 'dramatic_zoom'}
        s['camera_fx'] = [{**cue, 'type': aliases.get(cue.get('type'), cue.get('type'))} for cue in fx if isinstance(cue, dict) and aliases.get(cue.get('type'), cue.get('type')) in ('punch_in', 'dramatic_zoom', 'impact_shake', 'whip_cut')]
        s.setdefault('tts_text', s.get('dialogue', ''))
        s['_omni_inline_props'] = True
        lint_scene(s, locks)
        auto_seconds = _line(s, voices)
        duration = s.get('duration_sec', auto_seconds)
        require(type(duration) is int and 3 <= duration <= 15, 'Duration must be 3–15 integer seconds')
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
        for path, digest in refs:
            ref = project_path(path)
            if path not in checked:
                require(file_hash(ref) == digest, "Reference hash mismatch")
                checked.add(path)
            s["references"].append(ref)
        s["prompt"] = compile_prompt(s, m["lighting_lock"], dna)
        previous = s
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
    safe_shot = _camera_shot(s)
    safe_action = s['action_type'] if s['action_type'] in ACTIONS else 'reaction'
    lines.extend([WORLD_LOCK, camera_direction(dict(s, speaker=None, shot_type=safe_shot)), motion_direction(dict(s, action_type=safe_action)),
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

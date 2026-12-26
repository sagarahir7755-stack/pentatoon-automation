"""Author cue validation and a single source-time clock for acting and editing."""
from __future__ import annotations

import unicodedata

from core.omni_safety_linter import _lint_direction, lint_text
from core.studio_common import number, require

TRIGGERS = {"dialogue_word", "dialogue_phrase", "turn_start", "turn_end", "speech_end",
            "post_speech", "reaction_start", "prop_contact", "action_peak", "realization",
            "punchline", "explicit_timestamp"}
CLOCK = {"trigger", "at_sec", "delay_sec", "phrase", "turn", "occurrence", "speaker"}
FX = {"punch_in", "dramatic_zoom", "impact_shake", "whip_cut"}
REACTION = {"character", "speaker", "trigger_phrase", "reaction", "delay_sec", "intensity",
            "occurrence", "turn"}


def tokens(text):
    """Preserve vowel signs and combining marks, including decomposed Hindi letters."""
    words, current = [], []
    for ch in unicodedata.normalize("NFC", text).casefold():
        if ch.isalnum() or (current and unicodedata.category(ch).startswith("M")):
            current.append(ch)
        elif current:
            words.append("".join(current))
            current = []
    if current:
        words.append("".join(current))
    return words


def lines(scene):
    return scene.get("dialogue_turns") or (
        [{"speaker": scene["speaker"], "dialogue": scene.get("tts_text", scene.get("dialogue"))}]
        if scene.get("speaker") else [])


def word_span(scene, cue):
    """Return zero-based turn and half-open token range, rejecting ambiguous triggers."""
    speech = lines(scene)
    phrase = cue.get("trigger_phrase", cue.get("phrase"))
    lint_text(phrase)
    needle = tokens(phrase)
    require(needle and (cue.get("trigger") != "dialogue_word" or len(needle) == 1),
            "Expected a spoken word or phrase")
    matches = []
    for index, turn in enumerate(speech):
        if ("turn" in cue and cue["turn"] != index + 1 or
                "speaker" in cue and turn["speaker"] != cue["speaker"]):
            continue
        words = tokens(turn["dialogue"])
        for start in range(len(words) - len(needle) + 1):
            end = start + len(needle)
            if words[start:end] == needle:
                matches.append((index, start, end))
    require(matches, "Trigger phrase missing from assigned spoken turn")
    n = cue.get("occurrence", 1)
    require(type(n) is int and 1 <= n <= len(matches), "Invalid phrase occurrence")
    require(len(matches) == 1 or "occurrence" in cue, "Repeated phrase needs occurrence")
    return matches[n - 1]


def _turn(scene, cue):
    speech = lines(scene)
    if "turn" in cue:
        i = cue["turn"]
        require(type(i) is int and 1 <= i <= len(speech), "Invalid speaker turn")
        require("speaker" not in cue or speech[i-1]["speaker"] == cue["speaker"],
                "Speaker and turn disagree")
        return i - 1
    if "speaker" in cue:
        positions = [i for i, t in enumerate(speech) if t["speaker"] == cue["speaker"]]
        require(len(positions) == 1, "Unknown speaker for cue")
        return positions[0]
    return 0


def resolve_event(scene, cue, *, speech_end=None):
    """Return source seconds and provenance. Callers compensate for cuts and speed exactly once."""
    turns = scene["_timing"]["turns"]
    n = scene["seconds"]
    i = _turn(scene, cue)
    delay = cue.get("delay_sec", 0)
    require(number(delay, 0, 15), "Invalid cue delay")
    at = cue.get("at_sec")
    event = cue.get("trigger", "dialogue_phrase" if "trigger_phrase" in cue else
                    "post_speech" if at == "post_speech" else "explicit_timestamp")
    require(isinstance(event, str) and event in TRIGGERS, "Unknown cue trigger")
    aligned = scene.get("_alignment", {}).get("words", [])
    if len(aligned) != sum(t["words"] for t in turns):
        aligned = []
    if event in ("dialogue_word", "dialogue_phrase"):
        i, start, end = word_span(scene, cue)
        before = sum(t["words"] for t in turns[:i])
        if aligned:
            return aligned[before + end - 1]["end"] + delay, "measured_word_end"
        t = turns[i]
        return (t["start_sec"] + (t["end_sec"] - t["start_sec"]) * end / t["words"]
                + delay, "estimated_word_end")
    require(not {"phrase", "trigger_phrase", "occurrence"}.intersection(cue), "Unexpected phrase fields")
    if event == "explicit_timestamp":
        require(number(at, 0, n) and at < n, "Timestamp outside scene")
        return at + delay, "explicit"
    if event in ("turn_start", "turn_end"):
        require(turns and (len(turns) == 1 or "turn" in cue or "speaker" in cue), "Specify a turn")
        first = sum(t["words"] for t in turns[:i])
        if aligned:
            t = (aligned[first]["start"] if event == "turn_start" else
                 aligned[first + turns[i]["words"] - 1]["end"])
            return t + delay, "measured_" + event
        return turns[i]["start_sec" if event == "turn_start" else "end_sec"] + delay, "estimated_" + event
    if event in scene.get("event_times", {}):
        return scene["event_times"][event] + delay, "authored_" + event
    if event in ("speech_end", "post_speech", "reaction_start", "punchline", "realization") and turns:
        if aligned:
            return aligned[-1]["end"] + delay, "measured_speech_end"
        if speech_end is not None:
            return speech_end + delay, "detected_audio_boundary"
        return scene["_timing"]["speech_end_sec"] + delay, "estimated_speech_end"
    require(event not in ("speech_end", "post_speech"), "Speech trigger in silent scene")
    return n * .5 + delay, "estimated_" + event


def validate_events(scene, warnings):
    n = scene["seconds"]
    sid = scene["scene_id"]
    times = scene.get("event_times", {})
    require(isinstance(times, dict) and set(times) <=
            {"prop_contact", "action_peak", "realization", "punchline", "reaction_start"}
            and all(number(t, 0, n) and t < n for t in times.values()), "Invalid event_times")
    reactions = scene.get("reaction_cues", [])
    require(isinstance(reactions, list) and len(reactions) <= 8, "Invalid reaction cues")
    events = []
    for cue in reactions:
        require(isinstance(cue, dict) and set(cue) <= REACTION and "trigger_phrase" in cue
                and cue.get("character") in scene["cast"] and cue.get("speaker") in scene["cast"]
                and cue["character"] != cue["speaker"] and number(cue.get("intensity", .5), 0, 1),
                "Reaction requires a visible silent listener and a different visible speaker")
        _lint_direction(cue.get("reaction"), "reaction")
        events.append(("reaction", cue))

    fx = scene["camera_fx"]
    require(len(fx) <= 4 and not (fx and scene.get("stable_camera")), "Conflicting camera directions")
    for cue in fx:
        require(cue.keys() <= CLOCK | {"type", "target_character", "intensity"}
                and cue["type"] in FX and ("target_character" not in cue or
                cue["target_character"] in scene["cast"]) and number(cue.get("intensity", .12), .001, .2),
                "Invalid camera cue, target or intensity")
        if "trigger" in cue or "at_sec" in cue:
            events.append(("camera", cue))
        else:
            require(not CLOCK.intersection(cue), "Incomplete camera trigger")
    drop = scene.get("bgm_freeze_drop")
    if isinstance(drop, dict):
        require(set(drop) <= CLOCK | {"duration_sec"}, "Invalid music freeze cue")
        if set(drop) & CLOCK:
            events.append(("music", drop))
    sounds = scene.get("sfx_events", [])
    require(isinstance(sounds, list), "Invalid sound cues")
    for cue in sounds:
        require(isinstance(cue, dict) and cue.keys() <= CLOCK | {"file", "duration_sec"}, "Invalid SFX cue")
        if cue.keys() & CLOCK:
            events.append(("sound", cue))
    scene["_events"] = []
    for category, cue in events:
        require("at_sec" not in cue or cue.get("trigger", "explicit_timestamp") == "explicit_timestamp",
                "Specify a timestamp or a trigger")
        if ("speaker" in cue or "turn" in cue) and category != "reaction":
            require(cue.get("trigger") in {"dialogue_phrase", "dialogue_word", "turn_start", "turn_end"},
                    "Speaker/turn only applies to a spoken turn")
        at, source = resolve_event(scene, cue)
        require(0 <= at < n, f"Scene {sid} {category} cue outside shot")
        if category == "reaction":
            index, *_ = word_span(scene, cue)
            turns = scene["_timing"]["turns"]
            require(index + 1 >= len(turns) or at <= turns[index + 1]["start_sec"],
                    "Listener reaction arrives after own reply starts. Add a pause.")
        if category == "sound" and at + cue.get("duration_sec", .5) * scene["_timing"]["speed"] > n:
            warnings.append(f"Scene {sid} sound may extend past the final cut")
        scene["_events"].append(dict(kind=category, at_sec=round(at, 4), source=source))
    starts = sorted(e["at_sec"] for e in scene["_events"] if e["kind"] == "camera")
    require(all(b - a >= .15 for a, b in zip(starts, starts[1:])), "Separate overlapping camera cues")

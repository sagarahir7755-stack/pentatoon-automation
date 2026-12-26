"""Strict v2.3.1 speech and performance planning. All estimates use the native shot clock."""
from __future__ import annotations

import math
import re

from core.omni_events import lines, tokens
from core.omni_safety_linter import _lint_direction, lint_text
from core.studio_common import StudioError, number, require

PROFILES = {"natural": 2.2, "serious": 2., "emotional": 1.8, "argument": 2.5,
            "breathless": 2.2, "reveal": 1.9}
HOLDS = {"roast": .6, "insult": .6, "shock": .75, "reveal": .8, "reversal": .8,
         "twist": 1., "punchline": 1., "ending_cameo": .9}
BEATS = {"hook", "setup", "response", "escalation", "misunderstanding", "chase", "reaction",
         "loop_exit", "dialogue", "slapstick"} | HOLDS.keys()


class TimingError(StudioError):
    def __init__(self, message, timing):
        super().__init__(message)
        self.timing = timing


def validate_profiles(profiles):
    require(isinstance(profiles, dict) and profiles.keys() <= PROFILES.keys() and
            all(number(x, 1.5, 2.6) for x in profiles.values()), "Invalid delivery rates")
    return {**PROFILES, **profiles}


def _style(turn, scene, spoken, profiles):
    default = "breathless" if scene["action_type"] == "running_dialogue" else "natural"
    style = turn.get("delivery_style", scene.get("delivery_style", default))
    require(isinstance(style, str) and style in profiles, "Unknown delivery_style")
    intensity = turn.get("emotion_intensity")
    if "emotion_intensity" in turn:
        require(number(intensity, 0, 1), "Turn emotion_intensity must be 0–1")
    for key in ("breathing_style", "emotion_from", "emotion_to"):
        if key in turn:
            _lint_direction(turn[key], key)
    emphasis = turn.get("emphasis_words", scene.get("emphasis_words", []))
    require(isinstance(emphasis, list) and len(emphasis) <= 6, "Invalid emphasis_words")
    indexes = []
    for word in emphasis:
        lint_text(word)
        normalized = tokens(word)
        require(len(normalized) == 1, "Select one word for emphasis")
        if normalized[0] in spoken:
            indexes.append(spoken.index(normalized[0]) + 1)
        else:
            require("emphasis_words" not in turn, "Emphasis must match the spoken turn")
    return style, indexes


def _hold(scene, speed, role):
    ordinary = .35 if scene.get("_viral_engaging") and lines(scene) else .4
    default = HOLDS.get(role, .7 if scene["emotion"] in ("shocked", "shock") else ordinary)
    require(not ("end_tail_sec" in scene and "reaction_hold_sec" in scene),
            "Use either reaction_hold_sec or end_tail_sec")
    hold = scene.get("reaction_hold_sec", scene.get("end_tail_sec", default))
    require(number(hold, .3, 5), "Invalid reaction hold")
    post = scene.get("post_speech_action", False)
    require(type(post) is bool, "Expected boolean post_speech_action")
    if post:
        duration = scene.get("action_seconds", 1.)
        require(number(duration, .1, 15), "Invalid post-dialogue action duration")
        hold = max(hold, duration / speed)
    sounds = scene.get("sfx_events", [])
    require(isinstance(sounds, list), "Invalid SFX list")
    for e in sounds:
        require(isinstance(e, dict) and number(e.get("duration_sec", .5), .03, 5)
                and number(e.get("delay_sec", 0), 0, 15), "Invalid SFX timing")
        if e.get("at_sec") == "post_speech" or e.get("trigger") in ("speech_end", "post_speech"):
            hold = max(hold, e.get("delay_sec", 0) / speed + e.get("duration_sec", .5))
    return hold


def plan_timing(scene, profiles, warnings):
    speech = lines(scene)
    sid, action = scene["scene_id"], scene["action_type"]
    role = scene.get("beat", scene.get("archetype", "dialogue"))
    lint_text(role)
    require("beat" not in scene or role in BEATS, "Unknown comedy beat")
    silent_run = action in ("run", "chase", "running", "chase_run")
    running = action == "running_dialogue"
    speed = scene.get("speed_multiplier", scene.get("speed", 1.15 if silent_run or action == "slapstick"
                                                    else 1. if speech else 1.05))
    require(number(speed, .5, 2), "Invalid playback speed")
    if "speed" in scene:
        require(action == "slapstick" and number(scene["speed"], 1.15, 1.20),
                "Use speed_multiplier for general playback")
    if speech:
        require(speed <= 1.2, "Do not accelerate speech above 1.20x")
        require(not silent_run, "Use running_dialogue for speaking runners")
    else:
        require(not running and not any(k in scene for k in ("delivery_style", "emphasis_words"))
                and not scene.get("post_speech_action"), "Speaking instructions require audible dialogue")
    scene["speed_multiplier"] = speed
    if "delivery_style" in scene:
        require(isinstance(scene["delivery_style"], str) and scene["delivery_style"] in profiles,
                "Invalid scene delivery_style")
    emphasis = scene.get("emphasis_words", [])
    require(isinstance(emphasis, list) and len(emphasis) <= 6, "Invalid scene emphasis")
    for word in emphasis:
        lint_text(word)
        require(len(tokens(word)) == 1 and any(tokens(word)[0] in tokens(x["dialogue"]) for x in speech),
                "Emphasis word missing from spoken dialogue")
    hold = _hold(scene, speed, role)
    turns, count, pauses = [], 0, 0.
    clock = .15 if speech else 0.
    for i, t in enumerate(speech, 1):
        lint_text(t["dialogue"])
        words = tokens(t["dialogue"])
        require(words, "Spoken turn needs actual words")
        style, emphasis_positions = _style(t, scene, words, profiles)
        pause = t.get("pause_before_sec", 0.)
        clock += pause
        pauses += pause
        start = clock
        # Long cries and rapid sprints need air. Never subtract time for faster post-production.
        breath = (.25 if running or style == "breathless" else 0.)
        sustained = .2 * sum(bool(re.search(r"(.)\1{2,}", w)) for w in words)
        clock += len(words) / profiles[style] + breath + sustained
        if running and len(words) > 10:
            warnings.append(f"Scene {sid} turn {i}: split long running dialogue into short breaths")
        count += len(words)
        turns.append(dict(speaker=t["speaker"], words=len(words), start_sec=round(start, 6),
                          end_sec=round(clock, 6), pause_sec=pause, profile=style, wps=profiles[style],
                          emphasis_positions=emphasis_positions, breath_sec=breath,
                          sustained_sec=round(sustained, 3)))
    if speech:
        # The baseline 1.5s margin already includes opening and normal reaction.
        minimum = max(3, math.ceil(clock + max(1.35, hold * speed) - 1e-9))
    else:
        action_sec = scene.get("action_seconds", 3)
        require(number(action_sec, .1, 15), "Invalid silent action duration")
        minimum = max(3, math.ceil(action_sec), math.ceil(hold * speed))
    duration = scene.get("duration_sec", max(minimum, 8 if len(turns) == 2 else 3))
    require(type(duration) is int, "Duration must be an integer")
    baseline = (max(8 if len(turns) == 2 else 3, math.ceil(count / 2.2 + 1.5 + pauses))
                if speech and "duration_sec" not in scene else duration)
    result = dict(scene_id=sid, words=count, turns=turns, speaker_count=len(turns),
                  baseline_sec=baseline, duration_source="explicit" if "duration_sec" in scene else "automatic",
                  pauses_sec=round(pauses, 4), opening_sec=.15 if turns else 0.,
                  speech_end_sec=round(clock, 6), speed=speed, hold_sec=hold,
                  minimum_sec=minimum, assigned_sec=duration, max_sec=15,
                  estimated_edited_sec=round(duration / speed, 3), beat=role, status="PASS")
    if minimum > 15 or not minimum <= duration <= 15:
        result["status"] = "BLOCKED"
        fix = ("shorten or split at a natural pause" if minimum > 15
               else f"choose {minimum}–15s or shorten the action/dialogue")
        raise TimingError(f"Scene {sid}: {count} spoken words, assigned {duration}s, "
                          f"minimum {minimum}s, maximum 15s. Please {fix}.", result)
    if role in ("punchline", "twist", "ending_cameo") and count > 16:
        warnings.append(f"Scene {sid}: review the long payoff. Keep the key phrase clear.")
    if sid == 1 and speech and turns[0]["start_sec"] >= 2:
        warnings.append("Scene 1: use an immediate visual hook before delayed speech")
    scene["_timing"] = result
    scene["seconds"] = duration


def comedy_review(scenes, warnings):
    reviews = []
    for i, s in enumerate(scenes):
        role = s["_timing"]["beat"]
        issues = []
        directions = s["visual_prompt"].lower()
        if len(re.findall(r"\b(?:then|afterwards|next|finally|jumps?|spins?|lands?|catches?|hands over)\b",
                          directions)) >= 4 and s["seconds"] <= 6:
            issues.append("Several actions in a short beat. Consider a separate reaction.")
        if i >= 2 and all((x["shot_type"], x["cast"], x["action_type"]) ==
                          (s["shot_type"], s["cast"], "dialogue") for x in scenes[i-2:i+1]):
            issues.append("Three similar speaking shots. Review framing and escalation.")
        if i and role == "dialogue" and scenes[i-1]["_timing"]["beat"] == "punchline":
            issues.append("Check whether speech after the payoff explains the joke.")
        if role in HOLDS and s["_timing"]["hold_sec"] < HOLDS[role] - .2:
            issues.append("Short reaction override. Check the ending.")
        warnings.extend(f"Scene {i+1}: {x}" for x in issues)
        reviews.append({"scene": i+1, "beat": role, "notes": issues})
    return reviews

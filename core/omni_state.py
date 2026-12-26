"""Per-reel, authored continuity for Omni 2.3.1. No renderer state is assumed."""
from __future__ import annotations

import re
from copy import deepcopy

from core.omni_safety_linter import _lint_direction
from core.studio_common import ROOT, number, read_json, require

_AFFECT = {"emotion_from", "emotion_to", "emotion_intensity", "confidence", "breathing_style"}
_POSE = {"screen_position", "body_orientation", "gaze_target", "posture", "left_hand",
         "right_hand", "movement", "held_props", "emotion"} | _AFFECT
_PROP = {"owner", "attachment", "position", "orientation", "condition", "visible",
         "geometry", "color", "size", "details"}
_RUNNING = {"chase", "run", "running", "chase_run", "running_dialogue"}


_ROSTER = {
    name.casefold(): slug
    for slug, row in read_json(ROOT / "config/character_dna.json")["characters"].items()
    for name in (slug, row["public_name"])
}
_KNOWN_NAME = re.compile(r"\b(?:" + "|".join(map(re.escape, _ROSTER)) + r")\b")


def _check_cast(cast, descriptions):
    # Check staging only. A spoken line is allowed to mention someone offscreen.
    for text in descriptions:
        require(isinstance(text, str), "Invalid staging text")
        require(all(_ROSTER[m.group()] in cast for m in _KNOWN_NAME.finditer(text.casefold())),
                "Staging names an actor outside the visible cast")


def _direction(value):
    require(isinstance(value, str) and 0 < len(value) <= 180, "Invalid continuity description")
    _lint_direction(value, "state")
    return value


def _records(data, identities, fields, label):
    require(isinstance(data, dict) and data.keys() <= identities,
            f"{label} requires visible cast or selected prop IDs")
    for record in data.values():
        require(isinstance(record, dict) and record.keys() <= fields, f"Unknown {label} field")
        for field, value in record.items():
            if field in ("confidence", "emotion_intensity"):
                require(number(value, 0, 1), f"{field} must be between 0 and 1")
            elif field == "visible":
                require(type(value) is bool, "visible must be boolean")
            elif field not in ("held_props", "owner", "gaze_target"):
                _direction(value)
    return data


def _describe(data, names):
    def label(value):
        if isinstance(value, list):
            return ", ".join(value) or "none"
        if value is None:
            return "none"
        return names.get(value, str(value)) if isinstance(value, str) else str(value)
    return ", ".join(f"{key.replace('_', ' ')} {label(data[key])}" for key in sorted(data))


def _conflicts(scene, running):
    """Check explicit contradictions, without trying to interpret arbitrary prose."""
    visual = scene.get("visual_prompt")
    require(isinstance(visual, str), "Missing visual prompt")
    visual = re.sub(r"\b(?:no|never|zero|without) (?:smil\w+|grin\w+|standing still|stationary)\b",
                    "", visual.casefold())
    if running:
        actors = "|".join(re.escape(name.casefold()) for name in scene["public_names"].values())
        require(not re.search(rf"\b(?:both|everyone|runner|pursuer|{actors}) (?:is |are |remain\w* )?"
                              r"(?:stationary|standing still|motionless|smil\w+|grin\w+)\b", visual),
                "Running cast cannot stand still or smile")
    if scene.get("speaker") or scene.get("dialogue_turns"):
        speakers = [scene.get("speaker")]
        if isinstance(scene.get("dialogue_turns"), list):
            speakers += [t.get("speaker") for t in scene["dialogue_turns"] if isinstance(t, dict)]
        active = ["both", "all", "everyone", "speaker"]
        active.extend(re.escape(name.casefold()) for key, name in scene["public_names"].items()
                      if key in speakers)
        require(not re.search(rf"\b(?:{'|'.join(active)})\b[^.,]{{0,40}}?"
                              r"(?:mouths? (?:firmly )?(?:shut|closed|hidden|covered)|silent) "
                              r"(?:throughout(?=\s*(?:$|[.,]|(?:the )?(?:whole |entire )?(?:shot|clip|scene)))"
                              r"|for the (?:whole|entire) (?:shot|clip|scene))", visual),
                "A speaker cannot be silent or hidden throughout the clip")
    else:
        require(not re.search(r"\b(?:talks aloud|calls out|utters|speaking aloud)\b", visual),
                "A silent shot cannot contain speech")
    if "closeup" in re.sub(r"[ _-]", "", scene["shot_type"].lower()):
        require(not re.search(r"\b(?:full[- ]body|head[- ]to[- ]toe) (?:view|framing|shot)\b", visual),
                "Close-up conflicts with full-body framing")


def _performance(scene, key, state, supplied, old, focal, warn):
    # Only the end state persists. A previous "from" instruction must never replay.
    start = state.pop("emotion_from", old.get("emotion"))
    end = state.pop("emotion_to", supplied.get("emotion"))
    running = scene["action_type"] in _RUNNING
    if end is None and running and scene.get("runner"):
        end = "panicked" if key == scene["runner"] else "determined"
    if end is None:
        scene_cue = key in focal or not old or (not focal and scene["emotion"] != "normal")
        end = scene["emotion"] if scene_cue else old["emotion"]
    name = scene["public_names"][key]
    if start and old and start != old["emotion"] and key not in scene.get("state_transitions", {}):
        warn(f"Review {name} emotional jump")
    state["emotion"] = end
    if running:
        require(not re.search(r"(?i)\b(?:smil\w+|grin\w+|happy)\b", end.replace("_", " ")),
                "No smiling during a chase")
    arc = f"{start} to {end}" if start and start != end else end
    detail = _describe({k: state[k] for k in _AFFECT & state.keys()}, scene["public_names"])
    return f"{name} {arc}" + (f", {detail}" if detail else "")


def _check_position(scene, key, position):
    """Catch direct contradictions on named objects. Unstructured prose still needs review."""
    position = position.casefold().replace("_", " ")
    labels = {"chest", "lower back", "front waist", "left hand", "right hand"}
    if position not in labels:
        return
    visual = scene["visual_prompt"].casefold().replace("_", " ")
    label = re.escape(key.replace("_", " "))
    match = re.search(rf"\b{label} (?:is |stays |remains )?(?:tied |strapped |held |resting )?"
                      r"(?:on|at|in|across|to) (?:his |her |the |\w+'s )?"
                      r"(chest|lower back|front waist|left hand|right hand)\b", visual)
    if match:
        require(position == match[1], "Visual and structured prop positions disagree")


def _items(scene, props, history, objects, holders, warn):
    cast = scene["cast"]
    transitions = scene.get("state_transitions", {})
    items = {}
    for key in sorted(props):
        old = history.get(key, {})
        update = objects.get(key, {})
        item = {**old, **update}
        if key in holders:
            require(update.get("owner", holders[key]) == holders[key], "Conflicting held prop owner")
            item["owner"] = holders[key]
        owner = item.get("owner")
        require(owner is None or (isinstance(owner, str) and owner in cast),
                "Selected prop owner must be visible or null")
        if "owner" in old and old["owner"] != owner:
            require(key in transitions and (old["owner"] is None or old["owner"] in cast),
                    "Ownership change needs visible handoff and prop transition")
        if any(k in old and old[k] != item[k] for k in ("geometry", "color", "size")):
            require(key in transitions, "Changing prop appearance needs a transition")
        if key not in transitions and any(k in old and old[k] != item[k] for k in update):
            warn(f"Explain the changed placement or condition of {key} in state_transitions")
        if item:
            if key not in transitions:
                _check_position(scene, key, item.get("position", ""))
            items[key] = item

    return items


class StateTracker:
    """Merge structured updates into last-known snapshots. Only on-screen IDs enter prompts."""

    def __init__(self):
        self.characters = {}
        self.props = {}

    def apply(self, scene, previous, warnings):
        sid = scene["scene_id"]
        names = scene["public_names"]
        cast = set(scene["cast"])
        selected = scene.get("props", [])
        require(isinstance(selected, list) and all(isinstance(k, str) for k in selected)
                and len(set(selected)) == len(selected), "Expected distinct prop IDs")
        props = set(selected)
        require(not props & cast, "A prop ID cannot also name a visible character")
        for key in props:
            _direction(key)
        reset = scene.get("reset_state", False)
        require(type(reset) is bool, "reset_state must be boolean")
        if scene.get("continuity_from_prev"):
            require(not reset and previous and previous["background"] == scene["background"]
                    and previous["screen_positions"] == scene["screen_positions"],
                    "Frame continuity requires unchanged staging and no reset")
        if reset:
            self.characters.clear()
            self.props.clear()
        transitions = scene.get("state_transitions", {})
        require(isinstance(transitions, dict) and transitions.keys() <= cast | props,
                "A state transition needs a visible actor or selected prop")
        lines = [f"Show {names.get(k, k)} changing on screen: {_direction(v)}"
                 for k, v in sorted(transitions.items())]
        issues = []

        def warn(message):
            issues.append(message)
            warnings.append(f"Scene {sid}: {message}")

        running = scene["action_type"] in _RUNNING
        _conflicts(scene, running)
        poses = _records(scene.get("character_state", {}), cast, _POSE, "character_state")
        moods, objects = {}, {}
        for field, keys, schema, target in (("prop_state", props, _PROP, objects),
                                             ("emotional_state", cast, _AFFECT | {"emotion"}, moods)):
            if field in scene and not isinstance(scene[field], str):
                target.update(_records(scene.pop(field), keys, schema, field))
        general = {key: scene[key] for key in _AFFECT - {"confidence"} if key in scene}
        _records({"scene": general}, {"scene"}, _AFFECT, "emotion")
        turns = scene.get("dialogue_turns", [])
        require(isinstance(turns, list) and all(isinstance(t, dict) for t in turns), "Invalid turns")
        focal = [t.get("speaker") for t in turns]
        if scene.get("speaker") or scene.get("actor"):
            focal.append(scene.get("speaker") or scene.get("actor"))
        turn_overrides = {}
        for turn in turns:
            require(isinstance(turn.get("speaker"), str) and turn["speaker"] in cast, "Invalid turn speaker")
            turn_overrides[turn["speaker"]] = {k: turn[k] for k in _AFFECT if k in turn}
        _records(turn_overrides, cast, _AFFECT, "turn performance")
        inherited, changed, reentries = {}, {}, []
        actors, holders, feelings = {}, {}, []
        for key in scene["cast"]:
            old = self.characters.get(key, {})
            same = old.get("location") == scene["background"]
            if old and previous and key not in previous["cast"]:
                reentries.append(key)
            side = scene["screen_positions"][key]
            if same and {old["screen_position"], side} == {"LEFT", "RIGHT"}:
                if previous and key in previous["cast"]:
                    require(key in transitions, f"Explain {names[key]} changing sides")
                elif key not in transitions:
                    warn(f"Review {names[key]} returning on the opposite side")
            pose, affect = poses.get(key, {}), moods.get(key, {})
            require(pose.get("screen_position", side) == side, "Conflicting screen position")
            require(all(pose[k] == affect[k] for k in pose.keys() & affect.keys()),
                    "Conflicting character and emotional state")
            supplied = {**(general if not focal or key in focal else {}), **pose, **affect,
                        **turn_overrides.get(key, {})}
            state = {**old, **supplied, "screen_position": side, "location": scene["background"]}
            if not same:
                for field in ("posture", "body_orientation", "gaze_target", "movement"):
                    if field not in supplied:
                        state.pop(field, None)
            if running:
                require(supplied.get("movement", "").casefold() not in {"standing", "stationary", "still"},
                        "Running character cannot be stationary")
                state["movement"] = supplied.get("movement", "running")
                if "posture" not in supplied:
                    state.pop("posture", None)
            elif old.get("movement") == "running" and "movement" not in supplied:
                state.pop("movement", None)
            target = supplied.get("gaze_target")
            if "gaze_target" in supplied:
                require(isinstance(target, str) and target in (cast - {key}) | props | {"away", "ground", "ahead"},
                        "Gaze must target a partner, prop, ground, ahead or away")
            elif state.get("gaze_target") not in cast | props | {"away", "ground", "ahead"}:
                state.pop("gaze_target", None)
            if "held_props" in pose:
                held = pose["held_props"]
                require(isinstance(held, list) and all(isinstance(p, str) and p in props for p in held)
                        and len(held) == len(set(held)), "held_props must name distinct selected props")
                for prop in held:
                    require(prop not in holders, "A prop cannot be held by two owners")
                    holders[prop] = key
            feelings.append(_performance(scene, key, state, supplied, old, focal, warn))
            actors[key] = state

        items = _items(scene, props, self.props, objects, holders, warn)
        for key, actor in actors.items():
            if "held_props" not in poses.get(key, {}) and set(actor.get("held_props", [])) - props:
                warn(f"Check omitted held prop for {names[key]}")
            held = [p for p in actor.get("held_props", []) if p in props and items.get(p, {}).get("owner") == key]
            if held or "held_props" in poses.get(key, {}):
                actor["held_props"] = held
            else:
                actor.pop("held_props", None)
            physical = {k: actor[k] for k in actor.keys() & (_POSE - _AFFECT - {"emotion", "screen_position"})}
            if physical:
                lines.append(f"{names[key]}: {_describe(physical, names)}.")
        for snapshots, history in ((actors, self.characters), (items, self.props)):
            for key, now in snapshots.items():
                old = history.get(key, {})
                inherited[key] = sorted(k for k in now if old.get(k) == now[k] and k in old)
                changed[key] = sorted(k for k in old.keys() | now.keys() if old.get(k) != now.get(k))
                history[key] = deepcopy(now)
        if scene.get("emotional_state") and not (poses or general or any(turn_overrides.values())):
            # Let a legacy free-text performance direction stand on its own.
            feelings = []
        item_text = [f"{k}: {_describe(v, names)}" for k, v in items.items()]
        for field, parts in (("prop_state", item_text), ("emotional_state", feelings)):
            if parts:
                scene[field] = ". ".join(([scene[field]] if field in scene else []) + parts)
        staging = [scene.get(k, "") for k in ("visual_prompt", "entry_continuity", "exit_state",
                                              "prop_state", "emotional_state", "reaction_action")]
        cues = scene.get("reaction_cues", [])
        if isinstance(cues, list):
            staging.extend(cue.get("reaction") for cue in cues if isinstance(cue, dict))
        _check_cast(cast, staging + lines)
        scene["_state_lines"] = lines
        scene["_state"] = {"characters": actors, "props": items, "reentries": reentries,
                           "inherited": inherited, "changed": changed, "transitions": transitions,
                           "reset": reset, "warnings": issues, "status": "WARNING" if issues else "PASS"}

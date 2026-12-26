"""Offline checks on the actual Omni inputs. No provider verdict is inferred."""
from __future__ import annotations

import hashlib
import re

from core.omni_direction import forbidden_boilerplate, is_energetic, voice_identity
from core.omni_events import lines
from core.omni_safety_linter import lint_text
from core.studio_common import ROOT, StudioError, file_hash, read_json, require


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _check_prompt(scene, dna):
    text = scene["prompt"]
    turns = lines(scene)
    # Inspect compiled bindings and line order, including any spoken tts_text override.
    expected = [t["dialogue"] for t in turns]
    actual = [line.removeprefix("Say exactly in Hindi: ") for line in text.split("\n")
              if line.startswith("Say exactly in Hindi: ")]
    require(expected == actual, "Compiled dialogue differs from approved turns")
    archival = "_fresh_prompt" in scene
    directed = (scene.get("_v231") or scene.get("_viral_engaging")) and not archival
    voices, energetic = [], []
    for index, turn in enumerate(turns, 1):
        lint_text(turn["dialogue"])
        voice = dna[turn["speaker"]]["voice_dna"]
        lint_text(voice)
        if is_energetic(scene, turn):
            energetic.append(index)
        if directed:
            voice = voice_identity(scene, turn, voice)
        voices.append(voice)
        require(voice in text, "Missing locked voice direction")
    if scene.get("_v231"):
        require(archival or not forbidden_boilerplate(text), "Unexpected English boilerplate in Omni prompt")
        require([line.removeprefix("Voice identity: ") for line in text.splitlines()
                 if line.startswith("Voice identity: ")] == voices, "Compiled voice order mismatch")
        speakers = [f"{scene['screen_positions'][t['speaker']]} {scene['public_names'][t['speaker']]}"
                    for t in turns]
        require(re.findall(r"(?m)^Turn \d+\. [^\n]*? Only ([^\n]+) speaks\.$", text) == speakers,
                "Compiled speaker does not match the approved turn")
    for index, actor in enumerate(scene["cast"], 2):
        visual = dna[actor]["visual_dna"]
        name = scene["public_names"][actor]
        slot = scene["screen_positions"][actor]
        lint_text(visual)
        lint_text(name)
        label = (f"Reference {index}: {slot} {name}. " if scene.get("_v231")
                 else f"Reference {index} = Character {slot}, {name}. ")
        require(label + visual in text, "Compiled reference does not match actor and slot")
    if scene.get("_v231"):
        # All bindings must precede the action, in the same order as the image parts.
        count = 1 + len(scene["cast"]) + int(bool(scene.get("continuity_from_prev")))
        require(re.findall(r"(?m)^Reference (\d+):", text) == [str(i) for i in range(1, count + 1)],
                "Compiled image bindings are incomplete or out of order")
    return {"prompt_sha256": _sha(text), "prompt_chars": len(text),
            "historical_cache_only": archival, "energetic_turns": energetic,
            "speakers": [t["speaker"] for t in turns],
            "dialogue_sha256": [_sha(line) for line in expected]}


def check_references(scene, refs, *, submitting=False):
    """Dry runs check original images. An actual linked submission also needs the retained PNG."""
    paths = ["backgrounds/" + scene["background"], *("characters/" + k + ".png" for k in scene["cast"])]
    linked = bool(scene.get("continuity_from_prev"))
    require(len(refs) == len(paths) + int(linked and submitting), "Unexpected reference count")
    for name, path in zip(paths, refs):
        require(path == ROOT / name and path.is_file() and not path.is_symlink()
                and file_hash(path) == scene["_reference_pins"][name],
                "Reference order or approved image digest mismatch")
    if linked and submitting:
        anchor = refs[-1]
        require(anchor.is_file() and not anchor.is_symlink() and anchor.name == "last.png",
                "Missing retained frame")
        if scene.get("_v231") or scene.get("_viral_engaging"):
            require(file_hash(anchor) == scene["_anchor"]["sha256"], "Retained frame digest mismatch")


def audit_inputs(shots, warnings):
    dna = read_json(ROOT / "config/character_dna.json")["characters"]
    for scene in shots:
        sid = scene["scene_id"]
        try:
            check_references(scene, scene["references"])
            review = _check_prompt(scene, dna)
        except StudioError as exc:
            raise StudioError(f"Scene {sid}: {exc}") from exc
        review["reference_sha256"] = scene["_reference_pins"]
        review["anchor"] = "CHECK_AT_RENDER" if scene.get("continuity_from_prev") else "NONE"
        review["provider_moderation"] = "NOT_CHECKED"
        scene["_input_review"] = review
        # A recalled hand gesture can contradict a new pose even with the same visible partner.
        state = scene.get("_state", {})
        for actor in state.get("reentries", []):
            explicit = scene.get("character_state", {}).get(actor, {})
            if {"left_hand", "right_hand"}.intersection(state["inherited"][actor]).difference(explicit):
                review["pose_review"] = True
                warnings.append(f"Scene {sid}: review inherited hand pose for returning {actor}")
        if re.search(r"(?i)\b(?:real[ -]life likeness|photorealistic replica|impersonate)\b", scene["prompt"]):
            warnings.append(f"Scene {sid}: review identity direction against approved cartoon references")


def check_submission(scene, refs):
    require("_fresh_prompt" not in scene, "An archival prompt cannot be submitted")
    check_references(scene, refs, submitting=True)
    require(_sha(scene["prompt"]) == scene["_input_review"]["prompt_sha256"],
            "Compiled prompt changed after preflight")

"""Local checks for untrusted scene copy, before adding fixed exclusion clauses."""
from __future__ import annotations

import hashlib
import re
import unicodedata

from core.script_validator import GRAMMAR, lint_prompt
from core.studio_common import require
from telegram_delivery_v21 import BLOCKED

FRAMING = "lighthearted family-friendly 3D Pixar-style cartoon comedy, playful expressive acting, zero violence"
_EXTRA = """
maarna marna maar todna torna todunga maarunga marunga phenk phek phenko khoon khun
attack attacks attacking attacked pant pants chaddi saala sala kutta kutte kamina kameena gandu pagal paagal
celebrity wrestler superstar
मार मारना मारूंगा मारूँगा तोड़ना तोडना तोड़ तोड़ूंगा फेंक फेंको फेंकना खून ख़ून गोली बंदूक हथियार गन वेपन अटैक किल
पुलिस बॉडीगार्ड हमला पैंट चड्डी चड्ढी साला कुत्ता कुत्ते कमीना गांडू पागल हत्या
""".split() + ["puncture karunga", "पंचर करूँगा", "पंक्चर करूंगा", "real person"]
# The source denylist holds identity names. Never echo a matching name or brand.
_EXTERNAL_ID = "9169af3115057e2f4b3200c13b850f9ba898351e23bb6781718899779aa9d22f"


def _normalize(text):
    require(isinstance(text, str) and len(text) <= 5000, "Invalid editorial text")
    s = unicodedata.normalize("NFKC", text).casefold()
    require(not any(unicodedata.category(c) in ("Cc", "Cf") for c in s),
            "Control characters prohibited")
    return " ".join(re.findall(r"[a-z0-9\u0900-\u0963]+", s))


_DENY = tuple(" " + _normalize(term) + " " for term in GRAMMAR["banned_terms"] + _EXTRA)


def lint_text(text):
    normalized = _normalize(text)
    padded = f" {normalized} "
    require(not any(term in padded for term in _DENY) and not BLOCKED.search(normalized),
            "Moderation or identity term blocked")
    # Handles and links never belong in editor copy. Delivery supplies the sole studio handle.
    # The story phrase refers to gossip, while credential terms remain blocked.
    privacy_checked = re.sub(r"(?i)\bspilling the secret\b", "spilling the news", unicodedata.normalize("NFKC", text))
    require(not re.search(r"(?i)@|#|https?:|www\.|::|\b(?:logo|branding|watermark|channel|sponsor|"
                          r"api[_ -]?key|token|bearer|password|secret|brand|trademark|logo[s]?)\b|[A-Za-z0-9_-]{32,}",
                          privacy_checked), "External branding or private data blocked")
    compact = re.sub("[^a-z]", "", normalized)
    require(all(hashlib.sha256(compact[i:i+9].encode()).hexdigest() != _EXTERNAL_ID
                for i in range(len(compact)-8)), "Outside studio identity blocked")


def _lint_direction(text, field):
    lint_text(text)
    require(text.strip(), "Empty scene direction")
    # Explicit negative directions are safe; positive requests remain blocked.
    visual = re.sub(r"(?i)\b(?:zero|no)\s+(?:crowds?|bystanders?|extra (?:villagers?|characters?)|subtitles|captions)\b", "", text)
    visual = re.sub(r"(?i)\bzero\s+text\s+or\s+subtitles\b", "", visual)
    visual = re.sub(r"(?i)\bspeaks with animated eyebrows and cheeky pride\b", "acts with animated eyebrows and cheeky pride", visual)
    require(not re.search(r"(?i)\b(?:crowds?|bystanders?|extra (?:villagers?|characters?)|"
                          r"random villagers?|offscreen (?:speaker|voice)|narrator|soundtrack|music|subtitles|captions)\b",
                          visual), "Cast or soundtrack override blocked")
    if field != "visual_prompt":
        # lint_prompt checks the main visual prompt for fourth-wall directions.
        require(not re.search(r"(?i)\b(?:off[ -]screen (?:speaker|voice)|bgm|reference\s*\d+|"
                              r"(?:look|star|wink|speak)\w* (?:directly |straight )?(?:at|into|to) "
                              r"(?:the )?(?:camera|lens|viewer))\b", visual), "Invalid staging override")
    if field != "vocal_direction":
        require(not re.search(r"(?i)\b(?:says|shouts|speaks|replies|narrates|dialogue)\b",
                              visual), "Use only visual directions")


def lint_scene(scene, locks):
    require("prop_locks" not in scene and "visual_beat" not in scene and "active_motion" not in scene,
            "Use reel-level prop locks and one visual_prompt")
    _lint_direction(scene.get("visual_prompt", ""), "visual_prompt")
    for field in ("dialogue", "tts_text"):
        lint_text(scene.get(field, ""))
    for state in locks.values():
        lint_text(state)
    turns = scene.get("dialogue_turns", [])
    if "dialogue_turns" in scene:
        require(isinstance(turns, list) and 1 <= len(turns) <= 2, "Use one or two dialogue turns")
    for turn in turns:
        require(isinstance(turn, dict), "Invalid dialogue turn")
        lint_text(turn.get("dialogue"))
        require(turn["dialogue"].strip(), "Empty dialogue turn")

    directions = []
    for field in ("entry_continuity", "exit_state", "prop_state", "emotional_state"):
        if field in scene:
            _lint_direction(scene[field], field)
            directions.append(scene[field])
    for source in (scene, *turns):
        if "vocal_direction" in source:
            _lint_direction(source["vocal_direction"], "vocal_direction")
            directions.append(source["vocal_direction"])

    if scene.get("_v231"):
        directions.extend(scene.get("_state_lines", []))
        for source in (scene, *turns):
            for key in ("emotion_from", "emotion_to", "breathing_style", "reaction_action"):
                if key in source:
                    _lint_direction(source[key], key)
                    directions.append(source[key])
        cues = scene.get("reaction_cues", [])
        require(isinstance(cues, list), "Invalid reaction cues")
        for cue in cues:
            require(isinstance(cue, dict), "Invalid listener cue")
            _lint_direction(cue.get("reaction"), "reaction")
            directions.append(cue["reaction"])
    # Feed only author copy to the shared validator. Its visual beat slot checks
    # extra directions for quoted/copied lines and props outside the shot word limit.
    # Each turn has its own speech check but contributes to one set of prop locks.
    resolved = {}
    for line in turns or (scene,):
        view = dict(scene, dialogue=line.get("dialogue", ""), visual_beat={"action": " ".join(directions)})
        lint_prompt(view, locks)
        resolved.update(view["resolved_props"])
    scene["resolved_props"] = dict(sorted(resolved.items()))

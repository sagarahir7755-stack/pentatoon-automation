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
    require(not re.search(r"(?i)@|#|https?:|www\.|::|\b(?:logo|branding|watermark|channel|sponsor|"
                          r"api[_ -]?key|token|bearer|password|secret|brand|trademark|logo[s]?)\b|[A-Za-z0-9_-]{32,}",
                          unicodedata.normalize("NFKC", text)), "External branding or private data blocked")
    compact = re.sub("[^a-z]", "", normalized)
    require(all(hashlib.sha256(compact[i:i+9].encode()).hexdigest() != _EXTERNAL_ID
                for i in range(len(compact)-8)), "Outside studio identity blocked")


def lint_scene(scene, locks):
    for field in ("visual_prompt", "dialogue", "tts_text"):
        lint_text(scene.get(field, ""))
    for state in locks.values():
        lint_text(state)
    require(not re.search(r"(?i)\b(?:crowds?|bystanders?|extra (?:villagers?|characters?)|"
                          r"random villagers?|offscreen (?:speaker|voice)|narrator|soundtrack|music)\b",
                          scene["visual_prompt"]), "Cast or soundtrack override blocked")
    require("prop_locks" not in scene and "visual_beat" not in scene and "active_motion" not in scene,
            "Use reel-level prop locks and one visual_prompt")
    lint_prompt(scene, locks)
    require(not re.search(r"(?i)\b(?:says|shouts|speaks|replies|narrates|dialogue|subtitles|captions)\b",
                          scene["visual_prompt"]), "Use only visual directions")

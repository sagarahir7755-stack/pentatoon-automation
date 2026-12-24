"""Manual PentaToon Seedance production. Dry runs never import a provider client.

--dry-run                       full checkout, decode + offline assembly
--dry-run --git-pins-only       sparse audit of Git objects + audio fixture only
--approve-paid                  fresh manual run after the full offline gate
--deliver-artifact              same job, isolated Telegram credentials
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import unicodedata
from dataclasses import dataclass
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import asset_catalog as catalog
import asset_integrity as integrity
from core.voice_registry import approved_hindi_profile, shared_voice_allowed

BUILD = ROOT / "build" / "seedance"
PREVIEW = BUILD / "audio-preview.mp3"
LEGACY = ROOT / "characters_legacy_manifest.json"
EXTRAS = {"lipsync_mode", "visual_beat", "chain_from_prev_last_frame", "camera_fx", "video_tier", "offscreen_only",
          "sfx_events", "bgm_freeze_drop", "voice_override", "offscreen_voice",
          "j_cut_sec", "l_cut_sec", "actor", "runner", "singing", "speed", "tts_text", "props"}
FINAL = BUILD / "final.mp4"
REGISTRY = ROOT / "config/voices.json"
TEMPLATE = "reels/template_seedance_reel.json"
RULES_BLOB = "e10bab3ac537b4aee2b5617847a523512a7869ed"
MODELS = ("bytedance/seedance-2.0/reference-to-video",
          "bytedance/seedance-2.0/fast/reference-to-video")
SYNCS = ("fal-ai/sync-lipsync/v3", "fal-ai/sync-lipsync/v2/pro")
MODEL = os.getenv("FAL_MODEL_ENDPOINT") or MODELS[0]
SYNC = os.getenv("FAL_LIPSYNC_ENDPOINT") or SYNCS[0]
PROVIDER_KEYS = ("FAL_KEY", "ELEVENLABS_API_KEY")
DELIVERY_KEYS = ("TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID")
FPS, HZ, SPF = 24, 48000, 2000
RATES = {"normal": 1.0, "chase": 1.20}
OPENING_LEAD = .15
STYLE_LOCK = (
    "One consistent semi-stylized Pixar-inspired cinematic 3D treatment across the entire reel. "
    "Normal adult head-to-body ratio, balanced adult torso and limb proportions, consistent skin "
    "texture and soft material shading for every character. No stretched heads, spindly legs, "
    "or mixing exaggerated goofy anatomy with photorealistic rendering. Preserve distinct faces, "
    "tattoos, costumes and natural relative heights within this unified style."
)
BAD_SLUG = "gandurollins"
SPECIAL = {"fonchheena", "sandyviper"}
RETIRED = {"bearhabu", "bombista", "edva", "roktaklu", "ortanwa", "sinabhai"}
# The exact reference remains authoritative, including patterns and coverage.
CHARACTER_CONTRAST_LOCKS = {
    "pentabro": "full black/white/red patterned torso-covering singlet/bodysuit",
    **{k: p["visual_profile"] for k, p in integrity.read_json("character_profiles.json")[
        "characters"].items() if p.get("visual_profile")},
}
CLEAN = re.compile(r"(?i)youtube|instagram|facebook|https?://|www\.|#|\b(?:title|description|seo|pinned comment)\s*:")
REQUIRED = set("scene_id kind characters background background_crop_mode speed_mode speaker "
               "dialogue fallback_duration visual_prompt sfx_prompt sfx_timing allow_fourth_wall".split())


class Invalid(Exception):
    """Only non-sensitive validation messages or sanitized fal details are printable."""


class Rejected(Invalid):
    """Definitive refusal. No automatic resubmission."""


def require(condition, reason):
    if not condition:
        raise Invalid(reason)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fingerprint(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":")).encode()).hexdigest()


def read(path):
    def unique(pairs):
        require(len(dict(pairs)) == len(pairs), "Duplicate JSON key")
        return dict(pairs)
    require(path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(ROOT),
            "Required project file missing or unsafe")
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def save(path, obj):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def event(stage, **fields):
    # Never persist request bodies, headers, external URLs or exceptions.
    with (BUILD / "ledger.jsonl").open("a", encoding="utf-8") as journal:
        journal.write(json.dumps(dict(stage=stage, **fields)) + "\n")
    print(stage, flush=True)


def command(*args, timeout=180):
    # FFmpeg/ffprobe/git have no use for application credentials.
    proc = subprocess.run(list(map(str, args)), capture_output=True, timeout=timeout,
                          cwd=ROOT, env={k: os.environ[k] for k in ("PATH", "LANG", "HOME")
                                         if k in os.environ})
    require(proc.returncode == 0, f"{args[0]} failed (exit {proc.returncode})")
    return proc


def ff(*args, report=False):
    return command("ffmpeg", "-nostdin", "-y", "-xerror", "-hide_banner", "-nostats",
                   "-loglevel", "info" if report else "error", "-filter_complex_threads", 2,
                   *args)


def probe(path):
    return json.loads(command("ffprobe", "-v", "error", "-show_streams", "-show_format",
                              "-of", "json", path, timeout=30).stdout)


def seconds(path):
    info = probe(path)
    require(any(st["codec_type"] == "audio" for st in info["streams"]), "Audio missing")
    length = float(info["format"]["duration"])
    require(math.isfinite(length) and length > 0, "Invalid audio duration")
    ff("-i", path, "-map", "0:a:0", "-f", "null", "-")
    return length


def public(value, limit=1000):
    require(isinstance(value, str) and value.strip() == value and 0 < len(value) <= limit
            and len(value.splitlines()) == 1 and not any(ord(c) < 32 for c in value),
            "Expected clean, non-empty single-line text")
    normalized = unicodedata.normalize("NFKC", value).casefold()
    compact = re.sub(r"[^a-z0-9]", "", normalized)
    require(not any(s in compact for s in RETIRED | {BAD_SLUG, "gandu"})
            and not re.search(r"(?i)\brollins\b", normalized)
            and not re.search(r"(?i)https?://|@(?:image|audio|video)\d|www\.", normalized),
            "Restricted name, external link or reference override")
    return value


def clean_title(text):
    public(text, 100)
    require(not CLEAN.search(text) and len(text.encode("utf-16-le")) <= 200,
            "Expected short, unlabelled Telegram title")
    return text


def legacy_rows():
    manifest = read(LEGACY)
    rows = manifest["characters"]
    require(manifest["schema_version"] == 1 and len(rows) == manifest["character_count"] == 27,
            "Unexpected legacy roster")
    return {row["slug"]: row for row in rows}


def character_path(key):
    if key in catalog.CHARACTERS:
        return catalog.character_path(key)
    return ROOT / legacy_rows()[key]["path"]


def slug(value):
    require(isinstance(value, str), "Unknown character")
    key = value.removesuffix(".png")
    require(key in catalog.CHARACTERS or key in legacy_rows(), "Unknown character")
    return key


def inventory(pins_only):
    roster = read(ROOT / "characters_manifest.json")["characters"]
    profiles = read(ROOT / "character_profiles.json")["characters"]
    bgs = read(ROOT / "backgrounds_manifest.json")["backgrounds"]
    tracks = read(ROOT / "bgm_manifest.json")["tracks"]
    require(len(roster) == len(profiles) == catalog.EXPECTED_CHARACTER_COUNT == 33
            and set(profiles) == set(catalog.CHARACTERS)
            and not RETIRED.intersection(profiles)
            and all(not p.get("retired") and p.get("status") != "retired"
                    for p in profiles.values()), "Invalid or retired roster")
    for row in roster:
        require(row["path"] == f"characters/{row['name']}.png" and
                all(profiles[row["name"]][k] == v for k, v in row.items() if k != "name"),
                "Profile and canonical inventory disagree")
    entries = {row["path"]: row for row in roster + bgs + tracks}
    require(len(entries) == 43 and len(bgs) == 7 and len(tracks) == 3,
            "Asset inventory size mismatch")
    legacy = legacy_rows()
    require(len(legacy) == 27 and not legacy.keys() & profiles.keys(), "Legacy slug collision")
    hashes = {r["sha256"] for r in roster}
    for k, row in legacy.items():
        require(re.fullmatch(r"[a-z][a-z0-9_]*", k) and row["path"] == f"characters_legacy/{k}.png"
                and re.fullmatch("[0-9a-f]{40}", row["source_commit"]) and row["sha256"] not in hashes,
                "Unsafe or duplicate legacy reference")
        hashes.add(row["sha256"])
        entries[row["path"]] = row
    for row in entries.values():
        require(re.fullmatch("[0-9a-f]{64}", row["sha256"]) and row["size_bytes"] > 0
                and re.fullmatch("[0-9a-f]{40}", row["git_blob"]), "Invalid asset pin")
        if row["path"].endswith(".png"):
            require(row["size_bytes"] <= 30_000_000, "Image exceeds Seedance input limit")
    if pins_only:
        # Explicitly limited to a sparse, read-restricted audit. Cannot arm production.
        lines = command("git", "ls-tree", "-r", "HEAD", "--", "characters", "characters_legacy", "backgrounds",
                        "bgm", "assets/logo.png").stdout.decode().splitlines()
        actual = {}
        for line in lines:
            meta, name = line.split("\t", 1)
            if name.endswith("/.gitkeep"):
                continue
            require(meta.startswith("100644 blob "), "Unexpected asset entry")
            actual[name] = meta.split()[-1]
        expected = {name: row["git_blob"] for name, row in entries.items()}
        expected["assets/logo.png"] = "4437211c459dadf8997d754d8f80e34cef343218"
        require(actual == expected, "HEAD does not match the pinned media")
        print("71 Git media pins match. Sparse audit only, no binary decode or paid gate.")
    else:
        integrity.check()  # includes catalog, SHA-256, blob, PNG CRC/IEND and full decode
        directory = ROOT / "characters_legacy"
        require(not directory.is_symlink() and {p.name for p in directory.iterdir()} ==
                {k + ".png" for k in legacy}, "Unexpected legacy directory contents")
        for row in legacy.values():
            path = integrity.verify_pin(row)
            data = path.read_bytes()
            require(integrity.png_end(data, row["slug"]) == len(data), "Legacy PNG trailing data")
            integrity.decode(path, True)
    return entries


def valid_voice_id(value):
    return (isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9]{20}", value)
            and not value.upper().startswith(("REPLACE", "PLACEHOLDER", "MISSING")))


# Match account labels and provider descriptions without relying on list order.
VOICE_HINTS = {
    "deep": "baritone commanding deep resonant dominant low authority firm",
    "boss": "commanding powerful firm decisive confident strong",
    "heavy": "deep low strong gravelly bass resonant",
    "bass": "bass baritone deep low resonant booming",
    "loud": "loud energetic emphatic powerful fierce excited",
    "sly": "sarcastic husky trickster mischievous witty sly",
    "fast": "brisk fast quick lively expressive",
    "comic": "comic comedy playful exaggerated fun cheerful animated quirky",
    "hero": "confident charismatic energetic warm friendly bright clear",
    "energetic": "energetic upbeat excited enthusiastic lively",
    "fierce": "strong bold mature intense commanding confident fierce",
    "dry": "dry flat deadpan calm measured serious",
    "skeptic": "dry sarcastic skeptic skeptical measured",
    "theatrical": "expressive dramatic actor storytelling theatrical",
    "wise": "warm mature old sage measured",
    "nervous": "nervous anxious fast breathy",
    "gruff": "gruff rough raspy gravelly",
    "gravelly": "gravelly rough husky raspy",
}


def account_gender(v):
    labels = v.get("labels") or {}
    return str(labels.get("gender") or v.get("gender") or "").lower()


def rank_voice(v, archetype):
    labels = v.get("labels") or {}
    words = " ".join(str(x) for x in [v.get("name"), v.get("description"), *labels.values()])
    terms = set(re.findall("[a-z]+", words.casefold()))
    traits = set(archetype.split("_")) - {"female", "male"}
    hints = {word for trait in traits for word in VOICE_HINTS.get(trait, trait).split()}
    hindi = any(lang.get("language") == "hi" for lang in v.get("verified_languages") or [])
    score = 3 * len(traits & terms) + len(hints & terms) + 2 * int(hindi or "hindi" in terms)
    return (-score, v["voice_id"])


def resolve_speakers(m, registry, live, state):
    table = registry["voices"]
    speaking = {}
    for scene in m["scenes"]:
        k = scene["speaker"] or scene.get("offscreen_voice", {}).get("speaker")
        if k:
            speaking.setdefault(k, []).append(f"scene_{scene['scene_id']:03d}/speech.mp3")
    available = {v["voice_id"]: v for v in live if valid_voice_id(v.get("voice_id"))
                 and not v.get("is_legacy") and ((v.get("fine_tuning") or {}).get("state") or {}).get(
                     registry["model_id"]) != "failed"}
    prior = state.get("assignments", {})
    chosen, used = {}, {}

    def reserve(k, vid, name, reason):
        row = table[k]
        peers = used.get(vid, [])
        require(valid_voice_id(vid) and (not peers or
                reason == "manual" and shared_voice_allowed(registry, [*peers, k], vid)),
                f"Invalid or duplicate assignment for {row['public_name']}")
        used.setdefault(vid, []).append(k)
        # Only bounded plain names and public voice IDs enter logs and artifacts.
        name = re.sub(r"[^\w .,'()–-]", " ", str(name or "")).strip()[:80] or "Account voice"
        chosen[k] = dict(character=row["public_name"], voice_name=name, voice_id=vid,
                         voice_lock=row["voice_lock"], configured_id=row["voice_id"], reason=reason)

    for k in sorted(speaking):
        row = table[k]
        if row["voice_lock"] == "manual":
            vid = row["voice_id"]
            require(vid in available, f"Manual voice missing on account for {row['public_name']} ({vid})")
            reserve(k, vid, available[vid].get("name") or row["voice_name"], "manual")

    # Never charge for a replacement of a previously completed speech stem.
    for k, paths in speaking.items():
        if k in chosen or k not in prior:
            continue
        saved = prior[k]
        vid = saved["voice_id"]
        count = sum(state["files"].get(p, {}).get("status") == "done" for p in paths)
        if count:
            require(count == len(paths) or vid in available,
                    f"Restored voice unavailable for new lines by {table[k]['public_name']}")
            reserve(k, vid, saved["voice_name"], "restored")
    for k in sorted(speaking):
        if k in chosen:
            continue
        row = table[k]
        vid = row["voice_id"]
        if vid in available and vid not in used:
            reserve(k, vid, available[vid].get("name") or row["voice_name"], "configured")

    # Prioritize the best personality match across all remaining speaker/voice pairs.
    pending = speaking.keys() - chosen.keys()
    while pending:
        pairs = [(rank_voice(v, table[k]["archetype"]), k, vid)
                 for k in pending for vid, v in available.items()
                 if vid not in used and account_gender(v) == table[k]["gender"]]
        require(pairs, "No distinct live voice of the requested gender for " +
                ", ".join(table[k]["public_name"] for k in sorted(pending)))
        _, k, vid = min(pairs)
        reserve(k, vid, available[vid].get("name"), "auto_remap")
        pending.remove(k)
    return chosen


def voice_guard(m, registry, progress):
    # Only invoked once in the approved provider step. No automatic voice adds or retries.
    require(progress.data["binding"]["mode"] in ("audio_preview", "full_paid"),
            "Voice lookup requires an approved production mode")
    try:
        result = request("GET", "https://api.elevenlabs.io/v1/voices",
                         headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"]})
    except Exception:
        raise Invalid("ElevenLabs voice lookup failed. Check voices_read permission before spending.") from None
    require(isinstance(result, dict) and isinstance(result.get("voices"), list),
            "Invalid ElevenLabs voice catalog")
    assignments = resolve_speakers(m, registry, result["voices"], progress.data)
    progress.data["assignments"] = assignments
    save(progress.path, progress.data)
    save(BUILD / "voice_assignments_used.json", {"model_id": registry["model_id"], "speakers": assignments})
    for k, row in sorted(assignments.items()):
        registry["voices"][k]["voice_id"] = row["voice_id"]  # memory only
        print(f"{row['character']} -> {row['voice_name']} ({row['voice_id']}) [{row['voice_lock']}]", flush=True)


def voices(registry):
    table = registry["voices"]
    legacy = legacy_rows()
    require(registry["schema_version"] == 1 and registry["model_id"] == "eleven_multilingual_v2"
            and set(table) == set(catalog.CHARACTERS) | set(legacy), "Incomplete voice registry")
    public(registry["bgm_prompt"])
    profiles = registry.get("voice_profiles", {})
    require(isinstance(profiles, dict), "Invalid named voice profiles")
    for name, profile in profiles.items():
        require(re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name) is not None
                and approved_hindi_profile(profile)
                and profile.get("public_name") == name and profile.get("voice_profile") == name,
                "Invalid approved Hindi voice profile")
        # Profile aliases are internal selectors; public titles still use the
        # canonical asset row's checked public_name below.
        key = profile.get("character_key")
        require(key is None or key in table and approved_hindi_profile(table[key])
                and table[key]["voice_id"] == profile["voice_id"],
                "Named Hindi profile differs from its character lock")
    assigned = {}
    for k, row in table.items():
        name = clean_title(row["public_name"])
        require(k not in legacy or name == legacy[k]["display_name"], "Legacy name mismatch")
        require(k != BAD_SLUG or name in ("Rollin", "Rollinwa"), "Only Rollin or Rollinwa")
        vid, settings = row["voice_id"], row["voice_settings"]
        require(valid_voice_id(vid) and row.get("voice_lock") in ("auto", "manual")
                and row.get("gender") in ("male", "female")
                and isinstance(row.get("voice_name"), str) and row["voice_name"].strip()
                and re.fullmatch("[a-z][a-z_]*", row.get("archetype", "")),
                f"Missing or invalid voice assignment for {name}")
        peers = assigned.get(vid, [])
        require(not peers or shared_voice_allowed(registry, [*peers, k], vid),
                "Shared voice IDs require explicit approved Hindi profiles")
        assigned.setdefault(vid, []).append(k)
        controls = {"stability", "similarity_boost", "style"}
        require(set(settings) == controls | {"use_speaker_boost"}
                and type(settings["use_speaker_boost"]) is bool
                and all(number(settings[key], 0, 1) for key in controls),
                "Invalid multilingual v2 voice settings")
    return table


@dataclass(frozen=True)
class Timing:
    duration: int
    frames: int
    speed: float
    speech: float
    at: float | None
    effect: float

    @property
    def samples(self):
        return self.frames * SPF


def schedule(scene, speech, effect=0.0, cue_end=0.):
    """Times in the manifest are in native seconds. Round only at frame/sample boundaries."""
    pace = scene.get("speed", RATES[scene["speed_mode"]])
    when = scene["sfx_timing"]
    at = speech + 0.08 if when == "post_dialogue" else when
    requested = scene["fallback_duration"]
    if visible_speech(scene):
        # Provider seconds are a source budget, never the length of the final edit.
        tail = 1.5 if scene.get("singing") else .6
        beat = scene.get("visual_beat", {})
        physical = bool(beat) or bool(scene.get("prop_constraints") and re.search(
            r"(?i)\bbite|\bbites|\bbiting|\beat(?:s|ing)?\b|\bswallow|\bthrow|\bcatch", scene["visual_prompt"]))
        if physical:
            tail = max(tail, 1.2)
            requested = max(requested, 6.5)
        if beat.get("at_sec") == "post_dialogue":
            tail = max(tail, .08 / pace + beat["duration_sec"])
        frames = math.ceil(max(requested / pace, speech / pace + tail, cue_end / pace + .08) * FPS)
        require(cue_end <= frames / FPS * pace, "Effect would overrun the speaking edit")
        duration = max(4, math.ceil(frames / FPS * pace))
        require(duration <= 15, "Split this line before video generation")
        return Timing(duration, frames, pace, speech, at, effect)
    tail = 1.5 if scene.get("singing") else .6
    if requested < 4:
        # Provider floor is four seconds. Keep the original pace and trim the spare source.
        require(speech == 0 or (requested - speech / pace) >= tail + 1/FPS,
                "Short reaction would clip a voice. Increase its duration.")
        return Timing(4, math.ceil(requested * FPS), pace, speech, at, effect)
    for duration in range(math.ceil(requested), 16):
        if cue_end + 0.08 > duration:
            continue
        frames = round(duration * FPS / pace)
        ratio = duration * FPS / frames
        if speech and (duration - speech) / ratio < tail + 1 / FPS:
            continue
        if at is not None and at + effect + 0.08 > duration:
            continue
        return Timing(duration, frames, ratio, speech, at, effect)
    raise Invalid("Speech, tail or SFX exceed 15 seconds. Split this beat before video.")


def number(value, low, high):
    return type(value) in (int, float) and low <= value <= high


def visible_speech(scene):
    return bool(scene["speaker"] and scene["dialogue"] and not scene.get("offscreen_only"))


def lip_endpoint(scene):
    if not visible_speech(scene):
        return None
    default = "off" if scene["speaker"] in {"pentabro", "cobralee", "feyrinix"} else None
    mode = scene.get("lipsync_mode", default)
    return {"v3": SYNCS[0], "v2_pro": SYNCS[1], "off": None, None: SYNC}[mode]


def endpoint(scene):
    return MODELS[1] if scene.get("video_tier", "standard") == "fast" else MODEL


def cue_time(value):
    return number(value, 0, 14.9) or value in ("word", "post_dialogue")


def validate_beat(s):
    beat = s.get("visual_beat")
    if "visual_beat" in s:
        require(isinstance(beat, dict) and beat.get("kind") in ("impact", "twist")
                and cue_time(beat.get("at_sec")) and s["kind"] != "reaction",
                "Declare a visible contact or twist")
        when = beat["at_sec"]
        keys = {"kind", "action", "at_sec"}
        if when == "word":
            keys.add("word")
            word = public(beat.get("word"), 80)
            matches = re.findall(r"(?<!\w)" + re.escape(word) + r"(?!\w)", s["dialogue"])
            require(visible_speech(s) and len(matches) == 1,
                    "Choose one unique spoken word for the twist")
            if "tts_text" in s:
                keys.add("tts_word")
                spoken_word = public(beat.get("tts_word"), 80)
                require(len(re.findall(r"(?<!\w)" + re.escape(spoken_word) + r"(?!\w)",
                                       s["tts_text"])) == 1,
                        "Choose one exact tts_word in the TTS script for aligned cues")
        elif when == "post_dialogue":
            keys.add("duration_sec")
            require(visible_speech(s) and number(beat.get("duration_sec"), .25, 3),
                    "A post-dialogue action needs a bounded duration")
        require(set(beat) == keys, "Invalid visual beat fields")
        public(beat["action"], 350)

    def aligned(at, contact=False):
        require(beat and beat["at_sec"] == at and (not contact or beat["kind"] == "impact"),
                "Match the cue to an explicit visual impact or twist")

    if s["kind"] == "impact" or s["sfx_prompt"]:
        aligned(s["sfx_timing"], s["kind"] == "impact")
    for cue in s["camera_fx"]:
        if cue["type"] in ("dramatic_zoom", "impact_shake") or isinstance(cue["at_sec"], str):
            aligned(cue["at_sec"])
    if "bgm_freeze_drop" in s:
        aligned(s["bgm_freeze_drop"]["at_sec"])
    for cue in s.get("sfx_events", []):
        # Incidental Foley may be independent. Never let a hit bypass the beat via the array.
        if (s["kind"] == "dialogue" or isinstance(cue["at_sec"], str)
                or re.search(r"(?i)slap|impact|thud|punch|smack|crash|splat|whack|hit|bang|थप्पड़",
                             cue["sfx_prompt"])):
            aligned(cue["at_sec"])


def validate_camera(scene):
    cues = scene.get("camera_fx", [])
    if isinstance(cues, dict):
        cues = [cues]
    require(isinstance(cues, list), "Camera cues must be an object or array")
    for cue in cues:
        require(isinstance(cue, dict) and {"type", "at_sec", "duration_sec"} <= cue.keys()
                and cue_time(cue["at_sec"]),
                "Invalid camera cue")
        extras = cue.keys() - {"type", "at_sec", "duration_sec"}
        kind, length = cue["type"], cue["duration_sec"]
        if kind == "impact_shake":
            require(extras == {"intensity"}
                    and number(length, .25, .45) and number(cue["intensity"], 8, 18),
                    "Invalid impact shake")
        elif kind == "dramatic_zoom":
            require(extras == {"target_scale"} and number(length, 1/FPS, 15)
                    and number(cue["target_scale"], 1.12, 1.25), "Invalid dramatic zoom")
        else:
            require(kind == "freeze_frame_beat" and not extras and number(length, .35, .65),
                    "Invalid freeze beat")
    scene["camera_fx"] = cues


def fx_windows(scene, t):
    windows = []
    for cue in scene.get("camera_fx", []):
        start = round(cue["at_sec"] * FPS / t.speed)
        count = max(1, round(cue["duration_sec"] * FPS))
        require(max(0, scene["cut_in"]) <= start and start + count <= t.frames + min(0, scene["cut_out"]),
                "Camera effect crosses a cut")
        if cue["type"] == "impact_shake" and scene["kind"] == "impact":
            require(abs(start - round(t.at * FPS / t.speed)) <= 1, "Align shake to the scored impact")
        if cue["type"] == "freeze_frame_beat":
            require(not visible_speech(scene) or start >= math.ceil(t.speech * FPS / t.speed),
                    "Freeze would hide visible speech")
        windows.append((start, count, cue))
    return windows


def validate_audio(s, i, scenes, used, approved):
    kind = s["kind"]
    off = s.get("offscreen_voice")
    if "offscreen_voice" in s:
        require(kind in ("chase", "reaction", "walk") and not s["speaker"] and isinstance(off, dict)
                and set(off) - {"distance"} == {"speaker", "dialogue", "at_sec", "volume"}
                and off.get("distance", "normal") in ("normal", "far", "muffled")
                and number(off["at_sec"], 0, 14) and number(off["volume"], 0.001, 1),
                "Use one off-screen voice on a wordless chase or cutaway")
        key = slug(off["speaker"])
        require(key == off["speaker"] and key not in s["cast"] and (key not in SPECIAL or key in approved),
                "Off-screen speaker must be distinct, approved and outside the frame")
        used.add(character_path(key).relative_to(ROOT).as_posix())
        public(off["dialogue"], 450)
    if "voice_override" in s:
        v = s["voice_override"]
        require((s["speaker"] or off) and isinstance(v, dict) and v
                and v.keys() <= {"stability", "similarity_boost", "style"}
                and all(number(x, 0, 1) for x in v.values()), "Invalid multilingual v2 emotion settings")
    events = s.get("sfx_events", [])
    require(isinstance(events, list), "SFX array required")
    for cue in events:
        require(isinstance(cue, dict) and set(cue) == {"at_sec", "sfx_prompt"}
                and cue_time(cue["at_sec"]), "Invalid Foley cue")
        public(cue["sfx_prompt"], 450)
    if "bgm_freeze_drop" in s:
        drop = s["bgm_freeze_drop"]
        require(isinstance(drop, dict) and set(drop) == {"at_sec", "duration_sec", "sfx_prompt"}
                and cue_time(drop["at_sec"])
                and number(drop["duration_sec"], .4, .6),
                "Invalid freeze-drop")
        public(drop["sfx_prompt"], 450)
    require(kind != "reaction" or not (s["sfx_prompt"] or events or s.get("bgm_freeze_drop")),
            "No reaction effects")
    if kind == "impact" and not s["sfx_prompt"]:
        require(events and number(events[0]["at_sec"], .4, s["fallback_duration"] - .6),
                "First impact cue must identify the contact")
        s["sfx_timing"] = events[0]["at_sec"]
    validate_beat(s)
    for key in ("j_cut_sec", "l_cut_sec"):
        if key in s:
            v = s[key]
            require(type(v) in (int, float) and math.isfinite(v) and v >= 0, "Invalid split cut")
            s[key] = min(.45, max(.20, v)) if v else 0.
        neighbor = i - 2 if key == "j_cut_sec" else i
        if visible_speech(s) or (0 <= neighbor < len(scenes) and visible_speech(scenes[neighbor])):
            s[key] = 0.0
    require(not s.get("j_cut_sec") or i > 1 and not scenes[i-2].get("l_cut_sec"),
            "J-cut needs an incoming boundary without an L-cut")
    require(not s.get("l_cut_sec") or i < len(scenes), "Last shot has no outgoing cut")


def validate(m, registry, entries):
    table = voices(registry)
    require(MODEL in MODELS and SYNC in SYNCS, "Endpoint needs verified schema")
    require(re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", m["reel_id"]) and m["mid_action_hook"] is True,
            "Reel ID and mid-action opening required")
    titles = m["telegram_titles"]
    require(isinstance(titles, list) and len(titles) == 3, "Three Telegram titles required")
    for title in titles:
        clean_title(title)
    music = m["bgm_config"]
    fallback = music.get("fallback", registry["fallback_bgm"])
    require(music["source"] in ("elevenlabs", "repository")
            and all(p in entries and p.startswith("bgm/cartoon_comedy_")
                    for p in (fallback, registry["fallback_bgm"])), "Invalid comedy BGM")
    public(music.get("bgm_prompt", registry["bgm_prompt"]))
    scenes = m["scenes"]
    require(isinstance(scenes, list) and bool(scenes), "Empty reel")
    prop_locks = m.get("prop_locks", {})
    require(isinstance(prop_locks, dict) and len(prop_locks) <= 20, "Invalid reel prop locks")
    for key, lock in prop_locks.items():
        require(re.fullmatch(r"[a-z][a-z0-9_]{0,59}", key), "Invalid prop identifier")
        public(lock, 600)
    used = {fallback}
    axis, previous, background, dialogue_number = {}, None, None, 0
    approved = set(m.get("explicitly_requested_characters", []))
    require(approved <= SPECIAL, "Invalid opt-in roster")
    for i, s in enumerate(scenes, 1):
        require(REQUIRED <= s.keys() and set(s) <= REQUIRED | EXTRAS
                and type(s["scene_id"]) is int and s["scene_id"] == i,
                f"Invalid fields or scene sequence at scene {i}")
        require(type(s.get("chain_from_prev_last_frame", False)) is bool
                and (i > 1 or not s.get("chain_from_prev_last_frame"))
                and type(s.get("offscreen_only", False)) is bool
                and s.get("lipsync_mode", "v3") in ("v3", "v2_pro", "off")
                and s.get("video_tier", "standard") in ("standard", "fast"), "Invalid shot routing")
        if s["speaker"] == "":
            s["speaker"] = None
        validate_camera(s)
        require(s["allow_fourth_wall"] is False and s["background_crop_mode"] == ("A" if i%2 else "B"),
                "Fourth wall prohibited. Alternate A/B from the first shot.")
        require(isinstance(s["characters"], list) and 1 <= len(s["characters"]) <= 2,
                "Use matched singles/pairs for groups")
        cast = [slug(k) for k in s["characters"]]
        require(len(cast) == len(set(cast)) and not ((set(cast) & SPECIAL) - approved),
                "Duplicate or opt-in-only character")
        bg = catalog.choose_background(filename=s["background"])
        background = background or bg
        require(bg == background, "Village changed")
        refs = tuple(character_path(k) for k in cast) + (bg,)
        used.update(p.relative_to(ROOT).as_posix() for p in refs)
        if len(cast) == 2:
            for j, k in enumerate(cast):
                require(axis.setdefault(k, j) == j, "Screen sides flipped")
        kind = s["kind"]
        require(kind in ("dialogue", "reaction", "walk", "impact", "chase")
                and s["speed_mode"] == ("chase" if kind == "chase" else "normal")
                and not (kind == previous == "chase"), "Invalid staging or consecutive chase")
        previous = kind
        require(number(s["fallback_duration"], 2 if kind == "reaction" else 4, 15)
                and type(s.get("singing", False)) is bool, "Invalid duration or singing flag")
        speed = s.get("speed", RATES[s["speed_mode"]])
        require(number(speed, 1.15, 1.20) if kind == "chase" else number(speed, 1.0, 1.0),
                "Normal scenes require 1.0x; only chase/sprint allows 1.15x to 1.20x")
        props = s.get("props", [])
        require(isinstance(props, list) and all(isinstance(k, str) and k in prop_locks for k in props)
                and len(set(props)) == len(props), "Unknown or duplicate scene prop")
        prompt = public(s["visual_prompt"])
        # Explicit references plus named prop mentions cover existing prompt-only manifests.
        mentioned = prompt + " " + s.get("visual_beat", {}).get("action", "") + " " + s["dialogue"]
        selected = set(props)
        for key in prop_locks:
            terms = [key, key.replace("_", " "), *[w for w in key.split("_") if len(w) >= 4]]
            if any(re.search(r"(?i)(?<!\w)" + re.escape(term) + r"(?!\w)", mentioned) for term in terms):
                selected.add(key)
        s["prop_constraints"] = [prop_locks[k] for k in sorted(selected)]
        require(kind == "chase" or not re.search(r"(?i)\b(?:chase[sd]?|chasing|sprint(?:s|ing)?|running)\b", prompt),
                "Running requires explicit chase staging and speed")
        require(not re.search(r"(?i)(?:look|stare|wink|wave|speak)\w* (?:directly )?(?:at|into|to) "
                              r"(?:the )?(?:camera|viewer|lens)|fourth.wall|treadmill|face morph|"
                              r"floating (?:stickers?|stars?)|smoke clouds?|@image", prompt),
                "Visual direction conflicts with locked staging")
        if kind == "dialogue":
            require(s["speaker"] in cast, "One visible speaking slug required")
            public(s["dialogue"], 450)
            dialogue_number += 1
        else:
            require(s["speaker"] is None and s["dialogue"] == "" and not s.get("singing"),
                    "Silent beats cannot have speech")
        if "tts_text" in s:
            require(bool(s["speaker"] or s.get("offscreen_voice")), "TTS text needs a speaker")
            public(s["tts_text"], 600)
        if kind in ("impact", "chase"):
            role = "actor" if kind == "impact" else "runner"
            require(len(cast) == 2 and s.get(role) in cast, "Pair with explicit action roles required")
        if kind == "chase":
            require(not re.search(r"(?i)smil|laugh|grin|jogg|warm.up", prompt), "Chase expression conflict")
        when = s["sfx_timing"]
        if s["sfx_prompt"] != "":
            public(s["sfx_prompt"], 450)
            require((kind == "impact" and type(when) in (int, float)
                     and 0.4 <= when <= s["fallback_duration"] - 0.6)
                    or (kind == "dialogue" and cue_time(when)),
                    "Only timed impacts and dialogue beats allowed")
        else:
            require(when is None, "Missing matching SFX and timing")
        s["cast"] = cast
        validate_audio(s, i, scenes, used, approved)
        s["shot"] = dialogue_number
        s["refs"] = refs
        s["pins"] = [entries[p.relative_to(ROOT).as_posix()]["sha256"] for p in refs]
        s["names"] = [table[k]["public_name"] for k in cast]
    # Positive boundary offset is a J-cut. Negative is an L-cut.
    # Quantize once, to a representable 5–10 frames at 24 fps.
    offsets = [0]
    for left, right in zip(scenes, scenes[1:]):
        shift = right.get("j_cut_sec", 0) - left.get("l_cut_sec", 0)
        offsets.append(max(-10, min(10, round(shift * FPS))))
    offsets.append(0)
    for i, s in enumerate(scenes):
        s["cut_in"], s["cut_out"] = offsets[i:i+2]
        if visible_speech(s):
            require(s["cut_in"] == s["cut_out"] == 0, "Speaking boundary shifted")
            print(f"Scene {s['scene_id']}: matched 150 ms opening lead, sync {lip_endpoint(s) or 'off'}")
        s["sides"] = [("LEFT", "RIGHT")[axis[k]] if k in axis else "CENTER" for k in s["cast"]]
    require(m["asset_pins"] == {p: entries[p]["sha256"] for p in used}, "Scene pin mismatch")
    return table


def direction(s, t):
    parts = [
        "Original stylized cinematic 3D cartoon, vertical 9:16, one continuous shot.",
        STYLE_LOCK,
        "Empty background — STRICTLY ZERO extra people, ZERO random villagers, ZERO kids or bystanders in frame.",
        "Only the assigned fictional cast. No doubles, reflections, text, popups, stickers, sparks, "
        "stars, smoke clouds, morphing, swapped faces, outfits or roles. Preserve each reference's "
        "distinct identity, hair, colors, patterns, accessories and full clothing within the unified adult style.",
        "No floating props, inflated pink cheek lumps, balloons, random thumbs-up gestures or "
        "frozen mannequin poses. Natural active head and hand gestures and blinking from 0.0s to "
        "clip end. Match prop color, size, position and state across cuts except for scripted changes.",
        "Keep 180-degree axis, positions, matched boundary poses and prop ownership. "
        "15% headroom, eyes near upper third, same relative scale. Never address or look into the lens.",
        "Flat dirt plane, firmly planted feet, crisp grounded contact shadows under the characters' boots "
        "on the village dirt ground. Match actual footwear. Natural push-off, subtle dust puffs on "
        "footfalls, sprints and landings. No floating feet.",
        "gentle breeze swaying tree leaves and grass, subtle sunlit dust motes floating in the air",
        "consistent warm afternoon sunlight with subtle rim light along characters' shoulders and hair "
        "separating them cleanly from the background",
    ]
    for lock in s.get("prop_constraints", []):
        parts.append("EXACT PROP CONTINUITY LOCK: " + lock +
                     ". Preserve exact count, shape, scale, material and ownership across cuts. "
                     "No multiplication, replacement fruit, spikes or stems. Only the explicitly scripted state change is allowed.")
    if s["scene_id"] == 1:
        parts.append("Frame one already mid-action. Land the hook within two seconds, no idle opening.")
    for j, (key, name, side) in enumerate(zip(s["cast"], s["names"], s["sides"]), 1):
        lock = CHARACTER_CONTRAST_LOCKS.get(key, "retain distinct facial structure and reference costume")
        parts.append(f"@Image{j} only = {name} on {side}. Identity lock: {lock}.")
    framing = "A, wider centered road" if s["background_crop_mode"] == "A" else "B, tighter tree-side composition"
    parts.append(f"@Image{len(s['refs'])} is the same village environment, Crop {framing}. No axis reversal.")
    if s.get("chain_from_prev_last_frame"):
        parts.append("Use @Image3 for opening prop positions, pose, eyelines and sunlight. "
                     "Only the assigned cast may appear. Continue the action immediately.")
    if s["fallback_duration"] < 4:
        parts.append(f"Complete the reaction and return to the loop pose within {t.frames/FPS*t.speed:.2f}s.")
    parts.append(s["visual_prompt"])
    if s["kind"] in ("dialogue", "reaction", "impact") and len(s["cast"]) == 2:
        parts.append("Characters look directly at each other while talking and reacting; strictly NO "
                     "looking at the camera, NO breaking the fourth wall.")
    elif len(s["cast"]) == 1:
        parts.append("Hold the off-screen partner eyeline three-quarters away from the camera.")
    if visible_speech(s):
        sync = lip_endpoint(s)
        if sync:
            parts.append("Medium close-up. Only the unmasked speaker's face is visible and in focus. "
                         "Frame the silent listener from behind at the edge, mouth hidden." if len(s["cast"]) == 2
                         else "Unmasked solo medium close-up, face clear.")
        else:
            parts.append("Keep any mask intact. Express speech through rhythmic head and body movement.")
        parts.append("natural eye blinks, expressive eyebrow lifts, and subtle head bobs synced to speech")
        for key, name in zip(s["cast"], s["names"]):
            if key == s["speaker"]:
                movement = "mouth the line" if sync else "gesture while speaking"
                parts.append(f"During 0.0–{OPENING_LEAD:.2f}s take a natural opening breath with active expression. "
                             f"{name} alone must {movement} once from {OPENING_LEAD:.2f} to {t.speech:.3f}s, "
                             "opening the mouth clearly on the very first syllable. "
                             f"Exact line “{s['dialogue']}”. Continue moving silently through the cut "
                             f"at {t.frames / FPS * t.speed:.3f}s, no ad-libs.")
            else:
                parts.append(f"{name} listens silently with mouth firmly closed.")
    else:
        parts.append("Wordless beat. No dialogue or lip movement.")
    if beat := s.get("visual_beat"):
        parts.append(f"At exactly {s['beat_time']:.4f}s, {beat['action']}")
    if len(s["cast"]) == 1 or s["kind"] == "reaction" or visible_speech(s):
        parts.append("50mm cinema lens look, shallow depth of field with softly blurred village background (subtle bokeh)")
    if s["kind"] in ("walk", "chase", "impact"):
        parts.append("natural secondary motion on hair, beard, loose cloth, and accessories reacting "
                     "realistically to movement and impact, only where present in each reference")
    if s["kind"] == "walk":
        parts.append("At 0.0s already walking. Track real displacement and alternating foot plants. "
                     "Near dirt passes faster than fences and trees. No treadmill or sliding.")
    if s["kind"] == "impact":
        a = s["cast"].index(s["actor"])
        parts.append(f"Crisp full-body two-shot. {s['names'][a]} initiates, {s['names'][1-a]} receives. "
                     f"0.4s anticipation then one readable comic contact at {t.at:.3f}s. "
                     "Show weight transfer, recoil, grimace, grounded recovery, no smiles or injury. "
                     "Keep heads and feet visible. No disconnected jumps or extra hits.")
    if s["kind"] == "chase":
        r = s["cast"].index(s["runner"])
        direction, sweep = ("right", "right to left") if r else ("left", "left to right")
        parts.append(f"0.0s full speed, already mid-stride. Panicked {s['names'][r]} runs {direction}, "
                     f"angry scowling {s['names'][1-r]} pursuing. 90° side-profile lateral tracking, "
                     "no smiling or warm-up. Explosive long strides, alternating foot plants, "
                     "real displacement, sharp faces. High-speed lateral tracking/dolly camera "
                     "moving rapidly alongside the sprinter — background trees, wooden fences, haystacks, "
                     f"and village huts MUST visibly sweep/rush past from {sweep} across the frame with "
                     "strong background motion blur. Strictly NO static/locked background camera, strictly "
                     "NO running in place / treadmill effect. Heavy horizontal blur and depth parallax.")
    prompt = " ".join(parts)
    require(BAD_SLUG not in prompt.casefold(), "Internal name leaked to provider")
    return prompt


def fal_error_detail(response):
    """Extract only short, single-line fal validation messages. Never dump the response."""
    def messages(value, depth=0):
        if depth > 4:
            return
        if isinstance(value, str):
            yield value
        elif isinstance(value, list):
            for item in value[:4]:
                yield from messages(item, depth + 1)
        elif isinstance(value, dict):
            for key in ("detail", "message", "msg"):
                if key in value:
                    yield from messages(value[key], depth + 1)

    try:
        data = bytearray()
        for chunk in response.iter_content(8192):
            if len(data) + len(chunk) > 65536:
                return ""
            data.extend(chunk)
        body = json.loads(data)
        if not isinstance(body, dict):
            return ""
        reasons = []
        for line in messages({"detail": body.get("detail"), "message": body.get("message")}):
            line = " ".join("".join(c if c.isprintable() else " " for c in line).split())
            for key in PROVIDER_KEYS + DELIVERY_KEYS:
                secret = os.getenv(key)
                if secret:
                    line = line.replace(secret, "[redacted]")
            line = re.sub(r"(?i)(?:https?://|data:|www\.)\S+", "[redacted]", line)
            # Cut off echoed credentials, header dumps and signed query parameters.
            line = re.split(r"(?i)\b(?:headers?|authorization|bearer|cookie|key|api[_ -]?key|fal[_ -]?key|"
                            r"[\w-]*token|password|secret|signature)\b|\b[\w-]+-[\w-]+\s*:|::|[{}?&]", line, 1)[0]
            line = re.sub(r"[\w+/=-]{32,}", "[redacted]", line).strip()
            if line and line not in reasons:
                reasons.append(line)
        return " | ".join(reasons)[:400]
    except Exception:
        # A malformed or unreadable error must not mask the HTTP status.
        return ""


def request(method, url, *, headers=None, payload=None, target=None, music=False):
    """One HTTP operation. No redirect, automatic POST retry, URL or response-body logging."""
    import requests
    with requests.Session() as client:
        client.mount("https://", requests.adapters.HTTPAdapter(max_retries=0))
        with client.request(method, url, headers=headers, json=payload, timeout=(15, 240),
                            stream=True, allow_redirects=False) as response:
            if music and response.status_code in (402, 403):
                event("music unavailable, using approved local track", status=response.status_code)
                return False
            if 400 <= response.status_code < 500:
                reason = f"Provider refused HTTP {response.status_code}"
                host = urlparse(url).hostname or ""
                if host in ("queue.fal.run", "fal.media") or host.endswith(".fal.media"):
                    detail = fal_error_detail(response)
                    if detail:
                        reason += f" — {detail}"
                if response.status_code in (400, 401, 402, 403, 404, 422, 429):
                    raise Rejected(reason)
                raise Invalid(reason)
            require(200 <= response.status_code < 300, f"Provider returned HTTP {response.status_code}")
            if target is None:
                return response.json()
            total = 0
            with target.open("xb") as dest:
                for chunk in response.iter_content(1024*256):
                    total += len(chunk)
                    require(total < 300_000_000, "Media size limit exceeded")
                    dest.write(chunk)
            require(total > 0, "Empty media")
            return True


def repair_scope(text, binding, scenes):
    if not text:
        return []
    require(binding["resume"] and binding["mode"] in ("full_paid", "dry_run")
            and re.fullmatch(r"[1-9][0-9]*(?: *, *[1-9][0-9]*)*", text),
            "Use regenerate_scenes with a resume run ID and comma-separated IDs for full repair")
    ids = [int(x) for x in text.split(",")]
    require(len(set(ids)) == len(ids) and max(ids) <= len(scenes), "Duplicate or unknown repair scene")
    linked = set(ids)
    for i, scene in enumerate(scenes, 1):
        if scene.get("chain_from_prev_last_frame") and i-1 in linked:
            linked.add(i)
    missing = sorted(linked - set(ids))
    require(not missing, f"Linked successors need explicit repair approval. Include scene IDs {missing}")
    print("Repair scope confirmed. Only these scene IDs can incur generation costs:", sorted(ids))
    return sorted(ids)


def check_repair_manifest(archive, prior, current, ids, files):
    raw = archive.read("manifest.json")
    require(hashlib.sha256(raw).hexdigest() == prior["manifest"], "Source story digest mismatch")
    old = json.loads(raw)
    require({k: v for k, v in old.items() if k != "scenes"} ==
            {k: v for k, v in current.items() if k != "scenes"}
            and len(old["scenes"]) == len(current["scenes"]), "Global repair settings changed")
    for i, (a, b) in enumerate(zip(old["scenes"], current["scenes"]), 1):
        require(a["kind"] == b["kind"] and a["characters"] == b["characters"],
                "Repair must preserve cast and shot type for continuity")
        if i in ids:
            continue
        require(a == b, f"Unselected scene {i} changed")
        if a.get("chain_from_prev_last_frame") and i > 1:
            require(old["scenes"][i-2].get("l_cut_sec") == current["scenes"][i-2].get("l_cut_sec"),
                    "Unselected bridge timing changed")
        required = ["seedance.mp4"]
        if a["speaker"] or a.get("offscreen_voice"):
            required.append("speech.mp3")
        if lip_endpoint(a):
            required.append("synced.mp4")
        total = len(a.get("sfx_events", [])) + bool(a["sfx_prompt"]) + bool(a.get("bgm_freeze_drop"))
        required.extend("effect.mp3" if not j else f"effect_{j}.mp3" for j in range(total))
        require(all(files.get(f"scene_{i:03d}/{name}", {}).get("status") == "done" for name in required),
                f"Unselected scene {i} is incomplete. Resume or explicitly select it.")
    if current["bgm_config"]["source"] == "elevenlabs":
        require(files.get("music.mp3", {}).get("status") in ("done", "fallback"),
                "Repair requires a verified music bed")


class Progress:
    """Bind each chargeable output to stable inputs. Never restore gates or executable files."""
    def __init__(self, binding, manifest):
        self.repair = set(binding["repair"])
        self.manifest = manifest
        self.path = BUILD / "progress.json"
        self.data = {"binding": binding, "files": {}}
        if binding["resume"]:
            self.restore(binding)
        save(self.path, self.data)

    def restore(self, binding):
        import zipfile
        source = ROOT / "build/resume.zip"
        receipt = read(ROOT / "build/resume.json")
        require(receipt["run"] == binding["resume"] and receipt["sha256"] == digest(source),
                "Wrong source run or archive")
        with zipfile.ZipFile(source) as archive:
            require(len(archive.namelist()) == len(set(archive.namelist())), "Duplicate recovery entries")
            old = json.loads(archive.read("progress.json"))
            prior = old["binding"]
            ignored = {"run", "commit", "resume", "mode", "repair", "engine", "rules"}
            # Source/rules edits do not invalidate paid media; lookup still checks each exact stage key.
            if self.repair:
                require(prior["mode"] == "full_paid", "Repair needs a full source run")
                check_repair_manifest(archive, prior, self.manifest, self.repair, old["files"])
                ignored.add("manifest")
            require(prior["run"] == binding["resume"] and prior["commit"] == receipt["commit"]
                    and prior["mode"] in ("audio_preview", "full_paid")
                    and all(prior[k] == v for k, v in binding.items()
                            if k not in ignored),
                    "Resume requires matching manifest, voices, engine, pins and endpoints")
            require(self.repair or prior["mode"] != binding["mode"]
                    or "telegram_delivery.json" not in archive.namelist(),
                    "Delivery already attempted for this mode. Check the original run.")
            for name, row in old["files"].items():
                require(re.fullmatch(r"music\.mp3|scene_[0-9]{3,}/(?:speech\.mp3|effect(?:_[0-9]+)?\.mp3|"
                                     r"seedance\.mp4|synced\.mp4)", name), "Unknown resume file")
                if name.startswith("scene_") and int(name[6:].split("/")[0]) in self.repair:
                    require(row["status"] in ("done", "failed"),
                            "Resolve ambiguous or outstanding charges before replacing a scene")
                    continue
                if row["status"] == "done":
                    path = BUILD / name
                    path.parent.mkdir(exist_ok=True)
                    require(0 < archive.getinfo(name).file_size < 300_000_000, "Invalid resume size")
                    with archive.open(name) as src, path.open("xb") as dst:
                        shutil.copyfileobj(src, dst)
                    require(digest(path) == row["sha256"], "Resume hash mismatch")
                    if path.name == "speech.mp3":
                        ff("-i", path, "-map", "0:a:0", "-f", "null", "-")
                    elif name.endswith(".mp3"):
                        seconds(path)
                    else:
                        verify_shot(path, row["duration"])
                else:
                    require(row["status"] in ("queued", "failed", "fallback"),
                            "Unconfirmed charge in source run. Review before resubmitting.")
                self.data["files"][name] = row
            self.data["assignments"] = old.get("assignments", {})
            self.data["source"] = receipt
            event("verified resume", files=len(old["files"]), run=binding["resume"])

    def lookup(self, path, key):
        name = path.relative_to(BUILD).as_posix()
        row = self.data["files"].get(name)
        if self.repair and (name == "music.mp3" or int(name[6:].split("/")[0]) not in self.repair):
            require(row and row["status"] in ("done", "fallback"), "Unapproved repair charge blocked")
        require(not row or row["key"] == key, "Saved stage input changed. Refusing duplicate submission.")
        return row or {}

    def mark(self, path, key, status, **details):
        if status == "done":
            details["sha256"] = digest(path)
        self.data["files"][path.relative_to(BUILD).as_posix()] = dict(key=key, status=status, **details)
        save(self.path, self.data)


def word_start(line, word, alignment):
    match = re.search(r"(?<!\w)" + re.escape(word) + r"(?!\w)", line)
    require(match and isinstance(alignment, dict) and
            "".join(alignment.get("characters", [])) == line,
            "Missing exact speech alignment. Do not guess a punchline time.")
    starts = alignment.get("character_start_times_seconds")
    require(isinstance(starts, list) and len(starts) == len(line)
            and number(starts[match.start()], 0, 15), "Invalid word timestamp")
    return starts[match.start()]


def eleven(route, body, path, *, music=False, word=None):
    # Request alignment in the same TTS submission. Restore it with the original MP3.
    if word:
        route += "/with-timestamps"
    key = fingerprint([route, body, word] if word else [route, body])
    old = progress.lookup(path, key)
    if old.get("status") in ("done", "fallback"):
        return old["word_start"] if word else old["status"] == "done"
    progress.mark(path, key, "submitting")
    event("ElevenLabs submission", file=path.name, body_hash=key)
    details = {}
    try:
        result = request("POST", "https://api.elevenlabs.io/v1/" + route + "?output_format=mp3_44100_128",
                         headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"],
                                  "Accept": "application/json" if word else "audio/mpeg"},
                         payload=body, target=None if word else path, music=music)
        if word:
            with path.open("xb") as audio:
                audio.write(base64.b64decode(result["audio_base64"], validate=True))
            details["word_start"] = word_start(body["text"], word, result.get("alignment"))
        ok = bool(result)
    except Rejected:
        progress.mark(path, key, "failed")
        raise
    if ok:
        if path.name == "speech.mp3":
            ff("-i", path, "-map", "0:a:0", "-f", "null", "-")
        else:
            seconds(path)
    progress.mark(path, key, "done" if ok else "fallback", **details)
    return details["word_start"] if word else ok


def queue_url(url):
    parsed = urlparse(url)
    require(parsed.scheme == "https" and parsed.netloc == "queue.fal.run",
            "Unexpected queue host")
    return url


def media_url(url):
    parsed = urlparse(url)
    require(parsed.scheme == "https" and parsed.hostname and not parsed.username and
            (parsed.hostname == "fal.media" or parsed.hostname.endswith(".fal.media")
             or parsed.hostname == "storage.googleapis.com"), "Unexpected media host")
    return url


def fal_job(endpoint, body_factory, dest, key, duration):
    old = progress.lookup(dest, key)
    if old.get("status") == "done":
        require(old["duration"] == duration, "Wrong restored shot duration")
        return
    auth = {"Authorization": "Key " + os.environ["FAL_KEY"]}
    if old.get("status") == "queued":
        job = old["job"]
    else:
        body = body_factory()
        event("fal submission", file=dest.name, endpoint=endpoint)
        progress.mark(dest, key, "submitting")
        try:
            result = request("POST", "https://queue.fal.run/" + endpoint,
                             headers={**auth, "X-Fal-No-Retry": "1", "x-app-fal-disable-fallback": "true"},
                             payload=body)
        except Rejected:
            progress.mark(dest, key, "failed")
            raise
        job = {k: result[k] for k in ("status_url", "response_url", "request_id")}
    rid = job["request_id"]
    require(re.fullmatch(r"[\w-]{1,100}", rid), "Invalid queue response")
    status_url, result_url = queue_url(job["status_url"]), queue_url(job["response_url"])
    require(all(rid in urlparse(u).path and not urlparse(u).query for u in (status_url, result_url)),
            "Unexpected queue links")
    progress.mark(dest, key, "queued", job=job)
    event("fal accepted", request_id=rid, file=dest.name)
    deadline = time.monotonic() + 1200
    while time.monotonic() < deadline:
        state = request("GET", status_url, headers=auth)
        if state.get("error") or state.get("error_type") or state["status"] == "FAILED":
            progress.mark(dest, key, "failed")
            raise Invalid("Provider stopped generation")
        if state["status"] == "COMPLETED":
            result = request("GET", result_url, headers=auth)
            url = media_url(result["video"]["url"])
            request("GET", url, target=dest)
            verify_shot(dest, duration)
            progress.mark(dest, key, "done", duration=duration)
            event("fal media saved", file=dest.name, sha256=digest(dest))
            return url
        require(state["status"] in ("IN_QUEUE", "IN_PROGRESS"), "Unexpected queue state")
        time.sleep(5)
    raise Invalid("Queue timed out. Inspect saved request ID before any further spending.")


def trim_speech(source, dest, *, measure_lead=False):
    # Normalize the front once, then add the same 150 ms lead to sync and final audio.
    # Reverse for the second edge so pauses within a line are never removed.
    edge = ("silenceremove=start_periods=1:start_duration=0.012:start_threshold=-52dB:"
            "start_silence=0:detection=rms:window=0.010")
    tail = edge.replace("start_silence=0:", "start_silence=0.040:")
    start = f"aresample={HZ},aformat=channel_layouts=mono"
    lead = 0.
    if measure_lead:
        # Count decoded samples removed at the front only. Ignore MP3 container padding.
        def samples(chain):
            return len(ff("-i", source, "-vn", "-af", chain, "-f", "s16le", "pipe:1").stdout) // 2
        lead = (samples(start) - samples(f"{start},{edge}")) / HZ
    ff("-i", source, "-vn", "-af", f"{start},{edge},areverse,{tail},areverse,"
       f"adelay={round(OPENING_LEAD * HZ)}S:all=1,asetpts=N/SR/TB",
       "-ar", HZ, "-ac", 1, "-c:a", "pcm_s16le", dest)
    require(dest.stat().st_size > HZ * .08, "No usable voice after edge trim")
    return seconds(dest), lead


def resolve_beat(scene, speech, onset):
    beat = scene.get("visual_beat")
    if not beat:
        return
    when = beat["at_sec"]
    at = onset if when == "word" else speech + .08 if when == "post_dialogue" else when
    require(number(at, 0, 15), "Missing beat time")
    if visible_speech(scene) and when != "post_dialogue":
        require(at < speech, "Visual cue cannot start in the silent dialogue tail")
    elif not visible_speech(scene):
        require(at < scene["fallback_duration"], "Visual beat outside source")
    scene["beat_time"] = at
    for cue in [*scene["camera_fx"], *scene.get("sfx_events", []), scene.get("bgm_freeze_drop")]:
        if cue and cue["at_sec"] == when:
            cue["at_sec"] = at
    if scene["sfx_timing"] == when:
        scene["sfx_timing"] = at
    scene["camera_fx"].sort(key=lambda c: c["at_sec"])


DISTANCE = {
    "normal": "",
    "far": "highpass=f=220,lowpass=f=4500,aecho=0.86:0.85:68:0.13,volume=-3dB,",
    "muffled": "highpass=f=280,lowpass=f=1850,aecho=0.85:0.80:42:0.09,volume=-5dB,",
}


def audio_plan(scene, registry, folder, *, fixture):
    voice = None
    off = scene.get("offscreen_voice", {})
    speaker = scene["speaker"] or off.get("speaker")
    speech = 0.
    beat = scene.get("visual_beat", {})
    word = beat.get("tts_word") if "tts_text" in scene else beat.get("word")
    onset = None
    if speaker:
        voice = folder / "speech.mp3"
        line = scene.get("tts_text", off.get("dialogue", scene["dialogue"]))
        if fixture:
            tone(voice, min(5.0, max(1.0, len(line.split()) / 3.5)), 510)
        else:
            row = registry["voices"][speaker]
            onset = eleven("text-to-speech/" + row["voice_id"], {
                "model_id": registry["model_id"], "text": line,
                "voice_settings": {**row["voice_settings"], **scene.get("voice_override", {})}}, voice, word=word)
        clean = folder / "speech_clean.wav"
        seconds(voice)  # Decode and measure original MP3 before any video submission.
        length, lead = trim_speech(voice, clean, measure_lead=bool(word))
        speech = off.get("at_sec", 0) + length
        if word:
            if fixture:
                # Synthetic tones have no provider timestamps.
                onset = word_start(line, word, {"characters": list(line),
                    "character_start_times_seconds": [lead + (length-OPENING_LEAD)*i/len(line)
                                                       for i in range(len(line))]})
            require(onset >= lead or line.startswith(word), "Word time precedes the cleaned line")
            onset = OPENING_LEAD + max(0., onset - lead)
        voice = clean
        if off.get("distance", "normal") != "normal":
            speech += .09  # keep the echo inside the protected vocal window

    resolve_beat(scene, speech, onset)
    if speech:
        fx_windows(scene, schedule(scene, speech))
    cues = list(scene.get("sfx_events", []))
    if scene["sfx_prompt"]:
        cues.insert(0, dict(at_sec=scene["sfx_timing"],
                            sfx_prompt=scene["sfx_prompt"]))
    if scene.get("bgm_freeze_drop"):
        cues.append(scene["bgm_freeze_drop"])
    effects, end = [], 0.
    for j, cue in enumerate(cues):
        effect = folder / (f"effect_{j}.mp3" if j else "effect.mp3")
        if fixture:
            tone(effect, .5, 1030 + j * 130)
        else:
            eleven("sound-generation", {"text": cue["sfx_prompt"], "duration_seconds": 0.5,
                                        "model_id": "eleven_text_to_sound_v2"}, effect)
        length = seconds(effect)
        require(length <= .65, "Unexpected SFX duration")
        drop = cue.get("duration_sec", 0)
        at = cue["at_sec"]
        pace = scene.get("speed", RATES[scene["speed_mode"]]) if visible_speech(scene) else 1.22
        end = max(end, at + max(length, (drop + .12) * pace if drop else 0))
        effects.append((effect, at, drop))
    timing = schedule(scene, speech, cue_end=end)
    if scene["kind"] == "impact":
        hit = round(timing.at * FPS / timing.speed)
        require(max(0, scene["cut_in"]) + 2 <= hit < timing.frames + min(0, scene["cut_out"]) - 2,
                "Split cut hides impact")
    fx_windows(scene, timing)
    prompt = direction(scene, timing)
    script = dict(prompt=prompt, duration=str(timing.duration), aspect_ratio="9:16",
                  resolution="720p", generate_audio=False, codec="H264", bitrate_mode="high")
    pins = scene["pins"]
    save(folder / "plan.json", dict(timing=vars(timing), shot=script, pins=pins,
                                    endpoint=endpoint(scene), lip_sync=lip_endpoint(scene),
                                    prompt_hash=fingerprint([script, pins, endpoint(scene), lip_endpoint(scene)]),
                                    voice_sha256=digest(voice) if voice else None,
                                    effects=[dict(sha256=digest(p), at_sec=a, freeze=d) for p, a, d in effects]))
    return timing, script, voice, effects


def music_bed(m, registry, frames):
    config = m["bgm_config"]
    fallback = ROOT / config.get("fallback", registry["fallback_bgm"])
    require(digest(fallback) == m["asset_pins"][fallback.relative_to(ROOT).as_posix()], "Changed fallback track")
    if config["source"] == "repository":
        event("pinned repository music selected")
        return fallback
    body = dict(prompt=config.get("bgm_prompt", registry["bgm_prompt"]), force_instrumental=True,
                model_id="music_v1", music_length_ms=min(600000, math.ceil(frames * 1000 / FPS)))
    cache = ROOT / ".seedance-music"
    cache.mkdir(exist_ok=True)
    require(not cache.is_symlink(), "Unsafe music cache")
    key = fingerprint(body)
    cached = cache / (key + ".mp3")
    meta = cache / (key + ".json")
    music = BUILD / "music.mp3"
    if progress.repair or progress.data["files"].get("music.mp3", {}).get("status") in ("done", "fallback"):
        # The existing loop can be shorter or longer after a selected line changes.
        # Reuse it with the regular seam crossfade, never buy a replacement.
        row = progress.data["files"]["music.mp3"]
        return music if row["status"] == "done" else fallback
    stage_key = fingerprint(["music", body])
    old = progress.lookup(music, stage_key)
    if old.get("status") in ("done", "fallback"):
        return music if old["status"] == "done" else fallback
    if cached.exists() or meta.exists():
        require(not cached.is_symlink() and read(meta) == {"key": key, "sha256": digest(cached)},
                "Music cache failed integrity checks")
        shutil.copyfile(cached, music)
        seconds(music)
        progress.mark(music, stage_key, "done")
        event("ElevenLabs music cache hit", sha256=digest(music))
    elif eleven("music", body, music, music=True):
        seconds(music)
        shutil.copyfile(music, cached)
        save(meta, {"key": key, "sha256": digest(music)})
    else:
        return fallback
    return music


def verify_shot(path, seconds_needed):
    video = next(s for s in probe(path)["streams"] if s["codec_type"] == "video")
    require(abs(float(video["duration"]) - seconds_needed) <= 1 / FPS + 0.001
            and abs(video["width"] / video["height"] - 9 / 16) < .004
            and min(video["width"], video["height"]) >= 720, "Short or invalid vertical clip")
    ff("-i", path, "-map", "0:v", "-f", "null", "-")


def continuity_frame(source, previous, timing, dest):
    # Select the clean pre-logo, pre-camera source, respecting short edits and L-cuts.
    last = timing.frames + min(0, previous["cut_out"])
    end = min(timing.duration * FPS, round(last * timing.speed))
    ff("-i", source, "-an", "-vf", f"fps={FPS},trim=end_frame={end},select='gte(n,{end-3})'",
       "-fps_mode", "passthrough", "-c:v", "png", "-threads", 1, "-update", 1, dest)
    data = dest.read_bytes()
    require(len(data) <= 30_000_000 and integrity.png_end(data, dest.name) == len(data),
            "Invalid bridge frame")
    return dest


def shot_refs(scene, folder, previous):
    refs = scene["refs"]
    if scene.get("chain_from_prev_last_frame"):
        require(previous is not None, "Missing previous shot for continuity")
        guide = continuity_frame(*previous, folder / "continuity.png")
        # In a pair the guide also carries the same previously pinned village.
        refs = (*refs[:2], guide)
        save(folder / "bridge.json", {"from_scene": previous[1]["scene_id"],
                                      "frame_sha256": digest(guide),
                                      "reference_sha256": [digest(p) for p in refs]})
    require(len(refs) <= 3, "Reference budget exceeded")
    return refs


def generate(scene, plan, folder, uploaded, refs):
    import fal_client

    def upload(path):
        if path not in uploaded:
            uploaded[path] = media_url(fal_client.upload_file(str(path)))
        return uploaded[path]

    t, body, voice, _ = plan
    raw = folder / "seedance.mp4"
    model = endpoint(scene)
    key = fingerprint([model, body, scene["pins"], [digest(p) for p in refs]])
    url = fal_job(model, lambda: dict(body, image_urls=[upload(p) for p in refs]),
                  raw, key, t.duration)
    sync = lip_endpoint(scene)
    if not sync:
        return raw

    def lip_body():
        # The uploaded stem includes the same opening lead used by the final mixer.
        # Silence preserves the trailing video handle without stretching the voice.
        lip = {"video_url": url or upload(raw), "audio_url": upload(voice), "sync_mode": "silence",
               "enable_safety_checker": True}
        if sync == SYNCS[0] and len(scene["cast"]) == 2:
            lip["options"] = {"active_speaker_detection": {"auto_detect": True, "v3": True}}
        return lip

    synced = folder / "synced.mp4"
    fal_job(sync, lip_body, synced, fingerprint([sync, digest(raw), digest(voice), key]), t.duration)
    return synced



def tone(path, duration, frequency):
    ff("-f", "lavfi", "-i", f"sine=f={frequency}:r={HZ}:d={duration}",
       "-af", "afade=t=in:d=0.01", "-ac", 2, path)


def audio_filter(samples):
    return (f"aresample={HZ},aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"apad=whole_len={samples},atrim=end_sample={samples},asetpts=N/SR/TB")


def foreground(folder, plan, confirmed, scene):
    """Retain the exact paced timeline. Only independent ElevenLabs stems enter this mix."""
    t, _, voice, effects = plan
    off = scene.get("offscreen_voice", {})
    stems = [(voice, off.get("at_sec", 0), off.get("volume", 1.0))] if voice else []
    if confirmed:
        stems.extend((path, at, .8) for path, at, _ in effects)
    base = ["-f", "lavfi", "-i", f"anullsrc=r={HZ}:cl=stereo:d={t.duration}"]
    filters = [f"[0:a]{audio_filter(t.samples)}[bed]"]
    labels = "[bed]"
    for j, (path, at, volume) in enumerate(stems, 1):
        base += ["-i", path]
        delay = round(at / t.speed * HZ)
        distance = DISTANCE[off.get("distance", "normal")] if path == voice else ""
        filters.append(f"[{j}:a]aresample={HZ},aformat=channel_layouts=stereo,{distance}"
                       f"apad=pad_dur=0.08,atempo={t.speed:.12f},volume={volume},"
                       f"adelay={delay}S:all=1,{audio_filter(t.samples)}[s{j}]")
        if path != voice and voice:
            # Smooth sample-accurate 0.60 gain throughout speech, including exclamations.
            # Applied after cue delay: only overlapping portions of the effect are ducked.
            begin = (off.get("at_sec", 0) + OPENING_LEAD) / t.speed
            stop = t.speech / t.speed
            gain = (f"0.6+0.4*clip(max(({begin:.7f}-t)/0.04,"
                    f"(t-{stop:.7f})/0.12),0,1)")
            filters[-1] = filters[-1].removesuffix(f"[s{j}]") + f",aeval='val(ch)*({gain})':c=stereo[s{j}]"
        labels += f"[s{j}]"
    filters.append(f"{labels}amix=inputs={len(stems)+1}:normalize=0:duration=first[out]")
    path = folder / "foreground.wav"
    ff(*base, "-filter_complex", ";".join(filters), "-map", "[out]", "-c:a", "pcm_f32le", path)
    require(int(probe(path)["streams"][0]["duration_ts"]) == t.samples, "Scene sample drift")
    return path


def concat(folder, paths, name):
    listing = folder / (name + ".txt")
    listing.write_text("".join("file '" + p.relative_to(folder).as_posix() + "'\n" for p in paths))
    return ["-f", "concat", "-safe", "1", "-i", listing]


LOUDNORM = "loudnorm=I=-14.0:TP=-2.0:LRA=7"
AAC_PEAK_MAX = -1.5


def loudness(path):
    data = ff("-i", path, "-vn", "-af", LOUDNORM + ":print_format=json",
              "-f", "null", "-", report=True).stderr.decode()
    result = json.loads(data[data.rindex("{"):data.rindex("}")+1])
    require(all(math.isfinite(float(result[k])) for k in
                ("input_i", "input_lra", "input_tp", "input_thresh", "target_offset")),
            "Silent or nonfinite audio master")
    return result


def decoded_aac(path, frames):
    stream = next(s for s in probe(path)["streams"] if s["codec_type"] == "audio")
    require(stream["codec_name"] == "aac" and stream["channels"] == 2
            and int(stream["sample_rate"]) == HZ and abs(float(stream["duration"]) - frames/FPS) <= .002,
            "AAC format or duration mismatch")
    measure = loudness(path)
    integrated, peak = float(measure["input_i"]), float(measure["input_tp"])
    print(f"Decoded AAC {integrated:.2f} LUFS, {peak:.2f} dBTP, {frames} frames", flush=True)
    return {"LUFS": integrated, "dBTP": peak, "frames": frames, "samples": frames*SPF}


def enforce_aac(qa):
    require(-16.5 <= qa["LUFS"] <= -12 and qa["dBTP"] <= AAC_PEAK_MAX,
            "Decoded AAC outside loudness/peak gate")
    return qa


def audio_qa(path, frames):
    return enforce_aac(decoded_aac(path, frames))


def encode_master(mixed, encoded, frames, first):
    """Always encode from the lossless mix, including the one optional correction."""
    norm = (LOUDNORM + ":linear=true:measured_I={input_i}:measured_TP={input_tp}:"
            "measured_LRA={input_lra}:measured_thresh={input_thresh}:offset={target_offset}").format(**first)
    attempts = []
    gain_db, limit = 0.0, 0.794
    for attempt in range(2):
        # Linear loudnorm can retain the input rate. Limit at 4x before returning to
        # 48 kHz and compensate lookahead so the original sample timeline survives.
        filters = [norm, "aresample=192000"]
        if gain_db:
            filters.append(f"volume={gain_db:.6f}dB:precision=double")
        filters.extend([f"alimiter=limit={limit:.9f}:level=false:latency=true",
                        audio_filter(frames * SPF)])
        ff("-i", mixed, "-af", ",".join(filters),
           "-c:a", "aac", "-b:a", "192k", "-ar", HZ, "-ac", 2, encoded)
        qa = decoded_aac(encoded, frames)
        attempts.append(dict(qa, gain_db=gain_db, limiter=limit))
        error = -14.0 - qa["LUFS"]
        if attempt or (abs(error) <= .25 and qa["dBTP"] <= AAC_PEAK_MAX):
            break
        # Correct the measured loudness error before limiting. Lower the ceiling
        # for measured codec overshoot, leaving an extra 0.3 dB on a peak miss.
        gain_db = error
        peak_excess = qa["dBTP"] - AAC_PEAK_MAX
        if peak_excess > 0 or peak_excess + gain_db > 0:
            headroom_db = max(0.0, peak_excess) + 0.3
            limit = max(0.0625, limit * 10 ** (-headroom_db / 20))
        encoded.rename(encoded.with_name("master_initial.m4a"))
    return qa, attempts


def freeze_filter(drops):
    # FFmpeg evaluates aeval per sample. Smooth both edges of the silent interval.
    if not drops:
        return ""
    gains = []
    for start, duration in drops:
        a, b = round(start * HZ), round((start + duration) * HZ)
        gains.append(f"clip(max(({a}-n)/960,(n-{b})/4800),0,1)")
    return ",aeval='val(ch)*" + "*".join(gains) + "':c=stereo"


def swell_filter(speech):
    # Only measured voice windows duck the bed. Foley keeps its own impact dips.
    # 90 ms lookahead and 320 ms release, with no double attenuation on adjacent lines.
    gain = "1"
    for start, stop in speech:
        gain = f"min({gain},clip(max(({start:.7f}-t)/0.09,(t-{stop:.7f})/0.32),0,1))"
    return f"asetnsamples=n=480:p=0,volume='pow(10,(-26+9*({gain}))/20)':eval=frame"


def master_audio(folder, tracks, music, frames, beats, drops=(), speech=()):
    samples = frames * SPF
    length = frames/FPS
    source = seconds(music)
    require(source >= 1, "Invalid music bed")
    repeats = max(1, math.ceil(length / (source - .15)))
    # Seam crossfades affect music alone. Dialogue and picture never overlap or change length.
    inputs = concat(folder, tracks, "stems") + ["-i", music]
    graph = [f"[0:a]{audio_filter(samples)},anull[fg]"]
    bed = "[1:a]"
    if repeats > 1:
        require(repeats <= 32, "Music loop too short")
        graph.append(f"[1:a]asplit={repeats}" + "".join(f"[m{i}]" for i in range(repeats)))
        bed = "[m0]"
        for j in range(1, repeats):
            graph.append(f"{bed}[m{j}]acrossfade=d=0.10:c1=tri:c2=tri[loop{j}]")
            bed = f"[loop{j}]"
    dips = "".join(f",volume='if(between(t,{max(0,b-.2):.6f},{b+.25:.6f}),"
                   f"0.35+0.65*min(1,abs(t-{b:.6f})/0.2),1)':eval=frame" for b in beats)
    graph += [
        f"{bed}{audio_filter(samples)},{swell_filter(speech)}{dips}{freeze_filter(drops)},"
        f"afade=t=in:d=0.08,afade=t=out:st={length-.22:.6f}:d=0.22[music]",
        "[fg][music]amix=inputs=2:normalize=0:duration=first,"
        f"alimiter=limit=0.95:level=false:latency=true,{audio_filter(samples)}[mix]"]
    mixed = folder / "mix.wav"
    ff(*inputs, "-filter_complex", ";".join(graph), "-map", "[mix]", "-c:a", "pcm_f32le", mixed)
    require(int(probe(mixed)["streams"][0]["duration_ts"]) == samples, "Mix length mismatch")
    first = loudness(mixed)
    encoded = folder / "master.m4a"
    qa, attempts = encode_master(mixed, encoded, frames, first)
    save(folder / "audio_qa.json", dict(qa, first_pass=first, aac_attempts=attempts,
                                        bgm_sha256=digest(music), speech_windows=speech,
                                        duck_db=-26, swell_db=-17, dialogue=1.0, sfx=0.8,
                                        dip_times=beats, freeze_drops=drops))
    enforce_aac(qa)
    return encoded


def motion_evidence(path, t):
    """Look for a local motion transient close to the approved hit, never invent a hit."""
    data = ff("-i", path, "-an", "-vf", "fps=24,scale=48:80,format=gray", "-f", "rawvideo",
              "pipe:1").stdout
    size = 48 * 80
    delta = [0.] + [sum(abs(a-b) for a, b in zip(data[i-size:i], data[i:i+size]))/size
                   for i in range(size, len(data)-size+1, size)]
    target = round(t.at * FPS)
    peak = max(delta[max(0, target-2):target+3], default=0.)
    baseline = statistics.median(delta)
    return {"confirmed": peak > max(3., baseline * 1.6), "motion": peak, "baseline": baseline}


def camera_filters(scene, t, hit):
    filters = []
    for start, count, cue in fx_windows(scene, t):
        kind = cue["type"]
        if scene["kind"] == "impact" and not hit and kind in ("impact_shake", "dramatic_zoom"):
            continue
        last = start + count - 1
        if kind == "freeze_frame_beat":
            # Repeat frame F, discard exactly the covered originals, then resume at F+count.
            filters += [f"loop=loop={count-1}:size=1:start={start}",
                        f"select='not(between(n,{start+count},{last+count-1}))'",
                        "settb=1/24", "setpts=N"]
            continue
        gate = f"between(on,{start},{last})"
        phase = f"((on-{start})/{max(1,count-1)})"
        dx = dy = "0"
        if kind == "impact_shake":
            amp = cue["intensity"]
            zoom = f"1+{(amp+2)/320:.7f}*{gate}"
            dx = f"{amp}*{gate}*(1-{phase})*cos(2.7*(on-{start}))"
            dy = f"{amp}*0.6*{gate}*(1-{phase})*sin(1.9*(on-{start}))"
        else:
            # Fast ease-in and a short settle, with the subject centered.
            ramp = "1" if count < 3 else f"max(0,min(1,min(4*{phase},4*(1-{phase}))))"
            zoom = f"1+{cue['target_scale']-1:.7f}*{gate}*{ramp}"
        filters.append(f"zoompan=z='{zoom}':x='(iw-iw/zoom)/2+{dx}':y='(ih-ih/zoom)/2+{dy}':"
                       f"d=1:s=720x1280:fps={FPS}")
    return filters


def picture(source, scene, t, folder, hit):
    n = t.frames
    if visible_speech(scene):
        require(scene["cut_in"] == scene["cut_out"] == 0, "Refusing shifted speech")
    filters = ["setpts=PTS-STARTPTS", "fps=24", "scale=720:1280:flags=lanczos", "setsar=1", "settb=AVTB",
               f"setpts=(PTS-STARTPTS)/{t.speed:.12f}", "fps=24",
               "tpad=stop_mode=clone:stop=3", f"trim=end_frame={n}", "settb=1/24", "setpts=N"]
    if scene["kind"] == "chase":
        sweep = f"n/{n-1}" if scene["runner"] == scene["cast"][1] else f"1-n/{n-1}"
        filters += ["scale=806:1434:flags=lanczos", f"crop=720:1280:'86*({sweep})':77"]
    elif scene["kind"] == "dialogue" or hit:
        if hit:
            f = round(t.at * FPS / t.speed)
            z = f"1+0.07*max(0,1-abs(on-{f})/2.5)"
            custom = any(c["type"] == "impact_shake" for c in scene.get("camera_fx", []))
            shake = "" if custom else f"+if(between(on,{f-1},{f+2}),3*cos(on*3),0)"
        else:
            phase = f"on/{n-1}" if scene["shot"] % 2 else f"1-on/{n-1}"
            z, shake = f"1+0.045*({phase})", ""
        filters.append(f"zoompan=z='{z}':x='iw/2-iw/zoom/2{shake}':y='ih/2-ih/zoom/2':"
                       "d=1:s=720x1280:fps=24")
        if hit:
            filters.append(f"drawbox=c=white@0.3:t=fill:enable='eq(n,{f})'")
    filters += camera_filters(scene, t, hit)
    # J: reveal the incoming picture late. L: leave the outgoing picture early.
    # Trim the hidden frames and extend only the adjacent silent handle. No
    # ripple edit: retained talking frames keep their absolute sample positions.
    start, end = scene["cut_in"], scene["cut_out"]
    if start or end:
        filters += [f"trim=start_frame={max(0,start)}:end_frame={n+min(0,end)}", "setpts=PTS-STARTPTS",
                    f"tpad=start_mode=clone:start={max(0,-start)}:stop_mode=clone:stop={max(0,end)}"]
    n += end - start
    # tpad can inherit the original EOF timestamp after trim. Rebuild PTS
    # from frame indices and forbid muxer-driven frame duplication.
    filters += ["tpad=stop_mode=clone:stop=2", "settb=1/24", "setpts=N", "fps=24"]
    dest = folder / "paced.mp4"
    ff("-i", source, "-map", "0:v:0", "-an", "-vf", ",".join(filters), "-c:v", "libx264",
       "-threads", 4, "-crf", 15, "-preset", "veryfast", "-pix_fmt", "yuv420p",
       "-frames:v", n, "-r", FPS, "-bf", 0, "-video_track_timescale", 24000, dest)
    stream = probe(dest)["streams"][0]
    actual = int(stream["nb_frames"])
    require(stream["avg_frame_rate"] == "24/1", "Paced timestamps drifted")
    require(actual == n, f"Paced video frame count drift ({actual} vs {n})")
    return dest


def master_video(folder, clips, audio, frames, logo, fixture):
    for hd in (False, True):
        width, height, size, x, y = (1080, 1920, 144, 72, 270) if hd else (720, 1280, 96, 48, 180)
        final = folder / ("polish_1080.mp4" if hd else "final.mp4")
        polish = "scale=1080:1920:flags=lanczos,cas=0.35,eq=contrast=1.04:saturation=1.06," if hd else ""
        graph = (f"[0:v]settb=1/24,setpts=N,{polish}setsar=1[pic];"
                 f"[1:v]scale={size}:{size}:force_original_aspect_ratio=decrease,format=rgba[logo];"
                 f"[pic][logo]overlay=x={x}:y={y}:eof_action=repeat:format=auto,format=yuv420p[v]")
        ff(*concat(folder, clips, "shots"), "-i", logo, "-i", audio, "-filter_complex", graph,
           "-map", "[v]", "-map", "2:a:0", "-c:v", "libx264", "-threads", 4,
           "-crf", 17, "-preset", "ultrafast" if fixture else "medium", "-pix_fmt", "yuv420p",
           "-c:a", "copy", "-movflags", "+faststart", "-r", FPS, final)
        video = next(s for s in probe(final)["streams"] if s["codec_type"] == "video")
        require([video["width"], video["height"]] == [width, height] and video["codec_name"] == "h264"
                and video["avg_frame_rate"] == "24/1" and int(video["nb_frames"]) == frames,
                "Final geometry, frame rate or frame count mismatch")
        ff("-i", final, "-f", "null", "-")
        save(final.with_suffix(".qa.json"), dict(audio_qa(final, frames), sha256=digest(final)))


def assemble(m, registry, root, *, fixture=False, audio_only=False, test_logo=None):
    plans = []
    for scene in m["scenes"]:
        folder = root / f"scene_{scene['scene_id']:03d}"
        folder.mkdir(exist_ok=True)
        plans.append((scene, folder, audio_plan(scene, registry, folder, fixture=fixture)))
    total = sum(plan[0].frames for _, _, plan in plans)
    if fixture:
        music = root / "music.wav"
        tone(music, max(3., total / FPS), 212)
    else:
        music = music_bed(m, registry, total)
        if music.parent != root:
            music = Path(shutil.copyfile(music, root / music.name))
    clips, tracks, beats, uploaded = [], [], [], {}
    frame, drops, cuts, speech = 0, [], [], []
    previous = None
    for scene, folder, plan in plans:
        t = plan[0]
        impact = scene["kind"] == "impact"
        confirmed = bool(plan[3])
        if not audio_only:
            refs = shot_refs(scene, folder, previous)
            if fixture:
                source = folder / "bars.mp4"
                ff("-f", "lavfi", "-i", f"smptebars=s=720x1280:r=24:d={t.duration}",
                   "-an", "-c:v", "libx264", "-threads", 2, "-preset", "ultrafast", source)
            else:
                event("starting shot", scene=scene["scene_id"], duration=t.duration)
                source = generate(scene, plan, folder, uploaded, refs)
                if impact:
                    evidence = motion_evidence(source, t)
                    save(folder / "motion.json", evidence)
                    confirmed = evidence["confirmed"]
                    if not confirmed:
                        event("uncertain impact omitted, review required", scene=scene["scene_id"])
            previous = (source, scene, t)
            clips.append(picture(source, scene, t, folder, impact and confirmed))
        if plan[2]:
            voice_at = scene.get("offscreen_voice", {}).get("at_sec", 0)
            speech.append((frame/FPS + voice_at/t.speed, frame/FPS + t.speech/t.speed))
        tracks.append(foreground(folder, plan, confirmed, scene))
        if confirmed:
            for _, at, drop in plan[3]:
                stamp = frame / FPS + round(at / t.speed * HZ) / HZ
                if drop:
                    drops.append((stamp, drop))
                else:
                    beats.append(stamp)
        frame += t.frames
        if scene["cut_out"]:
            cuts.append(dict(audio_frame=frame, picture_frame=frame+scene["cut_out"]))
    save(root / "cuts.json", cuts)
    audio = master_audio(root, tracks, music, total, beats, drops, speech)
    if audio_only:
        preview = root / "audio-preview.mp3"
        ff("-i", audio, "-c:a", "libmp3lame", "-b:a", "192k", preview)
        require(abs(seconds(preview) - total/FPS) < .1, "Preview duration drift")
        measure = loudness(preview)
        require(-16.5 <= float(measure["input_i"]) <= -12 and float(measure["input_tp"]) <= -1,
                "Preview outside loudness/peak gate")
    else:
        master_video(root, clips, audio, total, test_logo or catalog.WATERMARK, fixture)
    return total



def delivery_manifest(m, table):
    import telegram_delivery_v21 as telegram
    cast = sorted({n for scene in m["scenes"] for n in scene["cast"]} |
                  {s["offscreen_voice"]["speaker"] for s in m["scenes"] if s.get("offscreen_voice")})
    # v21 validates the Full HD finish. The separately verified 720p master
    # is the original downloadable artifact. Both versions must pass QA.
    payload = {"reel": 21, "reel_id": m["reel_id"], "cast": cast,
               "final_dimensions": [1080, 1920], "master_dimensions": [720, 1280],
               "telegram_delivery": {"schema_version": 2, "editorial_review": True,
                                     "public_names": {k: table[k]["public_name"] for k in cast},
                                     "titles": dict(zip(telegram.PLATFORMS, m["telegram_titles"]))}}
    require(telegram.minimal_titles(payload) == m["telegram_titles"], "Title order changed")
    return payload


def check_secrets(keys):
    require(all(os.getenv(k, "").strip() for k in keys), "Missing required step credentials")


def telegram_rights():
    check_secrets(DELIVERY_KEYS)
    url = "https://api.telegram.org/bot" + os.environ["TELEGRAM_TOKEN"] + "/"
    chat = os.environ["TELEGRAM_CHAT_ID"]
    me = request("GET", url + "getMe")
    details = request("POST", url + "getChat", payload={"chat_id": chat})
    require(me.get("ok") and details.get("ok"), "Telegram preflight failed")
    chat_type = details["result"]["type"]
    if chat_type != "private":
        status = request("POST", url + "getChatMember",
                         payload={"chat_id": chat, "user_id": me["result"]["id"]})["result"]
        role = status["status"]
        require(role in ("administrator", "creator", "member")
                and (chat_type != "channel" or role == "creator" or status.get("can_post_messages"))
                and (role != "member" or details["result"].get("permissions", {}).get("can_send_messages")),
                "Telegram posting permission missing")


def identity(path):
    return {"mode": os.getenv("RUN_MODE", "dry_run"), "resume": os.getenv("RESUME_RUN_ID", ""),
            "legacy": digest(LEGACY), "repo": os.getenv("GITHUB_REPOSITORY"), "run": os.getenv("GITHUB_RUN_ID"),
            "commit": os.getenv("GITHUB_SHA"), "manifest": digest(path), "registry": digest(REGISTRY),
            "engine": digest(Path(__file__)), "rules": RULES_BLOB, "model": MODEL, "lip_sync": SYNC}


def manual_job(binding):
    require(binding["mode"] in ("audio_preview", "full_paid")
            and binding["repo"] == "sagarahir7755-stack/pentatoon-automation"
            and os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch"
            and os.getenv("GITHUB_REF") == "refs/heads/main"
            and os.getenv("GITHUB_RUN_ATTEMPT") == "1" and os.getenv("REEL_PRO_APPROVED") == "true"
            and binding["run"] and binding["commit"] == command("git", "rev-parse", "HEAD").stdout.decode().strip(),
            "A fresh approved manual job on main is required")


def shot_plan(scenes, binding):
    rows = ["### Offline shot plan", "", "Synthetic timings only. Actual speech is measured before video.",
            "", "|Scene|Tier|Lip sync|Bridge|Camera|Scope|", "|---|---|---|---|---|---|"]
    for s in scenes:
        i = s["scene_id"]
        tier = "fast" if endpoint(s) == MODELS[1] else "standard"
        fx = ", ".join(c["type"] for c in s["camera_fx"]) or "none"
        scope = "repair" if i in binding["repair"] else "reuse" if binding["repair"] else "normal"
        bridge = i-1 if s.get("chain_from_prev_last_frame") else "none"
        sync = lip_endpoint(s) or "skip"
        rows.append(f"|{i}|{tier}|{sync}|{bridge}|{fx}|{scope}|")
    (BUILD / "shot_plan.md").write_text("\n".join(rows) + "\n", encoding="utf-8")


def preflight(m, registry, table, binding, pins_only):
    print(f"Voice coverage {len(table)} distinct configured IDs. Account access checked only in approved runs.")
    workflow = (ROOT / ".github/workflows/pentatoon_seedance_core.yml").read_text(encoding="utf-8")
    expected = set(PROVIDER_KEYS + DELIVERY_KEYS)
    require(set(re.findall(r"secrets\.(\w+)", workflow)) == expected
            and all((key + ": " + "$" + "{{ secrets." + key + " }}") in workflow for key in expected),
            "Manual workflow secret bindings do not match the core")
    if os.environ.get("GITHUB_ACTIONS") == "true":
        require(not any(os.getenv(k) for k in PROVIDER_KEYS + DELIVERY_KEYS),
                "Preflight must run without provider or Telegram credentials")
    print("Provider and delivery secret bindings verified offline")
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        frames = assemble(m, registry, folder, fixture=True, audio_only=pins_only)
        if not pins_only:
            import telegram_delivery_v21 as telegram
            telegram.minimal_mock_check(delivery_manifest(m, table), folder / "final.mp4", folder)
            BUILD.mkdir(parents=True, exist_ok=True)
            shot_plan(m["scenes"], binding)
            save(BUILD / "preflight.json", binding)
            shutil.copyfile(folder / "audio_qa.json", BUILD / "fixture_audio_qa.json")
            shutil.copyfile(folder / "cuts.json", BUILD / "fixture_cuts.json")
    print(f"OFFLINE {'GIT-PINS + AUDIO' if pins_only else 'FULL'} PREFLIGHT PASS, {frames} fixture frames. "
          "No API requests or delivery.")


def run():
    global progress
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--manifest", "--manifest-path", default=TEMPLATE)
    parser.add_argument("--regenerate-scenes", "--regenerate_scenes",
                        default=os.getenv("REGENERATE_SCENES", ""))
    parser.add_argument("--git-pins-only", action="store_true", help="Restricted dry audit only. Cannot approve spend.")
    mode = parser.add_mutually_exclusive_group(required=True)
    for option in ("--dry-run", "--check-delivery", "--approve-paid", "--deliver-artifact"):
        mode.add_argument(option, action="store_true")
    args = parser.parse_args()
    require(not args.git_pins_only or args.dry_run, "Sparse audit cannot authorize production")
    require(re.fullmatch(r"reels/[A-Za-z0-9_-]+\.json", args.manifest), "Use a committed reels/ JSON path")
    for executable in ("ffmpeg", "ffprobe"):
        require(shutil.which(executable), "FFmpeg or ffprobe unavailable")
        command(executable, "-version")
    require(BUILD.resolve() == BUILD and not FINAL.is_symlink(), "Unsafe build directory")
    require(integrity.pins((ROOT / "PRODUCTION_RULES.md").read_bytes())["git_blob"] == RULES_BLOB,
            "Production rules changed. Check the authorized rules pin.")
    path = ROOT / args.manifest
    m, registry = read(path), read(REGISTRY)
    binding = identity(path)
    require(binding["mode"] in ("dry_run", "audio_preview", "full_paid")
            and (not binding["resume"] or re.fullmatch(r"[1-9][0-9]{0,19}", binding["resume"])),
            "Invalid run mode or source run")
    binding["repair"] = repair_scope(args.regenerate_scenes.strip(), binding, m["scenes"])
    preview = binding["mode"] == "audio_preview"
    output = PREVIEW if preview else FINAL
    if not args.dry_run:
        manual_job(binding)
        require(read(BUILD / "preflight.json") == binding, "Missing or stale full offline gate")
        require(command("git", "rev-parse", "HEAD:" + args.manifest).stdout.decode().strip()
                == integrity.pins(path.read_bytes())["git_blob"], "Manifest differs from the committed story")
    entries = inventory(args.git_pins_only)
    table = validate(m, registry, entries)
    if args.dry_run:
        preflight(m, registry, table, binding, args.git_pins_only)
        return
    payload = delivery_manifest(m, table)
    if args.deliver_artifact:
        import telegram_delivery_v21 as telegram
        check_secrets(DELIVERY_KEYS)
        require(output.is_file() and not output.is_symlink()
                and read(BUILD / "verified.json") == dict(binding, final=digest(output)),
                "Unverified or changed final artifact")
        url = telegram.artifact_download_url(os.getenv("FINAL_ARTIFACT_URL"), binding["repo"], binding["run"])
        if preview:
            journal = BUILD / "telegram_delivery.json"
            require(not journal.exists(), "Preview delivery already attempted")
            save(journal, {"status": "attempted_not_confirmed"})
            result = request("POST", "https://api.telegram.org/bot" + os.environ["TELEGRAM_TOKEN"]
                             + "/sendMessage", payload={"chat_id": os.environ["TELEGRAM_CHAT_ID"],
                                                        "text": url, "link_preview_options": {"is_disabled": True}})
            require(result.get("ok") and result["result"]["message_id"], "Preview delivery failed")
            save(journal, {"status": "confirmed", "message_id": result["result"]["message_id"]})
        else:
            polish = BUILD / "polish_1080.mp4"
            require(read(polish.with_suffix(".qa.json"))["sha256"] == digest(polish),
                    "Changed Full HD finish")
            telegram.deliver(payload, FINAL, BUILD, os.environ["TELEGRAM_TOKEN"],
                             os.environ["TELEGRAM_CHAT_ID"], artifact_url=url)
        return
    for scene in m["scenes"]:
        speaker = scene["speaker"] or scene.get("offscreen_voice", {}).get("speaker")
        require(not speaker or valid_voice_id(table[speaker]["voice_id"]),
                "Assign all speaking character voice IDs in config/voices.json before spending")
    if args.check_delivery:
        telegram_rights()
        save(BUILD / "permissions.json", binding)
        return
    require(read(BUILD / "permissions.json") == binding, "Delivery preflight missing")
    check_secrets(("ELEVENLABS_API_KEY",) if preview else PROVIDER_KEYS)
    if not preview:
        import fal_client
        require(callable(fal_client.upload_file), "fal client upload missing")
    progress = Progress(binding, read(path))
    (BUILD / "submitted.lock").touch(exist_ok=False)
    shutil.copyfile(path, BUILD / "manifest.json")
    voice_guard(m, registry, progress)
    frames = assemble(m, registry, BUILD, audio_only=preview)
    save(BUILD / "verified.json", dict(binding, final=digest(output)))
    event("Master and audio QA passed", frames=frames)


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        run()
    except Exception as exc:
        # HTTP errors may include signed URLs and Telegram bot paths. Never print their bodies.
        reason = str(exc) if isinstance(exc, Invalid) else type(exc).__name__
        print("Stopped safely:", reason, file=sys.stderr, flush=True)
        sys.exit(1)

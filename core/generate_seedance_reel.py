"""Manual PentaToon Seedance production. Dry runs never import a provider client.

--dry-run                       full checkout, decode + offline assembly
--dry-run --git-pins-only       sparse audit of Git objects + audio fixture only
--approve-paid                  fresh manual run after the full offline gate
--deliver-artifact              same job, isolated Telegram credentials
"""
from __future__ import annotations

import argparse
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

BUILD = ROOT / "build" / "seedance"
FINAL = BUILD / "final.mp4"
REGISTRY = ROOT / "config/voices.json"
TEMPLATE = "reels/template_seedance_reel.json"
RULES_BLOB = "64251eedc30d50be7fb8892064c14cb8352affce"
MODELS = ("bytedance/seedance-2.0/reference-to-video",
          "bytedance/seedance-2.0/fast/reference-to-video")
SYNCS = ("fal-ai/sync-lipsync/v3", "fal-ai/sync-lipsync/v2/pro")
MODEL = os.getenv("FAL_MODEL_ENDPOINT") or MODELS[0]
SYNC = os.getenv("FAL_LIPSYNC_ENDPOINT") or SYNCS[0]
PROVIDER_KEYS = ("FAL_KEY", "ELEVENLABS_API_KEY")
DELIVERY_KEYS = ("TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID")
FPS, HZ, SPF = 24, 48000, 2000
RATES = {"normal": 1.05, "chase": 1.20}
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
    """Only constant, non-sensitive validation messages are printable."""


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


def slug(value):
    require(isinstance(value, str), "Unknown character")
    key = value.removesuffix(".png")
    require(key in catalog.CHARACTERS and key not in RETIRED, "Retired or unknown character")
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
    for row in entries.values():
        require(re.fullmatch("[0-9a-f]{64}", row["sha256"]) and row["size_bytes"] > 0
                and re.fullmatch("[0-9a-f]{40}", row["git_blob"]), "Invalid asset pin")
        if row["path"].endswith(".png"):
            require(row["size_bytes"] <= 30_000_000, "Image exceeds Seedance input limit")
    if pins_only:
        # Explicitly limited to a sparse, read-restricted audit. Cannot arm production.
        lines = command("git", "ls-tree", "-r", "HEAD", "--", "characters", "backgrounds",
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
        print("44 Git media pins match. Sparse audit only, no binary decode or paid gate.")
    else:
        integrity.check()  # includes catalog, SHA-256, blob, PNG CRC/IEND and full decode
    return entries


def voices(registry):
    table = registry["voices"]
    require(registry["schema_version"] == 1 and registry["model_id"] == "eleven_v3"
            and set(table) == set(catalog.CHARACTERS), "Voice registry must cover active roster")
    public(registry["bgm_prompt"])
    assigned = set()
    for k, row in table.items():
        name = clean_title(row["public_name"])
        require(k != BAD_SLUG or name in ("Rollin", "Rollinwa"), "Only Rollin or Rollinwa")
        vid, settings = row["voice_id"], row["voice_settings"]
        require(vid == "REPLACE_" + name.upper() or re.fullmatch(r"[A-Za-z0-9]{20}", vid),
                "Invalid voice_id or placeholder")
        require(vid not in assigned, "Separate character voice IDs required")
        assigned.add(vid)
        require(set(settings) == {"stability", "similarity_boost", "style"}
                and all(type(v) in (int, float) and 0 <= v <= 1 for v in settings.values())
                and settings["stability"] in (0, 0.5, 1), "Invalid Eleven v3 voice settings")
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


def schedule(scene, speech, effect=0.0):
    """Times in the manifest are in native seconds. Round only at frame/sample boundaries."""
    pace = RATES[scene["speed_mode"]]
    tail = 1.5 if scene.get("singing") else 0.6
    when = scene["sfx_timing"]
    at = speech + 0.08 if when == "post_dialogue" else when
    for duration in range(scene["fallback_duration"], 16):
        frames = round(duration * FPS / pace)
        ratio = duration * FPS / frames
        if speech and (duration - speech) / ratio < tail + 1 / FPS:
            continue
        if at is not None and at + effect + 0.08 > duration:
            continue
        return Timing(duration, frames, ratio, speech, at, effect)
    raise Invalid("Speech, tail or SFX exceed 15 seconds. Split this beat before video.")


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
    used = {fallback}
    axis, previous, background, dialogue_number = {}, None, None, 0
    approved = set(m.get("explicitly_requested_characters", []))
    require(approved <= SPECIAL, "Invalid opt-in roster")
    for i, s in enumerate(scenes, 1):
        require(REQUIRED <= s.keys() and set(s) <= REQUIRED | {"actor", "runner", "singing"}
                and type(s["scene_id"]) is int and s["scene_id"] == i,
                f"Invalid fields or scene sequence at scene {i}")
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
        refs = (catalog.reference_set(*cast, bg) if len(cast) == 2
                else (catalog.character_path(cast[0]), bg))
        used.update(p.relative_to(ROOT).as_posix() for p in refs)
        if len(cast) == 2:
            for j, k in enumerate(cast):
                require(axis.setdefault(k, j) == j, "Screen sides flipped")
        kind = s["kind"]
        require(kind in ("dialogue", "reaction", "walk", "impact", "chase")
                and s["speed_mode"] == ("chase" if kind == "chase" else "normal")
                and not (kind == previous == "chase"), "Invalid staging or consecutive chase")
        previous = kind
        require(type(s["fallback_duration"]) is int and 4 <= s["fallback_duration"] <= 15
                and type(s.get("singing", False)) is bool, "Invalid duration or singing flag")
        prompt = public(s["visual_prompt"])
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
                    or (kind == "dialogue" and when == "post_dialogue"),
                    "Only timed impacts and post-dialogue stings allowed")
        else:
            require(when is None and kind != "impact", "Missing matching SFX and timing")
        s["cast"] = cast
        s["shot"] = dialogue_number
        s["refs"] = refs
        s["pins"] = [entries[p.relative_to(ROOT).as_posix()]["sha256"] for p in refs]
        s["names"] = [table[k]["public_name"] for k in cast]
    for s in scenes:
        s["sides"] = [("LEFT", "RIGHT")[axis[k]] if k in axis else "CENTER" for k in s["cast"]]
    require(m["asset_pins"] == {p: entries[p]["sha256"] for p in used}, "Scene pin mismatch")
    return table


def direction(s, t):
    parts = [
        "Original stylized cinematic 3D cartoon, vertical 9:16, one continuous shot.",
        "Empty background — STRICTLY ZERO extra people, ZERO random villagers, ZERO kids or bystanders in frame.",
        "Only the assigned fictional cast. No doubles, reflections, text, popups, stickers, sparks, "
        "stars, smoke clouds, morphing, swapped faces, outfits or roles. Preserve each reference's "
        "exact anatomy, silhouette, hair, colors, patterns, accessories and full clothing.",
        "Keep 180-degree axis, positions, matched boundary poses and prop ownership. "
        "15% headroom, eyes near upper third, same relative scale. Never address or look into the lens.",
        "Flat dirt plane, firmly planted feet, crisp grounded contact shadows under the characters' boots "
        "on the village dirt ground. Match actual footwear. Natural push-off, subtle dust puffs on "
        "footfalls, sprints and landings. No floating feet.",
        "gentle breeze swaying tree leaves and grass, subtle sunlit dust motes floating in the air",
        "consistent warm afternoon sunlight with subtle rim light along characters' shoulders and hair "
        "separating them cleanly from the background",
    ]
    if s["scene_id"] == 1:
        parts.append("Frame one already mid-action. Immediate hook, no idle opening.")
    for j, (key, name, side) in enumerate(zip(s["cast"], s["names"], s["sides"]), 1):
        lock = CHARACTER_CONTRAST_LOCKS.get(key, "retain distinct facial structure and reference costume")
        parts.append(f"@Image{j} only = {name} on {side}. Identity lock: {lock}.")
    framing = "A, wider centered road" if s["background_crop_mode"] == "A" else "B, tighter tree-side composition"
    parts.append(f"@Image{len(s['refs'])} is the same village environment, Crop {framing}. No axis reversal.")
    parts.append(s["visual_prompt"])
    if s["kind"] in ("dialogue", "reaction", "impact") and len(s["cast"]) == 2:
        parts.append("Characters look directly at each other while talking and reacting; strictly NO "
                     "looking at the camera, NO breaking the fourth wall.")
    elif len(s["cast"]) == 1:
        parts.append("Hold the off-screen partner eyeline three-quarters away from the camera.")
    if s["speaker"]:
        shots = ("Knee-up two-shot on established marks.", "Three-quarter medium close-up "
                 "over the listener's shoulder. Keep the speaker's face clear.",
                 "Waist-up medium close-up.")
        parts.append(shots[(s["shot"]-1) % 3] if len(s["cast"]) == 2 else "Waist-up solo.")
        parts.append("natural eye blinks, expressive eyebrow lifts, and subtle head bobs synced to speech")
        for key, name in zip(s["cast"], s["names"]):
            if key == s["speaker"]:
                parts.append(f"{name} speaks with clear expressive lip-sync. Visibly mouth the line once "
                             f"from 0.0 to {t.speech:.3f}s. Exact line “{s['dialogue']}”. "
                             "Settle into silent reaction for the remaining time, no ad-libs.")
            else:
                parts.append(f"{name} listens silently with mouth firmly closed and reactive eyebrows.")
    else:
        parts.append("Wordless beat. No dialogue or lip movement.")
    if len(s["cast"]) == 1 or s["kind"] == "reaction" or (s["speaker"] and s["shot"] % 3 != 1):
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


def eleven(route, body, path, *, music=False):
    event("ElevenLabs submission", file=path.name, body_hash=fingerprint(body))
    return request("POST", "https://api.elevenlabs.io/v1/" + route + "?output_format=mp3_44100_128",
                   headers={"xi-api-key": os.environ["ELEVENLABS_API_KEY"], "Accept": "audio/mpeg"},
                   payload=body, target=path, music=music)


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


def fal_job(endpoint, body, dest):
    # Use the SDK for uploads, explicit queue transport for single-shot billing.
    auth = {"Authorization": "Key " + os.environ["FAL_KEY"]}
    event("fal submission", file=dest.name, endpoint=endpoint)
    job = request("POST", "https://queue.fal.run/" + endpoint,
                  headers={**auth, "X-Fal-No-Retry": "1", "x-app-fal-disable-fallback": "true"},
                  payload=body)
    rid = job["request_id"]
    require(re.fullmatch(r"[\w-]{1,100}", rid), "Invalid queue response")
    event("fal accepted", request_id=rid, file=dest.name)
    status_url, result_url = queue_url(job["status_url"]), queue_url(job["response_url"])
    deadline = time.monotonic() + 1200
    while time.monotonic() < deadline:
        state = request("GET", status_url, headers=auth)
        require(not state.get("error") and not state.get("error_type"), "Provider stopped generation")
        if state["status"] == "COMPLETED":
            result = request("GET", result_url, headers=auth)
            url = media_url(result["video"]["url"])
            request("GET", url, target=dest)
            event("fal media saved", file=dest.name, sha256=digest(dest))
            return url
        require(state["status"] in ("IN_QUEUE", "IN_PROGRESS"), "Unexpected queue state")
        time.sleep(5)
    raise Invalid("Queue timed out. Inspect saved request ID before any further spending.")


def audio_plan(scene, registry, folder, *, fixture):
    voice = effect = None
    speech = length = 0.
    if scene["speaker"]:
        voice = folder / "speech.mp3"
        if fixture:
            tone(voice, min(5.0, max(1.0, len(scene["dialogue"].split()) / 3.5)), 510)
        else:
            row = registry["voices"][scene["speaker"]]
            eleven("text-to-speech/" + row["voice_id"], {
                "model_id": registry["model_id"], "text": scene["dialogue"],
                "voice_settings": row["voice_settings"]}, voice)
        speech = seconds(voice)
        schedule(scene, speech)
    if scene["sfx_prompt"]:
        effect = folder / "effect.mp3"
        if fixture:
            tone(effect, 0.5, 1030)
        else:
            eleven("sound-generation", {"text": scene["sfx_prompt"], "duration_seconds": 0.5,
                                        "model_id": "eleven_text_to_sound_v2"}, effect)
        length = seconds(effect)
        require(length <= 0.65, "Unexpected SFX duration")
    timing = schedule(scene, speech, length)
    prompt = direction(scene, timing)
    script = dict(prompt=prompt, duration=str(timing.duration), aspect_ratio="9:16",
                  resolution="720p", generate_audio=False, codec="H264", bitrate_mode="high")
    pins = scene["pins"]
    save(folder / "plan.json", dict(timing=vars(timing), shot=script, pins=pins,
                                    prompt_hash=fingerprint([script, pins, MODEL, SYNC]),
                                    voice_sha256=digest(voice) if voice else None,
                                    effect_sha256=digest(effect) if effect else None))
    return timing, script, voice, effect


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
    if cached.exists() or meta.exists():
        require(not cached.is_symlink() and read(meta) == {"key": key, "sha256": digest(cached)},
                "Music cache failed integrity checks")
        shutil.copyfile(cached, music)
        seconds(music)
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


def generate(scene, plan, folder, uploaded):
    import fal_client

    def upload(path):
        if path not in uploaded:
            uploaded[path] = media_url(fal_client.upload_file(str(path)))
        return uploaded[path]

    t, body, voice, _ = plan
    refs = [upload(p) for p in scene["refs"]]
    raw = folder / "seedance.mp4"
    url = fal_job(MODEL, dict(body, image_urls=refs), raw)
    verify_shot(raw, t.duration)
    if voice is None:
        return raw
    padded = folder / "sync.wav"
    ff("-i", voice, "-af", f"aresample={HZ},apad=whole_len={t.duration*HZ},atrim=end_sample={t.duration*HZ}",
       "-ac", 1, "-c:a", "pcm_s16le", padded)
    lip = {"video_url": url, "audio_url": upload(padded), "sync_mode": "silence",
           "enable_safety_checker": True}
    if SYNC == SYNCS[0] and len(scene["cast"]) == 2:
        lip["options"] = {"active_speaker_detection": {"auto_detect": True, "v3": True}}
    synced = folder / "synced.mp4"
    fal_job(SYNC, lip, synced)
    verify_shot(synced, t.duration)
    return synced



def tone(path, duration, frequency):
    ff("-f", "lavfi", "-i", f"sine=f={frequency}:r={HZ}:d={duration}",
       "-af", "afade=t=in:d=0.01", "-ac", 2, path)


def audio_filter(samples):
    return (f"aresample={HZ},aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"apad=whole_len={samples},atrim=end_sample={samples},asetpts=N/SR/TB")


def foreground(folder, plan, confirmed):
    """Only the independent ElevenLabs stems are inputs. Native clip sound is never mapped."""
    t, _, voice, effect = plan
    base = ["-i", voice] if voice else ["-f", "lavfi", "-i", f"anullsrc=r={HZ}:cl=stereo:d={t.duration}"]
    voice_filter = (f"[0:a]{audio_filter(t.duration*HZ)},atempo={t.speed:.12f},"
                    f"{audio_filter(t.samples)},volume=1.0[voice]")
    output = "[voice]"
    filters = [voice_filter]
    if confirmed and effect:
        base += ["-i", effect]
        delay = round(t.at / t.speed * HZ)
        filters.append(f"[1:a]aresample={HZ},aformat=channel_layouts=stereo,"
                       f"apad=pad_dur=0.05,atempo={t.speed:.12f},volume=0.8,"
                       f"adelay={delay}S:all=1,{audio_filter(t.samples)}[fx]")
        filters.append("[voice][fx]amix=inputs=2:normalize=0:duration=first[out]")
        output = "[out]"
    path = folder / "foreground.wav"
    ff(*base, "-filter_complex", ";".join(filters), "-map", output, "-c:a", "pcm_f32le", path)
    require(int(probe(path)["streams"][0]["duration_ts"]) == t.samples, "Scene sample drift")
    return path


def concat(folder, paths, name):
    listing = folder / (name + ".txt")
    listing.write_text("".join("file '" + p.relative_to(folder).as_posix() + "'\n" for p in paths))
    return ["-f", "concat", "-safe", "1", "-i", listing]


def loudness(path):
    data = ff("-i", path, "-vn", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json",
              "-f", "null", "-", report=True).stderr.decode()
    result = json.loads(data[data.rindex("{"):data.rindex("}")+1])
    require(all(math.isfinite(float(result[k])) for k in
                ("input_i", "input_lra", "input_tp", "input_thresh", "target_offset")),
            "Silent or nonfinite audio master")
    return result


def audio_qa(path, frames):
    stream = next(s for s in probe(path)["streams"] if s["codec_type"] == "audio")
    require(stream["codec_name"] == "aac" and stream["channels"] == 2
            and int(stream["sample_rate"]) == HZ and abs(float(stream["duration"]) - frames/FPS) <= .002,
            "AAC format or duration mismatch")
    measure = loudness(path)
    integrated, peak = float(measure["input_i"]), float(measure["input_tp"])
    print(f"Decoded AAC {integrated:.2f} LUFS, {peak:.2f} dBTP, {frames} frames", flush=True)
    require(-16.5 <= integrated <= -12 and peak <= -1.5, "Decoded AAC outside loudness/peak gate")
    return {"LUFS": integrated, "dBTP": peak, "frames": frames, "samples": frames*SPF}


def master_audio(folder, tracks, music, frames, beats):
    samples = frames * SPF
    length = frames/FPS
    source = seconds(music)
    require(source >= 1, "Invalid music bed")
    repeats = max(1, math.ceil(length / (source - .15)))
    # Seam crossfades affect music alone. Dialogue and picture never overlap or change length.
    inputs = concat(folder, tracks, "stems") + ["-i", music]
    graph = [f"[0:a]{audio_filter(samples)},asplit=2[fg][key]"]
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
        f"{bed}{audio_filter(samples)},volume=-25dB{dips},"
        f"afade=t=in:d=0.08,afade=t=out:st={length-.22:.6f}:d=0.22[music]",
        "[music][key]sidechaincompress=threshold=0.022:ratio=6:attack=12:release=240[duck]",
        "[fg][duck]amix=inputs=2:normalize=0:duration=first,"
        f"alimiter=limit=0.95:level=false:latency=true,{audio_filter(samples)}[mix]"]
    mixed = folder / "mix.wav"
    ff(*inputs, "-filter_complex", ";".join(graph), "-map", "[mix]", "-c:a", "pcm_f32le", mixed)
    require(int(probe(mixed)["streams"][0]["duration_ts"]) == samples, "Mix length mismatch")
    first = loudness(mixed)
    norm = ("loudnorm=I=-14:TP=-1.5:LRA=11:linear=true:"
            "measured_I={input_i}:measured_TP={input_tp}:measured_LRA={input_lra}:"
            "measured_thresh={input_thresh}:offset={target_offset}").format(**first)
    encoded = folder / "master.m4a"
    ff("-i", mixed, "-af", norm + "," + audio_filter(samples),
       "-c:a", "aac", "-b:a", "192k", "-ar", HZ, "-ac", 2, encoded)
    qa = audio_qa(encoded, frames)
    save(folder / "audio_qa.json", dict(qa, first_pass=first, bgm_sha256=digest(music),
                                        gain_db=-25, dialogue=1.0, sfx=0.8, dip_times=beats))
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


def picture(source, scene, t, folder, hit):
    n = t.frames
    filters = ["fps=24", "scale=720:1280:flags=lanczos", "setsar=1", "settb=AVTB",
               f"setpts=(PTS-STARTPTS)*{n}/{t.duration*FPS}", "fps=24",
               "tpad=stop_mode=clone:stop=1", f"trim=end_frame={n}"]
    if scene["kind"] == "chase":
        sweep = f"n/{n-1}" if scene["runner"] == scene["cast"][1] else f"1-n/{n-1}"
        filters += ["scale=806:1434:flags=lanczos", f"crop=720:1280:'86*({sweep})':77"]
    elif scene["kind"] == "dialogue" or hit:
        if hit:
            f = round(t.at * FPS / t.speed)
            z = f"1+0.07*max(0,1-abs(on-{f})/2.5)"
            shake = f"+if(between(on,{f-1},{f+2}),3*cos(on*3),0)"
        else:
            phase = f"on/{n-1}" if scene["shot"] % 2 else f"1-on/{n-1}"
            z, shake = f"1+0.045*({phase})", ""
        filters.append(f"zoompan=z='{z}':x='iw/2-iw/zoom/2{shake}':y='ih/2-ih/zoom/2':"
                       "d=1:s=720x1280:fps=24")
        if hit:
            filters.append(f"drawbox=c=white@0.3:t=fill:enable='eq(n,{f})'")
    dest = folder / "paced.mp4"
    ff("-i", source, "-map", "0:v:0", "-an", "-vf", ",".join(filters), "-c:v", "libx264",
       "-threads", 4, "-crf", 15, "-preset", "veryfast", "-pix_fmt", "yuv420p",
       "-video_track_timescale", 24000, dest)
    require(int(probe(dest)["streams"][0]["nb_frames"]) == n, "Paced video frame count drift")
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
        folder.mkdir()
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
    frame = 0
    for scene, folder, plan in plans:
        t = plan[0]
        impact = scene["kind"] == "impact"
        confirmed = t.at is not None
        if not audio_only:
            if fixture:
                source = folder / "bars.mp4"
                ff("-f", "lavfi", "-i", f"smptebars=s=720x1280:r=24:d={t.duration}",
                   "-an", "-c:v", "libx264", "-threads", 2, "-preset", "ultrafast", source)
            else:
                event("starting shot", scene=scene["scene_id"], duration=t.duration)
                source = generate(scene, plan, folder, uploaded)
                if impact:
                    evidence = motion_evidence(source, t)
                    save(folder / "motion.json", evidence)
                    confirmed = evidence["confirmed"]
                    if not confirmed:
                        event("uncertain impact omitted, review required", scene=scene["scene_id"])
            clips.append(picture(source, scene, t, folder, impact and confirmed))
        tracks.append(foreground(folder, plan, confirmed))
        if confirmed:
            beats.append(frame/FPS + t.at/t.speed)
        frame += t.frames
    audio = master_audio(root, tracks, music, total, beats)
    if not audio_only:
        master_video(root, clips, audio, total, test_logo or catalog.WATERMARK, fixture)
    return total



def delivery_manifest(m, table):
    import telegram_delivery_v21 as telegram
    cast = sorted({n for scene in m["scenes"] for n in scene["cast"]})
    # v21 dispatches on an integer version floor. Identity is bound to reel_id in the receipt.
    payload = {"reel": 21, "reel_id": m["reel_id"], "cast": cast,
               "final_dimensions": [720, 1280],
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
    return {"repo": os.getenv("GITHUB_REPOSITORY"), "run": os.getenv("GITHUB_RUN_ID"),
            "commit": os.getenv("GITHUB_SHA"), "manifest": digest(path), "registry": digest(REGISTRY),
            "engine": digest(Path(__file__)), "rules": RULES_BLOB, "model": MODEL, "lip_sync": SYNC}


def manual_job(binding):
    require(binding["repo"] == "sagarahir7755-stack/pentatoon-automation"
            and os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch"
            and os.getenv("GITHUB_REF") == "refs/heads/main"
            and os.getenv("GITHUB_RUN_ATTEMPT") == "1" and os.getenv("REEL_PRO_APPROVED") == "true"
            and binding["run"] and binding["commit"] == command("git", "rev-parse", "HEAD").stdout.decode().strip(),
            "A fresh approved manual job on main is required")


def preflight(m, registry, table, binding, pins_only):
    count = sum(row["voice_id"].startswith("REPLACE_") for row in table.values())
    print(f"Voice coverage {len(table)}, placeholders {count}. Paid speakers require assigned IDs.")
    workflow = (ROOT / ".github/workflows/pentatoon_seedance_core.yml").read_text(encoding="utf-8")
    expected = set(PROVIDER_KEYS + DELIVERY_KEYS)
    require(set(re.findall(r"secrets\.(\w+)", workflow)) == expected
            and all((key + ": " + "$" + "{{ secrets." + key + " }}") in workflow for key in expected),
            "Manual workflow secret bindings do not match the core")
    if os.environ.get("GITHUB_ACTIONS") == "true":
        require(not any(os.getenv(k) for k in PROVIDER_KEYS + DELIVERY_KEYS),
                "Preflight must run without provider or Telegram credentials")
    print("Secret contract: " + ", ".join(PROVIDER_KEYS + DELIVERY_KEYS) + " (presence checked at gated steps)")
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        frames = assemble(m, registry, folder, fixture=True, audio_only=pins_only)
        if not pins_only:
            import telegram_delivery_v21 as telegram
            telegram.minimal_mock_check(delivery_manifest(m, table), folder / "final.mp4", folder)
            BUILD.mkdir(parents=True, exist_ok=True)
            save(BUILD / "preflight.json", binding)
            shutil.copyfile(folder / "audio_qa.json", BUILD / "fixture_audio_qa.json")
    print(f"OFFLINE {'GIT-PINS + AUDIO' if pins_only else 'FULL'} PREFLIGHT PASS, {frames} fixture frames. "
          "No API requests or delivery.")


def run():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--manifest", "--manifest-path", default=TEMPLATE)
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
        require(FINAL.is_file() and read(BUILD / "verified.json") == dict(binding, final=digest(FINAL)),
                "Unverified or changed final artifact")
        telegram.deliver(payload, FINAL, BUILD, os.environ["TELEGRAM_TOKEN"],
                         os.environ["TELEGRAM_CHAT_ID"], artifact_url=os.getenv("FINAL_ARTIFACT_URL"))
        return
    for scene in m["scenes"]:
        speaker = scene["speaker"]
        require(not speaker or not table[speaker]["voice_id"].startswith("REPLACE_"),
                "Assign all speaking character voice IDs in config/voices.json before spending")
    if args.check_delivery:
        telegram_rights()
        save(BUILD / "permissions.json", binding)
        return
    require(read(BUILD / "permissions.json") == binding, "Delivery preflight missing")
    check_secrets(PROVIDER_KEYS)
    import fal_client
    require(callable(fal_client.upload_file), "fal client upload missing")
    (BUILD / "submitted.lock").touch(exist_ok=False)
    shutil.copyfile(path, BUILD / "manifest.json")
    frames = assemble(m, registry, BUILD)
    save(BUILD / "verified.json", dict(binding, final=digest(FINAL)))
    event("Final MP4 and audio QA passed", frames=frames)


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        run()
    except Exception as exc:
        # HTTP errors may include signed URLs and Telegram bot paths. Never print their bodies.
        reason = str(exc) if isinstance(exc, Invalid) else type(exc).__name__
        print("Stopped safely:", reason, file=sys.stderr, flush=True)
        sys.exit(1)

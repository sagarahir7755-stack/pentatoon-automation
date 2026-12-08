"""Pentatoon Test Reel #1. Approved Omni 1.2 Flash pipeline; manual paid dispatch only."""
import argparse
import base64
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import wave
from pathlib import Path
from urllib.parse import urlparse

import requests
from asset_catalog import (CHARACTERS, BACKGROUNDS, WATERMARK, choose_background, reference_set, validate_catalog)

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output"
MODEL = "gemini-omni-1.2-flash"
BASE = "https://generativelanguage.googleapis.com/v1beta"
ASSETS = list(reference_set("romanbhau", "pentabro", choose_background(filename="village_bg.png")))
CAPTION = "Pentatoon Test Reel #1 - Ready for Review"
MAX_IMAGE_REFERENCES = 3
DEFAULT_CLIP_SECONDS = 10
LEGACY_CLIP_SECONDS = 8
SCENE_COUNT = 3
FPS = 24
DEFAULT_REEL_SECONDS = DEFAULT_CLIP_SECONDS * SCENE_COUNT

def validate_clip_seconds(seconds):
    if type(seconds) is not int or seconds not in (DEFAULT_CLIP_SECONDS, LEGACY_CLIP_SECONDS):
        raise ValueError("Only 10s production or explicitly selected 8s legacy clips are supported")
    return seconds
EYE_CONTACT_RULE = "Characters look directly at each other while talking and reacting; strictly NO looking at the camera, NO breaking the fourth wall."
CONTINUITY_RULE = "Locked continuous shot: maintain identical camera height, lens, framing, scale, lighting, background and screen positions. At the beginning of each follow-on clip, continue the preceding scene ending pose and action naturally, without teleporting, resetting the pose or introducing a frozen opening. End with natural live motion; no artificial freeze, title, cutaway or camera movement. Match the planned boundary poses exactly."
PRODUCTION_LOCK = """EYE-CONTACT LOCK: Both characters face each other and maintain direct eye contact from 0.0s to 8.0s — NEVER look into the camera or break the fourth wall, even briefly. Keep natural 45-degree conversational poses, with the silent character reacting to the speaking character. COSTUME LOCK: Every character must wear their complete reference outfit from the first frame (0.0s) to the final frame (8.0s). Preserve every garment, mask, color, pattern and coverage; never remove, replace or temporarily lose costume pieces. Pentabro must retain his complete black, white and red patterned wrestling singlet/bodysuit covering his chest and torso. All characters are fictional original cartoon characters; no real-person names, likenesses, trademarks, or impersonation. Only approved fictional names in the story and dialogue. Respect the original approved cartoon PNG references; do not use generated video frames as references."""
COMMON = """One uninterrupted medium two-shot, vertical 9:16, exactly eight seconds. Vibrant polished stylized 3D animated family comedy. First reference: Romanbhau, always LEFT. Second: Pentabro, always RIGHT. Third: the original sunny Indian village dirt road, the same reference in all three scenes. Preserve its exact layout, colors and lighting. Preserve faces, mask, outfits, proportions, scale, camera and positions. No new characters, logos, text, cuts, or narration. Natural expressive body language. Romanbhau has a deep heavy dramatic bossy Hindi-Bhojpuri male voice. Pentabro has a lighter sharp energetic cheeky tapori Hindi-Bhojpuri male voice. Use the exact quoted words, fluent quick natural delivery, never omit or add words. Only the named active speaker moves lips in sync; the other keeps mouth closed and reacts silently. No overlapping speech. Clean dialogue, quiet ambient village sound, no music (original comedy stinger will be mixed in post). Finish all dialogue within this eight-second shot."""
SCENES = [
    """Scene 1: Both characters MUST face each other at a 45-degree angle and maintain direct eye contact with each other throughout the entire 8 seconds. NEVER look into the camera or break the fourth wall. Romanbhau (left) turns his head and body toward Pentabro (right), talking directly to Pentabro with bossy attitude while Pentabro (right) looks back at Romanbhau with a cheeky smirk. Romanbhau puffs chest and raises one index finger high with boss attitude. Pentabro silently listens, raised eyebrow and closed-mouth cheeky smirk. ONLY Romanbhau says: "Ae Pentabro! Wo Kodibhai aur Cenabhai toh bas hawa hain, ee poora gaon ke asli Chief hum hain! Chup-chaap izzat da, bujhla?" Finish the line before the cut.""",
    """Scene 2: Pentabro puts one hand on his hip, leans toward Romanbhau, gestures mockingly. Romanbhau silent, closed mouth, proud expression becomes shocked and embarrassed. ONLY Pentabro says: "Arre hat re Chief-wa! Kal raat ke hi toh tu sabse chhup ke chacha ke tapri pe das rupaiya ke chai udhaar maangat rahla!" Finish the punchline before the cut; shocked reaction at the end with room for a subtle comedy stinger.""",
    """Scene 3: COSTUME LOCK: From the very first frame (0.0s) to the final frame (8.0s), Pentabro (right) MUST wear his complete black, white, and red patterned wrestling singlet/bodysuit fully covering his chest and torso — NEVER bare-chested or shirtless at any moment. Both characters face and look at each other (never stare into the camera) as Romanbhau shushes Pentabro and Pentabro laughs. At 0–3s, Romanbhau panics, looks nervously at Pentabro, raises a finger to shush; Pentabro silently smirks, mouth closed. ONLY Romanbhau says in a hushed panicked voice: "Ae... chup! Dheere bol re, sab sun lega!" At 3–8s Romanbhau freezes embarrassed, mouth completely closed; ONLY Pentabro points at him, leans back and laughs loudly: "He he he he he! Bada aaya Chief-wa! He he he he!" Do not overlap voices; finish laughing at the end. Leave room for a subtle comedy stinger during the final laugh."""
]

BOUNDARY_POSES = (
    "End pose for the next clip: Romanbhau left, chest proud, raised index finger; Pentabro right, listening with a closed-mouth smirk. Both face one another.",
    "Opening pose: Romanbhau left, proud with raised index finger; Pentabro right, listening with a closed-mouth smirk. Then Pentabro begins the roast. End pose: Pentabro has one hand on his hip, Romanbhau looks shocked and embarrassed; both still face one another.",
    "Opening pose: Pentabro right has one hand on his hip, Romanbhau left looks shocked and embarrassed. Then Romanbhau begins shushing. Keep both facing one another."
)

def log(message):
    print(message, flush=True)

def run(*args):
    command = [str(a) for a in args]
    if command[0] == "ffmpeg":
        if "-nostdin" not in command:
            command.insert(1, "-nostdin")
        if "-y" not in command:
            command.insert(1, "-y")
    log(f"Starting local command: {command[0]} -> {Path(command[-1]).name}")
    try:
        subprocess.run(command, check=True, timeout=180)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"Local command timed out after 180 seconds: {Path(command[-1]).name}") from None
    log(f"Finished local command: {Path(command[-1]).name}")

def inspect(path):
    return json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)], timeout=30))

def validate(path, duration):
    info = inspect(path)
    video = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    audio = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    length = float(info["format"]["duration"])
    if not video or not audio or abs(video["width"] / video["height"] - 9/16) > .015 or abs(length-duration) > .25:
        raise RuntimeError(f"{path.name}: expected portrait {duration}s with audio; got duration {length:.3f}s")
    log(f"Validated {path.name}: {video['width']}x{video['height']}, {length:.3f}s, audio present")

def preflight():
    validate_catalog()
    logo = next((s for s in inspect(WATERMARK)["streams"] if s["codec_type"] == "video"), None)
    if not logo or logo.get("codec_name") != "png":
        raise RuntimeError("Watermark must be a readable PNG")
    log("Watermark asset validated: assets/logo.png")
    for cmd in ("ffmpeg", "ffprobe"):
        if not shutil.which(cmd):
            raise RuntimeError(f"Missing {cmd}")
    for p in ASSETS:
        with p.open("rb") as f:
            if f.read(8) != b"\x89PNG\r\n\x1a\n":
                raise RuntimeError(f"Invalid PNG: {p.name}")
        info = inspect(p)
        if not any(s["codec_type"] == "video" for s in info["streams"]):
            raise RuntimeError(f"Invalid image: {p.name}")
        log(f"Asset OK: {p.relative_to(ROOT)}")
    if len(SCENES) != 3:
        raise RuntimeError("Exactly three scenes required")

def secret(name):
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing repository secret: {name}")
    return value

def redact_api_error(text):
    # Retain provider diagnostics, never expose credentials or signed query strings.
    for name in ('GEMINI_API_KEY', 'TELEGRAM_TOKEN', 'TELEGRAM_CHAT_ID', 'GITHUB_TOKEN'):
        value = os.getenv(name, '').strip()
        if value:
            text = text.replace(value, '[REDACTED]')
    text = re.sub(r'AIza[A-Za-z0-9_-]{20,}', '[REDACTED_API_KEY]', text)
    text = re.sub(r'\b\d{5,}:[A-Za-z0-9_-]{20,}\b', '[REDACTED_BOT_TOKEN]', text)
    text = re.sub(r'(https?://[^\s"<>?]+)\?[^\s"<>]+', r'\1?[REDACTED_QUERY]', text)
    text = re.sub(r'(?i)(bearer\s+)[A-Za-z0-9._~+/-]+', r'\1[REDACTED]', text)
    return text


def checked(response, stage):
    if not 200 <= response.status_code < 300:
        body = redact_api_error(response.text or '(empty response body)')
        # Prefix each line to avoid interpreting provider text as workflow commands.
        for line in body.splitlines():
            log(f'API error response | {line}')
        raise RuntimeError(f'{stage}: HTTP {response.status_code}; see API error response above')
    return response


def reference_paths(number):
    if number not in (1, 2, 3):
        raise RuntimeError('Unknown scene number')
    refs = list(ASSETS)
    if len(refs) != MAX_IMAGE_REFERENCES or len(set(refs)) != len(refs):
        raise RuntimeError("Test reel requires three distinct approved PNG references")
    approved = {ROOT / "characters/romanbhau.png", ROOT / "characters/pentabro.png",
                ROOT / "backgrounds/village_bg.png"}
    for ref in refs:
        if ref not in approved or ref.suffix.lower() != ".png" or ref.is_symlink():
            raise RuntimeError("Only original approved cartoon/background PNGs may be used")
        with ref.open("rb") as source:
            if source.read(8) != b"\x89PNG\r\n\x1a\n":
                raise RuntimeError(f"Invalid PNG reference: {ref.name}")
    return refs


def image_part(path):
    return {"type":"image", "mime_type":"image/png", "data":base64.b64encode(path.read_bytes()).decode("ascii")}

def video_output(data):
    for step in reversed(data.get("steps", [])):
        if step.get("type") == "model_output":
            for part in step.get("content", []):
                if part.get("type") == "video":
                    return part
    return data.get("output_video") or {}

def build_scene_prompt(number):
    if number not in (1, 2, 3):
        raise RuntimeError("Unknown scene number")
    return "\n".join((COMMON, PRODUCTION_LOCK, EYE_CONTACT_RULE, CONTINUITY_RULE,
                      BOUNDARY_POSES[number-1], SCENES[number-1]))


def generation_body(refs, prompt, *, clip_seconds=DEFAULT_CLIP_SECONDS, reference_strategy=None):
    validate_clip_seconds(clip_seconds)
    refs = list(refs)
    if len(refs) != 3 or len(set(refs)) != 3 or any(p.is_symlink() or not p.is_file() for p in refs):
        raise RuntimeError("Exactly three distinct readable original PNG references required")
    if reference_strategy == "reel3_static_pair":
        if clip_seconds != DEFAULT_CLIP_SECONDS:
            raise RuntimeError("Reel 3 reference strategy requires 10s")
        from generate_reel_3 import verify_pair_references
        verify_pair_references(refs)
    elif reference_strategy == "reel4_independent_original":
        if clip_seconds != DEFAULT_CLIP_SECONDS:
            raise RuntimeError("Reel 4 original references require 10s")
        from generate_reel_4_original import verify_original_references
        verify_original_references(refs)
    elif reference_strategy is None:
        if any(p not in CHARACTERS.values() for p in refs[:2]) or refs[2] not in BACKGROUNDS:
            raise RuntimeError("References must be two approved characters and one approved background")
    else:
        raise RuntimeError("Unapproved reference strategy")
    if not isinstance(prompt, str) or not prompt.strip():
        raise RuntimeError("Approved scene prompt required")
    return {"model": MODEL, "input": [image_part(p) for p in refs] + [{"type":"text","text":prompt}], "store":True, "background":False,
            "response_format":{"type":"video","duration":f"{clip_seconds}s","aspect_ratio":"9:16","resolution":"720p","delivery":"uri"}}


def generate(session, number, *, refs=None, prompt=None, output_dir=None, clip_seconds=DEFAULT_CLIP_SECONDS, reference_strategy=None):
    validate_clip_seconds(clip_seconds)
    if clip_seconds != LEGACY_CLIP_SECONDS and (refs is None or prompt is None):
        raise RuntimeError("10-second production requires explicit approved story references and prompt")
    refs = reference_paths(number) if refs is None else list(refs)
    output_dir = OUT if output_dir is None else Path(output_dir)
    if number not in (1, 2, 3):
        raise RuntimeError('Unknown scene number')
    if len(refs) != MAX_IMAGE_REFERENCES or len(set(refs)) != len(refs):
        raise RuntimeError('Exactly three distinct original PNG references required')
    if len(refs) > MAX_IMAGE_REFERENCES:
        raise RuntimeError("Maximum three image references permitted")
    prompt = build_scene_prompt(number) if prompt is None else prompt
    if number > 1 and reference_strategy == "reel3_static_pair":
        prompt += "\nContinue the same three-character story from the preceding planned boundary pose, with identical camera, scale, outfits and background. Use the three approved references, never prior video frames."
    elif number > 1:
        prompt += "\nContinue the same fictional cartoon story with the same two character positions, camera framing, scale, background and lighting. Start from the previous scene\'s planned ending pose; no repositioning or reset. Use only the three original reference images."
    log(f"Scene {number}: reference files: {', '.join(p.name for p in refs)}")
    body = generation_body(refs, prompt, clip_seconds=clip_seconds, reference_strategy=reference_strategy)
    log(f"Scene {number}: {len(refs)} image references, {clip_seconds}s, 9:16, 720p")
    log(f"Scene {number}: {MODEL}; submitting one paid generation request; no automatic POST retry")
    res = checked(session.post(BASE+"/interactions", json=body, timeout=(30,900), allow_redirects=False), f"Scene {number} create").json()
    iid = res.get("id")
    if iid:
        (output_dir / f"scene_{number}_interaction_id.txt").write_text(iid+"\n", encoding="utf-8")
        log(f"Scene {number}: interaction {iid}")
    deadline = time.monotonic()+900
    while res.get("status") in ("in_progress","queued","pending","running"):
        if not iid or time.monotonic()>deadline:
            raise RuntimeError(f"Scene {number}: interaction polling timed out")
        time.sleep(10)
        res = checked(session.get(BASE+"/interactions/"+iid,timeout=60), f"Scene {number} poll").json()
    if res.get("status") not in (None,"completed"):
        raise RuntimeError(f"Scene {number}: interaction status {res.get('status')}")
    part = video_output(res)
    path = output_dir / f"scene_{number}_raw.mp4"
    if part.get("data"):
        path.write_bytes(base64.b64decode(part["data"], validate=True))
    elif part.get("uri"):
        uri = part["uri"]
        parsed = urlparse(uri)
        if parsed.scheme and (parsed.scheme != "https" or parsed.hostname != "generativelanguage.googleapis.com"):
            raise RuntimeError("Unexpected output URI host")
        match = re.search(r"(?:^|/)files/([A-Za-z0-9_-]+)", parsed.path)
        if not match:
            raise RuntimeError("Unexpected output file identifier")
        name = match.group(1)
        deadline = time.monotonic()+600
        while True:
            meta = checked(session.get(BASE+"/files/"+name,timeout=60),f"Scene {number} file status").json()
            state = meta.get("state")
            if state == "ACTIVE":
                break
            if state == "FAILED" or time.monotonic()>deadline:
                raise RuntimeError(f"Scene {number}: output file {state}, or timed out")
            time.sleep(5)
        with checked(session.get(BASE+"/files/"+name+":download",params={"alt":"media"},stream=True,timeout=(30,300)),f"Scene {number} download") as response:
            with path.open("wb") as f:
                for chunk in response.iter_content(1024*1024):
                    f.write(chunk)
    else:
        raise RuntimeError(f"Scene {number}: no video output (possibly filtered or unsupported)")
    validate(path,clip_seconds)
    return path


def stinger(path):
    # Original synthesized plucky cartoon notes, no external recordings.
    import struct
    rate = 48000
    notes = [(0,.15,523.25),(.19,.17,659.25),(.39,.22,392),(.69,.27,783.99),(.98,.30,523.25)]
    samples = bytearray()
    for i in range(int(rate*1.4)):
        t = i/rate
        x = 0.0
        for start,length,freq in notes:
            u = t-start
            if 0 <= u < length:
                envelope = min(1,u/.012)*math.exp(-9*u)
                x += .19*envelope*(math.sin(2*math.pi*freq*u)+.2*math.sin(4*math.pi*freq*u))
        samples.extend(struct.pack("<h",int(max(-1,min(1,x))*32767)))
    with wave.open(str(path),"wb") as f:
        f.setparams((1,2,rate,0,"NONE","not compressed"))
        f.writeframes(samples)

def dip_audio(samples, number, rate=48000, channels=2):
    """Two-frame (at 24 fps) gentle audio dip on each side of a cut.
    No overlap, dropped samples, or retiming: dialogue remains in its original slot.
    """
    edge = round(rate * 2 / 24)
    total = len(samples) // channels
    for i in range(edge):
        gain = 0.45 + 0.55 * i / (edge - 1)
        for channel in range(channels):
            if number > 1:
                k = i * channels + channel
                samples[k] = round(samples[k] * gain)
            if number < 3:
                k = (total - 1 - i) * channels + channel
                samples[k] = round(samples[k] * gain)


def sample_frames(path, clip_seconds=DEFAULT_CLIP_SECONDS):
    """Local-only, bounded RGB samples at the output frame rate; never sent to an API."""
    size = 64 * 64 * 3
    raw = subprocess.check_output(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-an",
         "-vf", "fps=24,scale=64:64,format=rgb24", "-t", str(validate_clip_seconds(clip_seconds)+.25),
         "-f", "rawvideo", "-threads", "1", "pipe:1"], timeout=30)
    return [raw[i:i+size] for i in range(0, len(raw)-size+1, size)]


def frame_distance(a, b):
    return sum(abs(x-y) for x, y in zip(a,b)) / len(a)


def silent_head(path, seconds):
    from array import array
    data = subprocess.check_output(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-map", "0:a:0",
         "-vn", "-t", f"{seconds:.6f}", "-ac", "2", "-ar", "48000",
         "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1"], timeout=30)
    samples = array("h")
    samples.frombytes(data)
    if sys.byteorder != "little":
        samples.byteswap()
    return bool(samples) and max(abs(x) for x in samples) <= 250


def continuity_plan(paths, work, clip_seconds=DEFAULT_CLIP_SECONDS):
    """Inspect boundary frames, remove only silent duplicate head frames with real source slack."""
    frame_count = validate_clip_seconds(clip_seconds) * FPS
    offsets, endpoints, report = [], [], {"clip_seconds": clip_seconds, "frames_per_clip": frame_count, "scenes": [], "joins": []}
    for n, path in enumerate(paths, 1):
        frames = sample_frames(path, clip_seconds)
        if not frames:
            raise RuntimeError(f"Scene {n}: no decodable video frames")
        info = inspect(path)
        durations = [float(s.get("duration", info["format"]["duration"]))
                     for s in info["streams"] if s["codec_type"] in ("video", "audio")]
        slack = max(0, min(durations)-clip_seconds)
        head = 0
        # At most two truly duplicate sampled frames; preserve all audible dialogue.
        while head < 2 and head+frame_count < len(frames) and frames[head] == frames[head+1] and (head+1)/24 <= slack+1e-6:
            if not silent_head(path, (head+1)/24):
                break
            head += 1
        offset = head/24
        selected = frames[head:head+frame_count]
        remaining_head = 0
        for i in range(1, len(selected)):
            if selected[i] != selected[i-1]:
                break
            remaining_head += 1
        tail = 0
        for i in range(len(selected)-1, 0, -1):
            if selected[i] != selected[i-1]:
                break
            tail += 1
        # The final normalization drops source surplus beyond the selected clip window.
        # Never remove an in-window tail freeze or audio merely to make a cut appear smoother.
        endpoints.append((selected[0], selected[-1]))
        offsets.append(offset)
        report["scenes"].append({"scene": n, "trim_head_frames": head,
                                 "source_slack_seconds": round(slack,6),
                                 "in_window_duplicate_head_frames": remaining_head,
                                 "in_window_duplicate_tail_frames": tail,
                                 "review_required": bool(remaining_head or tail or len(selected)<frame_count)})
        for label, index in (("first",head),("last",head+len(selected)-1)):
            png = work / f"scene_{n}_{label}_qa.png"
            run("ffmpeg","-nostdin","-y","-hide_banner","-loglevel","error",
                "-i",path,"-an","-vf",f"fps=24,select=eq(n\\,{index})",
                "-frames:v","1","-threads","1",png)
        log(f"Continuity QA scene {n}: trimmed {head} silent duplicate head frames; in-window head/tail duplicates={remaining_head}/{tail}")
    joins=[]
    for i in range(2):
        score = frame_distance(endpoints[i][1],endpoints[i+1][0])
        # A conservative heuristic only; close pixel values do not prove pose continuity.
        matched = score <= 2.0
        joins.append(matched)
        report["joins"].append({"after_scene": i+1,"mean_rgb_difference": round(score,4),
                                "transition": "match_cut" if matched else "approved_short_dip",
                                "review_required": not matched})
        log(f"Continuity QA join {i+1}: RGB difference {score:.2f}; {'match cut' if matched else 'short dip; manual review required'}")
    (work/"continuity_report.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    return offsets, joins


def mix_scene_audio(path, tune, target, number, offset=0, stinger_scenes=(2, 3), clip_seconds=DEFAULT_CLIP_SECONDS):
    """Decode a finite PCM buffer and mix the original stinger in Python."""
    from array import array
    rate, channels, seconds = 48000, 2, validate_clip_seconds(clip_seconds)
    count = rate * channels * seconds
    raw = target.with_suffix('.pcm')
    run('ffmpeg','-nostdin','-y','-hide_banner','-loglevel','error','-ss',f'{offset:.6f}','-i',path,
        '-map','0:a:0','-vn','-t',str(seconds),'-ar',str(rate),'-ac',str(channels),
        '-c:a','pcm_s16le','-f','s16le',raw)
    samples = array('h')
    samples.frombytes(raw.read_bytes()[:count * 2])
    raw.unlink()
    if sys.byteorder != 'little':
        samples.byteswap()
    if len(samples) < count:
        samples.extend(array('h', [0]) * (count - len(samples)))
    if number in stinger_scenes:
        with wave.open(str(tune), 'rb') as f:
            if (f.getframerate(), f.getnchannels(), f.getsampwidth()) != (rate, 1, 2):
                raise RuntimeError('Unexpected stinger PCM format')
            notes = array('h')
            notes.frombytes(f.readframes(f.getnframes()))
        if sys.byteorder != 'little':
            notes.byteswap()
        start = int(rate * (seconds - (1.5 if number == 2 else 1.8)))
        for i, value in enumerate(notes):
            offset = (start + i) * channels
            if offset + 1 >= count:
                break
            for channel in range(channels):
                k = offset + channel
                samples[k] = max(-32768, min(32767, samples[k] + round(value * 0.25)))
    dip_audio(samples, number, rate, channels)
    if sys.byteorder != 'little':
        samples.byteswap()
    with wave.open(str(target), 'wb') as f:
        f.setparams((channels, 2, rate, 0, 'NONE', 'not compressed'))
        f.writeframes(samples.tobytes())
    return target


def apply_watermark(source, target, clip_seconds=DEFAULT_CLIP_SECONDS):
    """Overlay the official logo on the final 720x1280 reel, leaving audio untouched."""
    if source == target:
        raise ValueError("Watermark output must differ from its source")
    # Conservative upper-left interior position, away from the top and right UI.
    # 96px maximum logo bounding box; preserve transparency and aspect ratio.
    # Only a finite video stream drives the overlay; no audio filtering or looping.
    graph = "[1:v]format=rgba,scale=96:96:force_original_aspect_ratio=decrease[logo];[0:v][logo]overlay=x=48:y=180:eof_action=repeat:repeatlast=1:shortest=0,format=yuv420p[v]"
    run("ffmpeg", "-nostdin", "-y", "-hide_banner", "-loglevel", "error",
        "-filter_complex_threads", "1", "-i", source, "-i", WATERMARK,
        "-filter_complex", graph, "-map", "[v]", "-map", "0:a:0",
        "-t", str(validate_clip_seconds(clip_seconds)*SCENE_COUNT), "-c:v", "libx264", "-threads", "2", "-preset", "veryfast",
        "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "copy",
        "-movflags", "+faststart", target)
    log("Watermark applied: assets/logo.png, upper-left interior (48,180), max 96px")


def assemble(paths, final, *, stinger_scenes=(2, 3), clip_seconds=DEFAULT_CLIP_SECONDS):
    seconds = validate_clip_seconds(clip_seconds)
    total_seconds = seconds * SCENE_COUNT
    frame_count = seconds * FPS
    if len(paths) != SCENE_COUNT:
        raise RuntimeError('Exactly three scene files required')
    work = final.parent
    tune = work / 'original_stinger.wav'
    stinger(tune)
    normalized, tracks = [], []
    offsets, matched_joins = continuity_plan(paths, work, seconds)
    for n, path in enumerate(paths, 1):
        started = time.monotonic()
        validate(path, seconds)
        track = mix_scene_audio(path, tune, work / f'scene_{n}_audio.wav', n, offsets[n-1], stinger_scenes=stinger_scenes, clip_seconds=seconds)
        target = work / f'scene_{n}.mp4'
        # A four-frame (~0.167s) dip across each join, centered at scene boundaries.
        # Non-overlapping fades preserve the exact configured runtime and all dialogue samples.
        vf = 'scale=720:1280:force_original_aspect_ratio=decrease,pad=720:1280:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=24,tpad=stop_mode=clone:stop_duration=0.25'
        if n > 1 and not matched_joins[n-2]:
            vf += ',fade=t=in:s=0:n=2'
        if n < 3 and not matched_joins[n-1]:
            vf += f',fade=t=out:s={frame_count-3}:n=2'
        log(f'FFmpeg: normalizing scene {n}, finite WAV audio and continuity-aware joins')
        run('ffmpeg','-nostdin','-y','-hide_banner','-loglevel','error',
            '-filter_threads','1','-ss',f'{offsets[n-1]:.6f}','-i',path,'-i',track,'-map','0:v:0','-map','1:a:0',
            '-vf',vf,
            '-t',str(seconds),'-c:v','libx264','-threads','2','-preset','veryfast','-crf','20',
            '-pix_fmt','yuv420p','-c:a','aac','-ar','48000','-ac','2','-b:a','128k',
            '-movflags','+faststart',target)
        validate(target, seconds)
        video_only = work / f'scene_{n}_video.mp4'
        run('ffmpeg','-nostdin','-y','-hide_banner','-loglevel','error',
            '-i',target,'-map','0:v:0','-an','-c:v','copy',video_only)
        log(f'Scene {n} local processing finished in {time.monotonic()-started:.2f}s')
        normalized.append(video_only)
        tracks.append(track)
    manifest = work / 'concat.txt'
    manifest.write_text(''.join(f"file '{p.name}'\nduration {seconds:.3f}\n" for p in normalized), encoding='utf-8')
    audio = work / 'final_audio.wav'
    with wave.open(str(audio), 'wb') as f:
        f.setparams((2, 2, 48000, 0, 'NONE', 'not compressed'))
        for track in tracks:
            with wave.open(str(track), 'rb') as source:
                f.writeframes(source.readframes(source.getnframes()))
    unbranded = work / 'assembled_unbranded.mp4'
    run('ffmpeg','-nostdin','-y','-hide_banner','-loglevel','error',
        '-f','concat','-safe','1','-i',manifest,'-i',audio,'-map','0:v:0','-map','1:a:0',
        '-t',str(total_seconds),'-c:v','copy','-c:a','aac','-ar','48000','-ac','2','-b:a','128k',
        '-movflags','+faststart',unbranded)
    validate(unbranded, total_seconds)
    apply_watermark(unbranded, final, seconds)
    unbranded.unlink()
    validate(final, total_seconds)
    info = inspect(final)
    video = next(s for s in info["streams"] if s["codec_type"]=="video")
    if (video["width"],video["height"]) != (720,1280) or video["r_frame_rate"] != "24/1" or int(video.get("nb_frames",0)) != frame_count * SCENE_COUNT:
        raise RuntimeError("Final geometry/frame count mismatch")
    if abs(float(info['format']['duration']) - total_seconds) > .05:
        raise RuntimeError(f'Final duration deviates from {total_seconds} seconds')
    for stream in info['streams']:
        if stream['codec_type'] in ('video', 'audio') and abs(float(stream['duration']) - total_seconds) > .05:
            raise RuntimeError(f"Final {stream['codec_type']} stream duration deviates from {total_seconds} seconds")

def telegram_preflight(token, chat):
    url = f"https://api.telegram.org/bot{token}"
    me = checked(requests.get(url+"/getMe",timeout=30),"Telegram getMe").json()
    if not me.get("ok"):
        raise RuntimeError("Telegram bot verification failed")
    member = checked(requests.post(url+"/getChatMember",data={"chat_id":chat,"user_id":me["result"]["id"]},timeout=30),"Telegram channel access").json()
    role = member.get("result",{})
    if not member.get("ok") or role.get("status") not in ("creator","administrator") or (role.get("status")=="administrator" and role.get("can_post_messages") is False):
        raise RuntimeError("Telegram bot must be an administrator allowed to post to channel")
    log("Telegram channel posting permission preflight OK")

def send(final, token, chat, *, caption=CAPTION):
    """Deliver the original rendered MP4 as a Telegram file, never as a compressed video message."""
    size = final.stat().st_size
    if size > 49_000_000:
        raise RuntimeError("Final file exceeds conservative Telegram document upload limit; artifact retained")
    with final.open("rb") as f:
        r = checked(requests.post(
            f"https://api.telegram.org/bot{token}/sendDocument",
            data={"chat_id": chat, "caption": caption, "disable_content_type_detection": "true"},
            files={"document": (final.name, f, "video/mp4")},
            timeout=(30, 300), allow_redirects=False), "Telegram sendDocument").json()
    if not r.get("ok"):
        raise RuntimeError("Telegram returned unsuccessful document delivery")
    document = r.get("result", {}).get("document")
    if not document:
        raise RuntimeError("Telegram did not confirm document delivery; check channel before retrying")
    if document.get("file_size") is not None and document["file_size"] != size:
        raise RuntimeError("Telegram document size differs from local MP4; check channel and retained artifact")
    log(f"Telegram delivered as document: message_id={r['result']['message_id']}, bytes={size}")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--mode",choices=("preflight","omni-approved"),default="preflight")
    parser.add_argument("--approve-paid",action="store_true")
    resume = parser.add_mutually_exclusive_group()
    resume.add_argument("--resume-scene1", type=Path, default=None, help="Reuse saved Scene 1")
    resume.add_argument("--resume-scene2", type=Path, default=None, help="Reuse approved Scene 2; regenerate only Scenes 1 and 3")
    args=parser.parse_args()
    preflight()
    OUT.mkdir(exist_ok=True)
    log("Starting LOCAL synthetic preflight only; no Gemini or Telegram requests yet.")
    # Test local FFmpeg assembly before any paid model call.
    for number in (1, 2, 3):
        reference_paths(number)
        prompt = build_scene_prompt(number)
        if PRODUCTION_LOCK not in prompt:
            raise RuntimeError("Production prompt lock missing")
    log("Production reference and prompt locks verified for all three scenes")
    fixture_dir = OUT / "preflight"
    fixture_dir.mkdir(exist_ok=True)
    p = fixture_dir / "fixture.mp4"
    run("ffmpeg","-hide_banner","-loglevel","error","-y","-f","lavfi","-i","color=c=blue:s=720x1280:r=24","-f","lavfi","-i","anullsrc=r=48000:cl=stereo","-t","8","-c:v","libx264","-threads","2","-pix_fmt","yuv420p","-c:a","aac",p)
    assemble([p,p,p],fixture_dir/"preflight_only.mp4",clip_seconds=LEGACY_CLIP_SECONDS)
    if args.mode == "preflight":
        # Preserve the watermarked synthetic preview for inspection in GitHub artifacts.
        shutil.copyfile(fixture_dir / "preflight_only.mp4", OUT / "watermark_preflight.mp4")
        shutil.copyfile(fixture_dir / "continuity_report.json", OUT / "continuity_preflight.json")
    shutil.rmtree(fixture_dir)
    log("Local FFmpeg preflight OK. No paid API calls or Telegram delivery yet.")
    if args.mode=="preflight":
        return
    if not args.approve_paid:
        raise RuntimeError("Manual approved paid dispatch required.")
    reused = {}
    for number, source in ((1, args.resume_scene1), (2, args.resume_scene2)):
        if source is not None:
            if not source.is_file():
                raise RuntimeError(f"Resume Scene {number} artifact missing; refusing silent paid regeneration")
            validate(source, 8)
            target = OUT / f"scene_{number}_raw.mp4"
            shutil.copyfile(source, target)
            reused[number] = target
            log(f"Resume: validated and restored Scene {number}; no paid Scene {number} generation")
    key,token,chat=(secret(n) for n in ("GEMINI_API_KEY","TELEGRAM_TOKEN","TELEGRAM_CHAT_ID"))
    telegram_preflight(token,chat)
    session=requests.Session()
    # No automatic retries on paid POSTs (or any other Gemini request).
    session.mount("https://", requests.adapters.HTTPAdapter(max_retries=0))
    session.headers.update({"x-goog-api-key":key})
    paths = []
    for n in range(1, 4):
        if n in reused:
            path = reused[n]
            log(f"Scene {n}: using saved raw clip; skipping Gemini generation")
        else:
            path = generate(session, n, clip_seconds=LEGACY_CLIP_SECONDS)
        paths.append(path)
    final=OUT/"test_reel_1.mp4"
    assemble(paths,final,clip_seconds=LEGACY_CLIP_SECONDS)
    send(final,token,chat)
    log("Test reel delivered. Manual visual, dialogue and lip-sync review still required.")

if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        # Requests exceptions can contain the bot token or API URL, suppress them.
        if isinstance(exc,requests.RequestException):
            log(f"FAILED: network/API transport error ({type(exc).__name__}); do not rerun paid jobs blindly.")
        else:
            log(f"FAILED: {type(exc).__name__}: {exc}")
        sys.exit(1)

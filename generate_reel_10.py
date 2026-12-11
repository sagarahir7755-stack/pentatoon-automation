"""Reel 10 isolated polish layer. No provider calls at import or validation."""
import array
import hashlib
import json
import math
import sys
import time
import wave
from pathlib import Path

import requests
import generate_reel_10_engine as cin

ROOT = Path(__file__).resolve().parent
MANIFEST = ROOT / "reels/reel_10_cinematic.json"
DURATIONS = [3, 3, 10, 8, 3, 10, 5, 8, 5]
RATE = 48000
base_plan = cin.plan
base_generate = cin.generate
base_assemble = cin.assemble
STORY = None

def plan(path):
    global STORY
    cin.require(Path(path).resolve() == MANIFEST, "Reel 10 manifest only")
    m, plans = base_plan(path)
    cin.require(m["reel"] == 10 and m["revision"] == 1 and
                [p["seconds"] for p in plans] == DURATIONS and
                m["total_seconds"] == 55, "Incorrect Reel 10 timeline")
    cin.require(m["cast"] == ["broklibadsha", "pentabro", "pankwa", "gandurollins"] and
                [s["visible"] for s in m["scenes"]] ==
                [[m["cast"][0]], [m["cast"][1]], m["cast"][:2], m["cast"][:2], [m["cast"][0]], m["cast"][:2], [m["cast"][0]], m["cast"][:2], m["cast"][2:]],
                "Incorrect locked visible cast")
    # Retain the shared runner's strict Git blob pins, and independently verify
    # raw-byte SHA-256 for every unique Reel 10 reference and the watermark.
    paths = {m["watermark"], *(ref["path"] for s in m["scenes"] for ref in s["references"])}
    expected = m["reference_sha256"]
    cin.require(set(expected) == paths, "Reel 10 SHA-256 reference inventory mismatch")
    for name in sorted(paths):
        asset = ROOT / name
        actual = hashlib.sha256(asset.read_bytes()).hexdigest()
        cin.require(actual == expected[name], f"Reel 10 SHA-256 mismatch: {name}")
    cin.log("REEL_10_REFERENCE_SHA256_OK: all original references and logo")
    STORY = m
    return m, plans

def generate(session, number, refs, prompt, output_dir, clip_seconds):
    # Only replay read-only polling/metadata/download GET requests after transient
    # transport or 429/5xx failures. Never replay the billable create POST.
    original_get = session.get
    def get_with_backoff(*args, **kwargs):
        for attempt in range(3):
            try:
                response = original_get(*args, **kwargs)
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
                if attempt == 2:
                    raise RuntimeError("Read-only Google GET transport failed after 3 attempts") from None
                delay = 2 ** (attempt + 1)
            else:
                if response.status_code not in (429, 500, 502, 503, 504) or attempt == 2:
                    return response
                retry_after = response.headers.get("Retry-After", "")
                delay = 2 ** (attempt + 1)
                if retry_after.isdigit():
                    if int(retry_after) > 10:
                        return response
                    delay = max(delay, int(retry_after))
                response.close()
            cin.log(f"Scene {number}: read-only GET transient failure; bounded backoff {delay}s")
            time.sleep(delay)
        raise AssertionError("Unreachable GET retry state")
    session.get = get_with_backoff
    try:
        return base_generate(session, number, refs, prompt, output_dir, clip_seconds)
    finally:
        session.get = original_get

def write_wave(path, samples, frames):
    with wave.open(str(path), "wb") as w:
        w.setparams((2, 2, RATE, frames, "NONE", "not compressed"))
        w.writeframes(samples.tobytes())

def mix_music(native, mixed, bgm, m):
    # Original procedural instrumental: no recordings, samples, copied melodies,
    # external service, or downloaded assets. Deterministic pluck/percussion.
    total = m["total_seconds"]
    frames = total * RATE
    with wave.open(str(native), "rb") as f:
        cin.require((f.getnchannels(), f.getsampwidth(), f.getframerate(), f.getnframes())
                    == (2, 2, RATE, frames), "Native PCM geometry mismatch")
        audio = array.array("h", f.readframes(frames))
    if sys.byteorder != "little":
        audio.byteswap()
    music = array.array("h")
    out = array.array("h")
    intervals = [(s["start"] + d["start"], s["start"] + d["end"])
                 for s in m["scenes"] for d in s["dialogue_turns"]]
    intervals += [(s["start"] + d["start"], s["start"] + d["end"])
                  for s in m["scenes"] for d in s.get("vocal_intervals", [])]
    intervals += [(s["start"] + b["start"], s["start"] + b["end"])
                  for s in m["scenes"] for b in s["beats"] if b["impact"]]
    beat = 60 / 104
    pitches = (196.0, 293.66, 261.63, 220.0, 293.66, 196.0, 246.94, 220.0)
    for i in range(frames):
        t = i / RATE
        k = int(t / beat)
        p = t - k * beat
        # Short, lightly syncopated synthetic pluck with soft hand-drum-like tones.
        envelope = min(1.0, p / 0.012) * math.exp(-p * 13.0)
        freq = pitches[k % len(pitches)]
        pluck = envelope * (math.sin(2 * math.pi * freq * p)
                            + 0.22 * math.sin(4 * math.pi * freq * p))
        drum = min(1.0, p / 0.008) * math.exp(-p * 24.0) * math.sin(2 * math.pi * (110 * p - 30 * p * p))
        duck = 1.0
        for a, b in intervals:
            if a - 0.10 <= t <= b + 0.10:
                distance = max(a - t, t - b, 0.0)
                duck = min(duck, 0.30 + 0.70 * min(1.0, distance / 0.10))
        fade = min(1.0, t / 0.18, max(0.0, (total - t) / 0.28))
        sample = round(800 * (0.72 * pluck + 0.28 * drum) * duck * fade)
        for channel in (0, 1):
            music.append(sample)
            value = round(audio[2*i+channel] * 0.95) + sample
            cin.require(-32768 <= value <= 32767, "Audio clipping")
            out.append(value)
    if sys.byteorder != "little":
        music.byteswap()
        out.byteswap()
    write_wave(bgm, music, frames)
    write_wave(mixed, out, frames)

def assemble(paths, durations, final, logo=cin.WATERMARK):
    cin.require(STORY is not None and list(durations) == DURATIONS, "Missing Reel 10 plan")
    final = Path(final)
    # Refuse materially short raw footage rather than concealing it with frozen
    # frames or silent filler. Keep precise hard editorial cut points.
    for path, seconds in zip(paths, durations):
        info = cin.core.inspect(path)
        for kind in ("video", "audio"):
            stream = next(x for x in info["streams"] if x["codec_type"] == kind)
            duration = float(stream.get("duration", info["format"]["duration"]))
            cin.require(duration >= seconds - 1/24 - 0.005,
                        f"{Path(path).name}: short {kind}; do not pad a missing beat")
    native_video = final.with_name(final.stem + "_native.mp4")
    base_assemble(paths, durations, native_video, logo)
    work = final.parent
    mixed, bgm = work / "mixed_audio.wav", work / "original_bgm.wav"
    mix_music(work / "final_audio.wav", mixed, bgm, STORY)
    cin.ff("-i", native_video, "-i", mixed, "-map", "0:v:0", "-map", "1:a:0",
           "-c:v", "copy", "-c:a", "aac", "-ar", "48000", "-ac", "2",
           "-b:a", "128k", "-t", "55", "-movflags", "+faststart", final)
    cin.exact(final, 55)
    native_video.unlink()
    report = work / "continuity_report.json"
    details = json.loads(report.read_text())
    details.update({"bgm": "Original procedural pluck/percussion, locally synthesized; no third-party material",
                    "ducking": "Timed dialogue, humming, laughter and impact intervals with 100ms ramps, 0.30 gain",
                    "native_audio_gain": 0.95,
                    "editorial_cut_seconds": [3, 6, 16, 24, 27, 37, 42, 50],
                    "trim_policy": "Exact planned shot ends; no blind semantic silence deletion or retiming",
                    "semantic_review": "Required: speech, side lock, foot travel, cut pacing and mix"})
    report.write_text(json.dumps(details, indent=2), encoding="utf-8")

def main():
    cin.plan = plan
    cin.generate = generate
    cin.assemble = assemble
    cin.main()

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        cin.log("FAILED: " + cin.core.redact_api_error(str(e)))
        sys.exit(1)

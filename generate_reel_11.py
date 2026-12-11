"""Reel 11 isolated polish layer. No provider calls at import or validation."""
import array
import hashlib
import json
import math
import sys
import time
import wave
from pathlib import Path

import requests
import generate_reel_11_engine as cin

ROOT = Path(__file__).resolve().parent
MANIFEST = ROOT / "reels/reel_11_cinematic.json"
DURATIONS = [5, 8, 10, 5, 3, 8, 5, 8, 5]
RATE = 48000
base_plan = cin.plan
base_generate = cin.generate
base_assemble = cin.assemble
STORY = None

def plan(path):
    global STORY
    cin.require(Path(path).resolve() == MANIFEST, "Reel 11 manifest only")
    m, plans = base_plan(path)
    cin.require(m["reel"] == 11 and m["revision"] == 1 and
                [p["seconds"] for p in plans] == DURATIONS and
                m["total_seconds"] == 57, "Incorrect Reel 11 timeline")
    cin.require(m["cast"] == ["kenowins", "seminobren", "kodibhai", "pankwa"] and
                [s["visible"] for s in m["scenes"]] ==
                [m["cast"][:2], m["cast"][:2], m["cast"][:2], m["cast"][:2], [m["cast"][1]], m["cast"][:2], [m["cast"][0]], m["cast"][:2], m["cast"][2:]],
                "Incorrect locked visible cast")
    # Retain the shared runner's strict Git blob pins, and independently verify
    # raw-byte SHA-256 for every unique Reel 11 reference and the watermark.
    paths = {m["watermark"], *(ref["path"] for s in m["scenes"] for ref in s["references"])}
    expected = m["reference_sha256"]
    cin.require(set(expected) == paths, "Reel 11 SHA-256 reference inventory mismatch")
    for name in sorted(paths):
        asset = ROOT / name
        actual = hashlib.sha256(asset.read_bytes()).hexdigest()
        cin.require(actual == expected[name], f"Reel 11 SHA-256 mismatch: {name}")
    cin.log("REEL_11_REFERENCE_SHA256_OK: all original references and logo")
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

import reel_11_polish as polish

def assemble(paths, durations, final, logo=cin.WATERMARK):
    cin.require(STORY is not None and list(durations) == DURATIONS, "Missing Reel 11 plan")
    return polish.assemble(cin, STORY, paths, durations, Path(final), logo)

def local_assembly_check(durations):
    return polish.fixture_check(cin, STORY, durations)

def main():
    cin.plan = plan
    cin.generate = generate
    cin.assemble = assemble
    cin.local_assembly_check = local_assembly_check
    cin.main()

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        cin.log("FAILED: " + cin.core.redact_api_error(str(e)))
        sys.exit(1)

"""Offline review of the user-proposed Reel 4 reference pair. Never calls a provider."""
import hashlib
import json
import subprocess
from pathlib import Path
from asset_catalog import ROOT
from generate_reel import load_plan, synthetic_preflight

def git_blob(path):
    data = path.read_bytes()
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()

def main():
    c = json.loads((ROOT / "reels/reel_4_candidate_review.json").read_text(encoding="utf-8"))
    if c["status"] != "offline_reference_review_only" or c["paid_enabled"] is not False:
        raise RuntimeError("Candidate workflow is strictly offline")
    source = ROOT / "reels/reel_4_manifest.json"
    if git_blob(source) != c["source_manifest_git_blob"]:
        raise RuntimeError("Story manifest changed; review candidate against new source")
    m, _, prompts = load_plan(source)
    def renamed(s):
        return s.replace("Ortanwa", "Bhindimortan").replace("Sinabhai", "Goncheena").replace("ortanwa", "bhindimortan").replace("sinabhai", "goncheena")
    expected = [{"number": s["number"], "speaker": renamed(s["speaker"]), "dialogue": renamed(s["dialogue"]), "prompt": renamed(s["prompt"])} for s in m["scenes"]]
    if c["scenes"] != expected or any(s["dialogue"] not in s["prompt"] for s in c["scenes"]):
        raise RuntimeError("Approved renamed dialogue/story mismatch")
    prompts = [renamed(p) for p in prompts]
    if any(s["dialogue"] not in p for s, p in zip(c["scenes"], prompts)):
        raise RuntimeError("Compiled dialogue mismatch")
    logo = ROOT / c["watermark"]
    if logo.is_symlink() or not logo.is_file() or git_blob(logo) != c["watermark_git_blob"]:
        raise RuntimeError("Watermark changed or missing")
    if [r["path"] for r in c["references"]] != ["characters/bhindimortan.png", "characters/goncheena.png", "backgrounds/village_bg4.png"]:
        raise RuntimeError("Unexpected candidate reference paths")
    if [r["role"] for r in c["references"]] != [c["left"], c["right"], "background"]:
        raise RuntimeError("Role mapping mismatch")
    report = []
    for r in c["references"]:
        path = ROOT / r["path"]
        if path.is_symlink() or not path.is_file() or git_blob(path) != r["git_blob"]:
            raise RuntimeError(f"Missing or changed candidate reference: {path.name}")
        metadata = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,codec_name,pix_fmt", "-of", "json", str(path)], timeout=30))["streams"][0]
        if metadata["codec_name"] != "png" or min(metadata["width"], metadata["height"]) <= 0:
            raise RuntimeError(f"Invalid PNG: {path.name}")
        if r["role"] == "background" and abs(metadata["width"] / metadata["height"] - 9/16) >= .005:
            raise RuntimeError("Background is not portrait 9:16")
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-threads", "1", "-i", str(path), "-frames:v", "1", "-f", "null", "-"], check=True, timeout=30)
        report.append({**r, **metadata})
        print("CANDIDATE_PNG_OK", path.name, flush=True)
    output = ROOT / "output_production" / "candidate_review"
    output.mkdir(parents=True, exist_ok=True)
    for number, prompt in enumerate(prompts, 1):
        (output / f"scene_{number}_prompt.txt").write_text(prompt, encoding="utf-8")
    (output / "reference_review.json").write_text(json.dumps({"references": report, "story_preserved": True, "approved_updated_dialogues": [s["dialogue"] for s in c["scenes"]], "provider_eligibility": "not_established", "provider_requests": 0}, indent=2), encoding="utf-8")
    synthetic_preflight()
    print("CANDIDATE_REVIEW_OK: exact story, proposed PNGs, local 30s assembly; no provider or Telegram calls; not provider clearance", flush=True)

if __name__ == "__main__":
    main()

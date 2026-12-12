"""User-approved committed-reference Reel 4; manual paid Google-only workflow."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import requests
import generate_test_reel as core
from asset_catalog import ROOT
from generate_reel import synthetic_preflight

OUT = ROOT / "output_reel_4_original"
MANIFEST = ROOT / "reels/reel_4_original_manifest.json"
EXPECTED = [
    ("characters/bhindimortan.png", "8ad55e71c5c3bc14bf13771e054f9fba8c0b5988"),
    ("characters/goncheena.png", "b6243a1d58ae4a036cd754eea2162266648b144b"),
    ("backgrounds/village_bg4.png", "2d8d9974902cd9ee73ef41d795c8118a273d98a4"),
]

def git_blob(path):
    data = path.read_bytes()
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()

def verify_reel4_references(refs):
    if list(refs) != [ROOT / p for p, _ in EXPECTED]:
        raise RuntimeError("Only pinned user-approved Reel 4 references allowed")
    errors = []
    for path, (_, sha) in zip(refs, EXPECTED):
        if path.is_symlink() or not path.is_file():
            errors.append(f"Missing or unsafe reference: {path.relative_to(ROOT)}")
            continue
        actual = git_blob(path)
        if actual != sha:
            errors.append(f"{path.name}: expected user-approved Git blob {sha}, actual {actual}")
        if path.read_bytes()[:8] != b"\x89PNG\r\n\x1a\n":
            errors.append(f"Invalid PNG: {path.name}")
    if errors:
        raise RuntimeError("Approved reference validation failed before provider calls: " + "; ".join(errors))

def plan():
    m = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if (m["status"] != "user_approved_reference_manual_dispatch" or m["model"] != core.MODEL
        or m["reference_approval"] != "user_explicitly_approved_current_committed_pngs"
        or m["provider_acceptance"] != "untested_on_this_pair"
        or m["clip_seconds"] != 10 or m["scene_count"] != 3 or m["aspect_ratio"] != "9:16"
        or m["resolution"] != "720p" or m["fal_policy"] != "disabled"
        or (m["left"],m["right"]) != ("bhindimortan","goncheena")):
        raise RuntimeError("Invalid user-approved reference manifest")
    if [(r["path"],r["git_blob"]) for r in m["references"]] != EXPECTED:
        raise RuntimeError("Approved reference pin mismatch")
    refs = [ROOT / p for p, _ in EXPECTED]
    verify_reel4_references(refs)
    source = ROOT / "reels/reel_4_candidate_review.json"
    if git_blob(source) != m["source_candidate_git_blob"]:
        raise RuntimeError("Approved story source changed")
    if m["scenes"] != json.loads(source.read_text(encoding="utf-8"))["scenes"]:
        raise RuntimeError("Approved dialogue/story changed")
    if [s["number"] for s in m["scenes"]] != [1,2,3] or [s["speaker"] for s in m["scenes"]] != ["goncheena","bhindimortan","bhindimortan"]:
        raise RuntimeError("Speaker assignment mismatch")
    if m["watermark"] != "assets/logo.png" or git_blob(ROOT / m["watermark"]) != m["watermark_git_blob"]:
        raise RuntimeError("Watermark mismatch")
    common = (
        "Original stylized fictional 3D village comedy. Reference 1: Bhindimortan LEFT, preserve the exact approved reference outfit. "
        "Reference 2: Goncheena RIGHT, preserve the exact approved reference outfit. "
        "Reference 3: same village background. Preserve entire reference outfits, faces, proportions, lighting and camera. "
        "Mutual eye contact, natural inward-facing 45-degree positions throughout 0.0–10.0s. "
        "Only the designated speaker moves lips; silent partner reacts. Exact dialogue, brisk clear Bhojpuri-Hindi speech, no overlap. "
        "Bhindimortan voice: "+m["left_voice"]+". Goncheena voice: "+m["right_voice"]+". "
        "Harmless exaggerated non-graphic cartoon slapstick, no injury, native synchronized cartoon impact SFX and original spinning stars. "
        "No extra characters, text, logos, music, real-person imitation or camera glance. "
        + core.EYE_CONTACT_RULE + " " + core.CONTINUITY_RULE)
    prompts = []
    for s in m["scenes"]:
        if s["dialogue"] not in s["prompt"]:
            raise RuntimeError("Exact dialogue missing")
        prompts.append(common+"\nONLY "+s["speaker"]+" speaks.\n"+s["prompt"])
    return m,refs,prompts

def preflight():
    m,refs,prompts=plan()
    OUT.mkdir(parents=True,exist_ok=True)
    for path in refs:
        subprocess.run(["ffmpeg","-nostdin","-v","error","-xerror","-threads","1","-i",str(path),"-frames:v","1","-f","null","-"],check=True,timeout=30)
        core.log("APPROVED_REFERENCE_OK "+path.name)
    for n,prompt in enumerate(prompts,1):
        body=core.generation_body(refs,prompt,reference_strategy="reel4_user_approved")
        if len(body["input"])!=4 or body["response_format"]!={"type":"video","duration":"10s","aspect_ratio":"9:16","resolution":"720p","delivery":"uri"}:
            raise RuntimeError("Payload mismatch")
        (OUT/f"scene_{n}_prompt.txt").write_text(prompt,encoding="utf-8")
    (OUT/"manifest_snapshot.json").write_text(json.dumps(m,ensure_ascii=False,indent=2),encoding="utf-8")
    synthetic_preflight()
    core.log("APPROVED_REEL4_PREFLIGHT_OK; no provider or Telegram calls")
    return refs,prompts

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--mode",choices=("preflight","omni-approved"),default="preflight")
    parser.add_argument("--approve-paid",action="store_true")
    args=parser.parse_args()
    refs,prompts=preflight()
    if args.mode=="preflight":
        return
    if not args.approve_paid or os.getenv("GITHUB_EVENT_NAME")!="workflow_dispatch" or os.getenv("GITHUB_RUN_ATTEMPT")!="1" or os.getenv("GITHUB_REF")!="refs/heads/main":
        raise RuntimeError("Fresh explicit paid manual dispatch on main required")
    key,token,chat=(core.secret(n) for n in ("GEMINI_API_KEY","TELEGRAM_TOKEN","TELEGRAM_CHAT_ID"))
    core.telegram_preflight(token,chat)
    with requests.Session() as session:
        session.mount("https://",requests.adapters.HTTPAdapter(max_retries=0))
        session.headers.update({"x-goog-api-key":key})
        paths=[core.generate(session,n,refs=refs,prompt=p,output_dir=OUT,reference_strategy="reel4_user_approved") for n,p in enumerate(prompts,1)]
    final=OUT/"pentatoon_reel_4.mp4"
    core.assemble(paths,final,stinger_scenes=())
    core.log("Final SHA256: "+hashlib.sha256(final.read_bytes()).hexdigest())
    core.send(final,token,chat,caption="Pentatoon Reel #4 | Ready for Review")

if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        core.log("FAILED: "+core.redact_api_error(str(exc)))
        sys.exit(1)

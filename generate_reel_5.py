"""Fresh Reel 5 Google-only production, separate from historical runs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import requests
import generate_test_reel as core
from asset_catalog import ROOT, ROSTER, reference_set, choose_background
from generate_reel import load_plan, synthetic_preflight

OUT = ROOT / "output_reel_5"
MANIFEST = ROOT / "reels/reel_5_manifest.json"
EXPECTED = [["characters/pankwa.png","e3901502e8d4d95140640ffb0ec278cf8582db07"],["characters/gandurollins.png","4800a6125779b9b585fcd07831cde655cfddf22e"],["backgrounds/village_bg4.png","2d8d9974902cd9ee73ef41d795c8118a273d98a4"]]
DIALOGUES = ["Rollins bhai, aaj zyada hawa mein mat udo, warna tohar saari akad abhi nikal dega!","Oye overacting ke dukaan! Ek thappad mein tohar bhoot utar jaayega, dekh abhi kaise naap deb!","Le pakad! Yeh lo tohar taare, ab thoda zameen par aaram kar le!"]
LOGO_SHA = "4437211c459dadf8997d754d8f80e34cef343218"

def blob(path):
    data = path.read_bytes()
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()

def checked_ref(path, sha):
    if path.is_symlink() or not path.is_file():
        raise RuntimeError(f"Missing or unsafe reference: {path.name}")
    if blob(path) != sha or path.read_bytes()[:8] != b"\x89PNG\r\n\x1a\n":
        raise RuntimeError(f"Approved reference differs: {path.name}")

def plan():
    m, refs, prompts = load_plan(MANIFEST)
    if m.get("revision") != 2:
        raise RuntimeError("Expected corrected Reel 5 revision 2")
    if (m["reel"], m["status"], m["model"], m["clip_seconds"], m["scene_count"], m["aspect_ratio"], m["resolution"], m["left"], m["right"], m["background"], m["provider_acceptance"]) != (5, "approved_story_pending_paid_confirmation", core.MODEL, 10, 3, "9:16", "720p", "pankwa", "gandurollins", "village_bg4.png", "previous_revision_success_revised_output_untested"):
        raise RuntimeError("Unexpected Reel 5 settings")
    if [[r["path"],r["git_blob"]] for r in m["references"]] != EXPECTED or list(refs) != [ROOT/p for p,_ in EXPECTED]:
        raise RuntimeError("Reference mapping changed")
    inventory = {r["path"]:r["git_blob"] for r in ROSTER["characters"]}
    for p,sha in EXPECTED[:2]:
        if inventory.get(p)!=sha:
            raise RuntimeError(f"Roster pin changed: {p}")
    for p,sha in EXPECTED:
        checked_ref(ROOT/p,sha)
    if m["watermark"]!="assets/logo.png" or m["watermark_git_blob"]!=LOGO_SHA:
        raise RuntimeError("Watermark mapping changed")
    checked_ref(ROOT/m["watermark"],LOGO_SHA)
    if [s["dialogue"] for s in m["scenes"]] != DIALOGUES or [s["speaker"] for s in m["scenes"]] != ["pankwa","gandurollins","gandurollins"]:
        raise RuntimeError("Approved dialogue or speaker changed")
    return refs,prompts

def preflight():
    refs,prompts=plan()
    OUT.mkdir(parents=True,exist_ok=True)
    for path in refs:
        subprocess.run(["ffmpeg","-nostdin","-v","error","-xerror","-threads","1","-i",str(path),"-frames:v","1","-f","null","-"],check=True,timeout=30)
        core.log("REEL5_REFERENCE_OK "+path.name)
    for n,p in enumerate(prompts,1):
        body=core.generation_body(refs,p)
        if body["model"]!=core.MODEL or len(body["input"])!=4 or body["response_format"]!={"type":"video","duration":"10s","aspect_ratio":"9:16","resolution":"720p","delivery":"uri"}:
            raise RuntimeError("Payload mismatch")
        (OUT/f"scene_{n}_prompt.txt").write_text(p,encoding="utf-8")
    synthetic_preflight()
    core.log("REEL5_PREFLIGHT_OK: local only; no provider or Telegram calls")
    return refs,prompts

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--mode",choices=("preflight","omni-approved"),default="preflight")
    ap.add_argument("--approve-paid",action="store_true")
    args=ap.parse_args()
    if args.mode=="omni-approved" and (not args.approve_paid or os.getenv("GITHUB_EVENT_NAME")!="workflow_dispatch" or os.getenv("GITHUB_RUN_ATTEMPT")!="1" or os.getenv("GITHUB_REF")!="refs/heads/main"):
        raise RuntimeError("Fresh explicitly approved manual paid dispatch on main required")
    refs,prompts=preflight()
    if args.mode=="preflight":
        return
    key,token,chat=(core.secret(n) for n in ("GEMINI_API_KEY","TELEGRAM_TOKEN","TELEGRAM_CHAT_ID"))
    core.telegram_preflight(token,chat)
    with requests.Session() as s:
        s.mount("https://",requests.adapters.HTTPAdapter(max_retries=0))
        s.headers.update({"x-goog-api-key":key})
        paths=[core.generate(s,n,refs=refs,prompt=p,output_dir=OUT) for n,p in enumerate(prompts,1)]
    final=OUT/"pentatoon_reel_5.mp4"
    core.assemble(paths,final,stinger_scenes=())
    core.log("Final SHA256: "+hashlib.sha256(final.read_bytes()).hexdigest())
    core.send(final,token,chat,caption="Pentatoon Reel #5 | Revised Fast Banter | Ready for Review")

if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        core.log("FAILED: "+core.redact_api_error(str(exc)))
        sys.exit(1)

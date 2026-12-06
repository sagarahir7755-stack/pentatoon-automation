"""Reel 2 manifest runner. Network-free preflight by default; explicit paid dispatch only."""
import argparse
import hashlib
import json
import os
import shutil
from pathlib import Path
import sys
import requests
import generate_test_reel as core
from asset_catalog import ROOT, WATERMARK, reference_set, choose_background, validate_catalog

OUT = ROOT / "output_reel_2"
MANIFEST = ROOT / "reel_2_manifest.json"

def load_plan():
    m = json.loads(MANIFEST.read_text(encoding="utf-8"))
    refs = list(reference_set("seminobren", "kodibhai", choose_background(filename="village_bg3.png")))
    expected = [str(p.relative_to(ROOT)) for p in refs]
    if m["reel"] != 2 or m["model"] != core.MODEL or m["references"] != expected:
        raise RuntimeError("Reel 2 model/reference manifest mismatch")
    if m["watermark"] != str(WATERMARK.relative_to(ROOT)) or m["clip_seconds"] != 8 or m["aspect_ratio"] != "9:16" or m["resolution"] != "720p":
        raise RuntimeError("Locked output settings mismatch")
    if m["stinger_scenes"] != [3] or [s["number"] for s in m["scenes"]] != [1,2,3]:
        raise RuntimeError("Invalid scene sequence")
    if [s["speaker"] for s in m["scenes"]] != ["Seminobren","Seminobren","Kodibhai"]:
        raise RuntimeError("Speaker assignment mismatch")
    common = m["common_prompt"]
    for required in (core.EYE_CONTACT_RULE, "0.0s–8.0s", "complete original reference outfits", "silent listener keeps mouth closed"):
        if required not in common:
            raise RuntimeError("Missing shared production lock")
    prompts = []
    for s in m["scenes"]:
        if '"' + s["dialogue"] + '"' not in s["prompt"]:
            raise RuntimeError("Exact dialogue missing")
        prompts.append("\n".join((common, core.CONTINUITY_RULE, s["prompt"])))
    return m, refs, prompts

def preflight(m, refs, prompts):
    validate_catalog()
    OUT.mkdir(exist_ok=True)
    for path in refs + [WATERMARK]:
        image = next(s for s in core.inspect(path)["streams"] if s["codec_type"] == "video")
        if image["codec_name"] != "png":
            raise RuntimeError("Unreadable PNG: " + path.name)
        core.run("ffmpeg","-hide_banner","-loglevel","error","-xerror","-threads","1","-i",path,"-frames:v","1","-f","null","-")
        core.log("REEL2_ASSET_OK " + str(path.relative_to(ROOT)))
        if path == refs[2] and abs(image["width"]/image["height"]-9/16) > .005:
            raise RuntimeError("Selected background is not 9:16")
    for i,prompt in enumerate(prompts,1):
        (OUT / f"scene_{i}_prompt.txt").write_text(prompt,encoding="utf-8")
    (OUT/"manifest_snapshot.json").write_text(json.dumps(m,ensure_ascii=False,indent=2),encoding="utf-8")
    fixture = OUT/"preflight"
    fixture.mkdir(exist_ok=True)
    clips = []
    for n,color in enumerate(("blue","blue","red"),1):
        path = fixture/f"fixture_{n}.mp4"
        core.run("ffmpeg","-hide_banner","-loglevel","error","-f","lavfi","-i",f"color=c={color}:s=720x1280:r=24","-f","lavfi","-i","anullsrc=r=48000:cl=stereo","-t","8","-c:v","libx264","-threads","2","-pix_fmt","yuv420p","-c:a","aac",path)
        clips.append(path)
    final = fixture/"reel_2_preflight.mp4"
    core.assemble(clips, final, stinger_scenes=(3,), clip_seconds=core.LEGACY_CLIP_SECONDS)
    info=core.inspect(final)
    video=next(s for s in info["streams"] if s["codec_type"]=="video")
    if (video["width"],video["height"])!=(720,1280) or video["r_frame_rate"]!="24/1":
        raise RuntimeError("Output resolution/frame rate mismatch")
    core.log("REEL2_PREFLIGHT_OK: exact 24s, 720x1280, 24fps, logo, both join paths. No Gemini or Telegram requests.")

def restore_approved_scenes(source, m):
    """Fail closed unless original clips and manifest match the unchanged first two scenes."""
    source = Path(source)
    original = json.loads((source / "manifest_snapshot.json").read_text(encoding="utf-8"))
    for field in ("reel", "model", "references", "watermark", "clip_seconds", "aspect_ratio", "resolution", "common_prompt"):
        if original.get(field) != m.get(field):
            raise RuntimeError(f"Resume source mismatch: {field}")
    if original["scenes"][:2] != m["scenes"][:2]:
        raise RuntimeError("Original scenes 1/2 do not match approved manifest")
    restored = {}
    for n in (1, 2):
        path = source / f"scene_{n}_raw.mp4"
        if not path.is_file() or path.is_symlink():
            raise RuntimeError(f"Missing original Scene {n}; no paid fallback permitted")
        core.validate(path, 8)
        target = OUT / path.name
        shutil.copyfile(path, target)
        restored[n] = target
        core.log(f"REEL2_REUSE_OK scene={n} sha256={hashlib.sha256(target.read_bytes()).hexdigest()}")
    return restored


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--mode",choices=("preflight","omni-approved","omni-scene3"),default="preflight")
    parser.add_argument("--approve-paid",action="store_true")
    parser.add_argument("--restore-dir",type=Path,default=None)
    args=parser.parse_args()
    m,refs,prompts=load_plan()
    preflight(m,refs,prompts)
    restored = {}
    if args.restore_dir is not None:
        restored = restore_approved_scenes(args.restore_dir, m)
    if args.mode=="preflight":
        return
    if args.mode=="omni-scene3" and set(restored) != {1, 2}:
        raise RuntimeError("Scene 3-only mode requires both validated original clips; no paid fallback")
    if args.mode=="omni-approved" and restored:
        raise RuntimeError("Use omni-scene3 for restored clips")
    if not args.approve_paid or os.getenv("GITHUB_RUN_ATTEMPT","1")!="1":
        raise RuntimeError("Explicit first-attempt paid approval required")
    key,token,chat=(core.secret(n) for n in ("GEMINI_API_KEY","TELEGRAM_TOKEN","TELEGRAM_CHAT_ID"))
    core.telegram_preflight(token,chat)
    with requests.Session() as session:
        session.mount("https://",requests.adapters.HTTPAdapter(max_retries=0))
        session.headers.update({"x-goog-api-key":key})
        paths=[]
        for n,prompt in enumerate(prompts,1):
            if n in restored:
                paths.append(restored[n])
                core.log(f"Scene {n}: reusing original raw clip; no paid generation")
            else:
                paths.append(core.generate(session,n,refs=refs,prompt=prompt,output_dir=OUT,clip_seconds=core.LEGACY_CLIP_SECONDS))
    final=OUT/("pentatoon_reel_2_v2.mp4" if args.mode=="omni-scene3" else "pentatoon_reel_2.mp4")
    core.assemble(paths,final,stinger_scenes=(3,), clip_seconds=core.LEGACY_CLIP_SECONDS)
    core.log("Final SHA256: "+hashlib.sha256(final.read_bytes()).hexdigest())
    core.send(final,token,chat,caption=("Pentatoon Reel #2 — Scene 3 revised | Ready for Review" if args.mode=="omni-scene3" else "Pentatoon Reel #2 — Leader-giri vs TRP | Ready for Review"))
    core.log("Reel 2 delivered as original MP4 document. Manual visual and dialogue review required.")

if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        if isinstance(exc, requests.RequestException):
            core.log("FAILED: network/API transport error ("+type(exc).__name__+"); check prior run before retrying")
        else:
            core.log(f"FAILED: {type(exc).__name__}: {exc}")
        sys.exit(1)

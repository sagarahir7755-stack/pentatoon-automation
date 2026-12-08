"""Pentatoon 30-second production runner; no generation without explicit approved manifest and dispatch."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import wave
import requests
import generate_test_reel as core
from asset_catalog import ROOT, WATERMARK, reference_set, choose_background, validate_catalog

OUT = ROOT / "output_production"
CLIP = core.DEFAULT_CLIP_SECONDS
TOTAL = core.DEFAULT_REEL_SECONDS

def load_plan(path):
    path = Path(path)
    resolved = path.resolve()
    if not resolved.is_relative_to(ROOT / "reels") or path.is_symlink() or resolved.suffix != ".json":
        raise ValueError("Use an approved JSON manifest under reels/")
    m = json.loads(resolved.read_text(encoding="utf-8"))
    if type(m.get("reel")) is not int or m["reel"] < 3:
        raise ValueError("New production starts at Reel 3; Reel 1/2 remain legacy")
    if m.get("clip_seconds") != CLIP or m.get("model") != core.MODEL:
        raise ValueError("Manifest must use locked 10-second Omni production")
    refs = list(reference_set(m["left"],m["right"],choose_background(filename=m["background"])))
    scenes = m["scenes"]
    if len(scenes)!=3 or [s["number"] for s in scenes] != [1,2,3]:
        raise ValueError("Exactly 3 numbered scenes required")
    if any(not isinstance(s.get("prompt"),str) or not s["prompt"].strip() or not isinstance(s.get("dialogue"),str) or not s["dialogue"].strip() or s["dialogue"] not in s["prompt"] for s in scenes):
        raise ValueError("Each scene needs approved exact dialogue and prompt")
    if any(s.get("speaker") not in (m["left"],m["right"]) for s in scenes):
        raise ValueError("Speaker must be one of the selected cast")
    if not m.get("left_voice") or not m.get("right_voice"):
        raise ValueError("Distinct original voice descriptions required")
    common = (f"One uninterrupted ten-second vertical 9:16 original fictional 3D cartoon comedy medium two-shot. "
              f"Reference 1 {m['left']} remains LEFT; reference 2 {m['right']} remains RIGHT; reference 3 is the fixed village background. "
              f"{m['left']} voice: {m['left_voice']}; {m['right']} voice: {m['right_voice']}. "
              "Maintain natural inward-facing 45-degree poses and mutual eye contact 0.0s–10.0s. "
              "Preserve complete original costumes, face, accessories, scale and screen position from first to last frame. "
              "Only designated speaker moves lips; silent listener reacts with closed mouth. Exact approved dialogue, clear brisk timing, no extra words or overlap. Finish speech and reaction within ten seconds; no artificial freeze, cuts, text, music, narration or new characters. Original fictional content only, no real-person likenesses, names, trademarks or voice imitation. Quiet village ambience. "
              + core.EYE_CONTACT_RULE + " " + core.CONTINUITY_RULE)
    prompts=[]
    for s in scenes:
        start=(s["number"]-1)*CLIP
        prompts.append(f"{common}\nScene {s['number']} ({start}–{start+CLIP}s in final reel). ONLY {s['speaker']} speaks.\n{s['prompt']}")
    return m,refs,prompts

def synthetic_preflight():
    validate_catalog()
    folder=OUT/"preflight"
    folder.mkdir(parents=True,exist_ok=True)
    refs=list(reference_set("seminobren","kodibhai",choose_background(filename="village_bg3.png")))
    body=core.generation_body(refs,"LOCAL PAYLOAD CHECK ONLY — ten seconds; not submitted")
    assert body["response_format"]=={"type":"video","duration":"10s","aspect_ratio":"9:16","resolution":"720p","delivery":"uri"}
    assert body["model"]==core.MODEL and len(body["input"])==4
    core.log("PRODUCTION_PAYLOAD_OK: 10s, three original PNGs; no network request")
    clips=[]
    for n,color in enumerate(("blue","blue","red"),1):
        path=folder/f"fixture_{n}.mp4"
        core.run("ffmpeg","-hide_banner","-loglevel","error","-f","lavfi","-i",f"color=c={color}:s=720x1280:r=24","-f","lavfi","-i","anullsrc=r=48000:cl=stereo","-t",str(CLIP),"-c:v","libx264","-threads","2","-pix_fmt","yuv420p","-c:a","aac",path)
        clips.append(path)
    final=folder/"production_30s_preflight.mp4"
    core.assemble(clips,final,stinger_scenes=(3,))
    for n in (1,2,3):
        with wave.open(str(folder/f"scene_{n}_audio.wav"),"rb") as wav:
            assert wav.getnframes()==480000 and wav.getframerate()==48000 and wav.getnchannels()==2
    with wave.open(str(folder/"final_audio.wav"),"rb") as wav:
        assert wav.getnframes()==1440000
    report=json.loads((folder/"continuity_report.json").read_text())
    assert report["frames_per_clip"]==240 and report["clip_seconds"]==10
    assert [j["transition"] for j in report["joins"]]==["match_cut","approved_short_dip"]
    core.log("PRODUCTION_30S_PREFLIGHT_OK: 3 x 10s, 720 frames, 30s, 48kHz stereo, logo; no paid API or Telegram calls")

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--mode",choices=("preflight","omni-approved"),default="preflight")
    parser.add_argument("--manifest",type=Path)
    parser.add_argument("--approve-paid",action="store_true")
    args=parser.parse_args()
    synthetic_preflight()
    if args.manifest is not None:
        m,refs,prompts=load_plan(args.manifest)
        for i,prompt in enumerate(prompts,1):
            core.generation_body(refs,prompt)
            (OUT/f"scene_{i}_prompt.txt").write_text(prompt,encoding="utf-8")
        (OUT/"manifest_snapshot.json").write_text(json.dumps(m,ensure_ascii=False,indent=2),encoding="utf-8")
    if args.mode=="preflight":
        return
    if not args.approve_paid or args.manifest is None or os.getenv("GITHUB_RUN_ATTEMPT","1")!="1":
        raise RuntimeError("Explicit new paid dispatch and approved manifest required")
    if m.get("reel") == 4:
        if (m.get("status") != "approved_for_manual_dispatch" or m.get("paid_authorized") is not False
            or os.getenv("GITHUB_EVENT_NAME") != "workflow_dispatch" or os.getenv("GITHUB_RUN_ATTEMPT") != "1"
            or m.get("fal_policy") != "disabled_for_reel_4_no_provider_requests"
            or (m["left"],m["right"],m["background"]) != ("ortanwa","sinabhai","village_bg4.png")
            or m.get("stinger_scenes") != []):
            raise RuntimeError("Reel 4 requires approved Google-only first manual dispatch and locked manifest")
    elif m.get("status") == "draft_pending_approval":
        raise RuntimeError("Draft manifest is not authorized for paid generation")
    key,token,chat=(core.secret(n) for n in ("GEMINI_API_KEY","TELEGRAM_TOKEN","TELEGRAM_CHAT_ID"))
    core.telegram_preflight(token,chat)
    with requests.Session() as session:
        session.mount("https://",requests.adapters.HTTPAdapter(max_retries=0))
        session.headers.update({"x-goog-api-key":key})
        paths=[core.generate(session,n,refs=refs,prompt=prompt,output_dir=OUT) for n,prompt in enumerate(prompts,1)]
    final=OUT/f"pentatoon_reel_{m['reel']}.mp4"
    core.assemble(paths,final,stinger_scenes=() if m["reel"]==4 else (3,))
    core.log("Final SHA256: "+hashlib.sha256(final.read_bytes()).hexdigest())
    core.send(final,token,chat,caption=f"Pentatoon Reel #{m['reel']} | Ready for Review")
    core.log("30s reel delivered as original document; manual visual and lip-sync QA required")

if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        if isinstance(exc,requests.RequestException):
            core.log("FAILED: network/API transport error ("+type(exc).__name__+"); check previous run before retry")
        else:
            core.log(f"FAILED: {type(exc).__name__}: {exc}")
        sys.exit(1)

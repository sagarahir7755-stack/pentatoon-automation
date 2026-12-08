"""Offline-only Reel 4 fal candidate preflight. No provider submission implementation."""
import json
from pathlib import Path
from urllib.parse import urlparse
import wave
import generate_test_reel as core

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output_reel_4_fal_preflight"
MODEL = "kling/v4/reference-to-video"
MANIFEST = ROOT / "reels/reel_4_fal_manifest.json"

def require(condition, message):
    if not condition:
        raise ValueError(message)

def main():
    m = json.loads(MANIFEST.read_text(encoding="utf-8"))
    require(m["status"] == "offline_preflight_only_pending_reference_review", "Offline-only status required")
    require(m["paid_authorized"] is False and m["approved_provider_references"] == [], "No provider references or paid authorization allowed")
    require((m["model_candidate"], m["clip_seconds"], m["scene_count"], m["aspect_ratio"], m["resolution"]) == (MODEL, 10, 3, "9:16", "720p"), "Configuration changed")
    require(m["story_source"] == "reels/reel_4_manifest.json", "Unexpected source")
    source = json.loads((ROOT / m["story_source"]).read_text(encoding="utf-8"))
    require(source["status"] == "superseded_by_dedicated_workflow" and source["paid_authorized"] is False, "Legacy paid path must remain disabled")
    require(m["scenes"] == [{k:s[k] for k in ("number","speaker","dialogue")} for s in source["scenes"]], "Story or exact dialogue changed")
    require([s["number"] for s in m["scenes"]] == [1,2,3], "Three ordered scenes required")
    require(m["held_reference_paths"] == ["characters/bhindimortan.png","characters/goncheena.png","backgrounds/village_bg4.png"], "Held reference inventory changed")
    require(m["watermark"] == "assets/logo.png", "Watermark path changed")
    OUT.mkdir(parents=True, exist_ok=True)
    # Reserved .invalid hostnames are non-routable examples, never real asset URLs.
    urls = [f"https://example.invalid/fixture_{n}.png" for n in (1,2,3)]
    payload = {"prompt":"Offline schema fixture: @Image1 and @Image2 are abstract colored shapes in @Image3. No real references.", "image_urls":urls, "duration":10, "resolution":"720p", "aspect_ratio":"9:16"}
    require(all(urlparse(u).hostname == "example.invalid" for u in urls), "Fixture URLs only")
    (OUT / "mock_payload.json").write_text(json.dumps(payload,indent=2),encoding="utf-8")
    clips=[]
    for n,color in enumerate(("blue","blue","red"),1):
        p=OUT/f"fixture_{n}.mp4"
        core.run("ffmpeg","-hide_banner","-loglevel","error","-f","lavfi","-i",f"color=c={color}:s=720x1280:r=24","-f","lavfi","-i","anullsrc=r=48000:cl=stereo","-t","10","-c:v","libx264","-threads","2","-pix_fmt","yuv420p","-c:a","aac",p)
        clips.append(p)
    final=OUT/"offline_preflight.mp4"
    core.assemble(clips,final,stinger_scenes=())
    for n in (1,2,3):
        with wave.open(str(OUT/f"scene_{n}_audio.wav"),"rb") as wav:
            require((wav.getnframes(),wav.getframerate(),wav.getnchannels()) == (480000,48000,2),"Clip PCM mismatch")
    with wave.open(str(OUT/"final_audio.wav"),"rb") as wav:
        require(wav.getnframes()==1440000,"Final PCM mismatch")
    report=json.loads((OUT/"continuity_report.json").read_text())
    require(report["frames_per_clip"]==240 and report["clip_seconds"]==10,"Continuity report mismatch")
    require([j["transition"] for j in report["joins"]]==["match_cut","approved_short_dip"],"Unexpected synthetic transitions")
    print("FAL_OFFLINE_PREFLIGHT_OK: mock schema, exact dialogue integrity, 30s local assembly, watermark; no provider calls, uploads or Telegram delivery",flush=True)

if __name__=="__main__":
    main()

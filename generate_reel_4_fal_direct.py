"""Direct manual Kling v4 path for independent original Reel 4 artwork."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from urllib.parse import urlparse
import requests
import generate_test_reel as core

ROOT=Path(__file__).resolve().parent
OUT=ROOT/"output_reel_4_fal_direct"
MODEL="kling/v4/reference-to-video"
REFS=[
    ("characters/bhindimortan_original.png","60d88ba6669064b4c84b0f9524213a2e8ffb5b49"),
    ("characters/goncheena_original.png","ca6f7ff4e165c16e77725de20ffe43f4a9962c71"),
    ("backgrounds/village_bg4.png","2d8d9974902cd9ee73ef41d795c8118a273d98a4"),
]

def git_blob(data):
    return hashlib.sha1(f"blob {len(data)}\0".encode()+data).hexdigest()

def read_ref(name,expected):
    p=ROOT/name
    if p.is_symlink() or not p.is_file():
        raise RuntimeError(f"Independent original asset required: {name}")
    b=p.read_bytes()
    if git_blob(b)!=expected or b[:8]!=b"\x89PNG\r\n\x1a\n":
        raise RuntimeError(f"Independent original reference does not match: {name}")
    return "data:image/png;base64,"+base64.b64encode(b).decode("ascii")

def plan():
    m=json.loads((ROOT/"reels/reel_4_fal_direct_manifest.json").read_text(encoding="utf-8"))
    if (m["status"]!="independent_original_assets_required" or m["model"]!=MODEL
        or (m["clip_seconds"],m["scene_count"],m["aspect_ratio"],m["resolution"])!=(10,3,"9:16","720p")
        or [(r["path"],r["git_blob"]) for r in m["references"]]!=REFS):
        raise RuntimeError("Unexpected approved production settings")
    story=(ROOT/"reels/reel_4_original_manifest.json").read_bytes()
    if git_blob(story)!=m["source_story_git_blob"] or m["scenes"]!=json.loads(story)["scenes"]:
        raise RuntimeError("Approved story changed")
    if [s["number"] for s in m["scenes"]]!=[1,2,3] or [s["speaker"] for s in m["scenes"]]!=["goncheena","bhindimortan","bhindimortan"]:
        raise RuntimeError("Unexpected scene order")
    if m["watermark"]!="assets/logo.png" or git_blob((ROOT/m["watermark"]).read_bytes())!=m["watermark_git_blob"]:
        raise RuntimeError("Watermark changed")
    urls=[read_ref(*r) for r in REFS]
    common=("Original fictional stylized 3D village comedy. @Image1 is Bhindimortan on LEFT; @Image2 is Goncheena on RIGHT; @Image3 is the village environment. "
        "Maintain both complete reference outfits, facial identity, proportions, camera, light and scale. "
        +core.EYE_CONTACT_RULE+" "+core.CONTINUITY_RULE+" "
        "One uninterrupted 10-second shot. Exact Hindi dialogue with Bhojpuri accent; only the designated speaker moves lips. "
        "Original voices: Bhindimortan "+m["left_voice"]+"; Goncheena "+m["right_voice"]+". "
        "Native synchronized dialogue and cartoon impact sounds, spinning stars, harmless non-graphic slapstick. No music, extra characters, text or logos. ")
    prompts=[]
    for s in m["scenes"]:
        if s["dialogue"] not in s["prompt"]:
            raise RuntimeError("Exact dialogue missing")
        prompts.append(common+"ONLY "+s["speaker"]+" speaks. "+s["prompt"])
    return urls,prompts

def queue_url(url):
    p=urlparse(url)
    if p.scheme!="https" or p.hostname!="queue.fal.run" or p.username or p.password or p.port not in (None,443):
        raise RuntimeError("Unexpected queue URL")
    return url

def checked(r,stage):
    if not 200<=r.status_code<300:
        # Avoid printing request bodies or signed URLs/credentials.
        raise RuntimeError(f"{stage}: HTTP {r.status_code}; stop, no automatic retry")
    return r

def generate(s,n,urls,prompt):
    payload={"prompt":prompt,"image_urls":urls,"duration":10,"resolution":"720p","aspect_ratio":"9:16"}
    core.log(f"Scene {n}: submitting one fal generation request; no retry")
    res=checked(s.post("https://queue.fal.run/"+MODEL,json=payload,headers={"X-Fal-No-Retry":"1"},timeout=(20,120),allow_redirects=False),f"Scene {n} submit").json()
    rid=res["request_id"]
    (OUT/f"scene_{n}_request_id.txt").write_text(str(rid)+"\n",encoding="utf-8")
    core.log(f"Scene {n}: request ID {rid}")
    status_url=queue_url(res["status_url"])
    response_url=queue_url(res["response_url"])
    deadline=time.monotonic()+1200
    while time.monotonic()<deadline:
        status=checked(s.get(status_url,timeout=45,allow_redirects=False),f"Scene {n} status").json()
        state=status["status"]
        if state=="COMPLETED":
            break
        if state not in ("IN_QUEUE","IN_PROGRESS"):
            raise RuntimeError(f"Scene {n}: provider did not complete; no retry")
        time.sleep(10)
    else:
        raise RuntimeError(f"Scene {n}: polling deadline exceeded; check request ID, no retry")
    result=checked(s.get(response_url,timeout=90,allow_redirects=False),f"Scene {n} result").json()
    if result.get("error") or not isinstance(result.get("video"),dict):
        raise RuntimeError(f"Scene {n}: no video returned; stop")
    url=result["video"]["url"];p=urlparse(url)
    if p.scheme!="https" or not p.hostname or not (p.hostname=="fal.media" or p.hostname.endswith(".fal.media")) or p.username or p.password or p.port not in (None,443):
        raise RuntimeError("Unexpected result download host")
    dest=OUT/f"scene_{n}_raw.mp4"
    with requests.get(url,stream=True,timeout=(20,90),allow_redirects=False) as r:
        checked(r,"Video download")
        size=0
        with dest.open("wb") as out:
            for chunk in r.iter_content(1024*1024):
                size+=len(chunk)
                if size>200_000_000:
                    raise RuntimeError("Video download exceeds size limit")
                out.write(chunk)
    core.validate(dest,10)
    return dest

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--approve-paid",action="store_true")
    args=ap.parse_args()
    if not args.approve_paid or os.getenv("GITHUB_EVENT_NAME")!="workflow_dispatch" or os.getenv("GITHUB_RUN_ATTEMPT")!="1" or os.getenv("GITHUB_REF")!="refs/heads/main":
        raise RuntimeError("Fresh explicit manual paid dispatch required")
    urls,prompts=plan()
    OUT.mkdir(parents=True,exist_ok=True)
    for n,p in enumerate(prompts,1):
        (OUT/f"scene_{n}_prompt.txt").write_text(p,encoding="utf-8")
    key,token,chat=(core.secret(n) for n in ("FAL_KEY","TELEGRAM_TOKEN","TELEGRAM_CHAT_ID"))
    core.telegram_preflight(token,chat)
    with requests.Session() as s:
        s.mount("https://",requests.adapters.HTTPAdapter(max_retries=0))
        s.headers.update({"Authorization":"Key "+key})
        paths=[generate(s,n,urls,p) for n,p in enumerate(prompts,1)]
    final=OUT/"pentatoon_reel_4_fal.mp4"
    core.assemble(paths,final,stinger_scenes=())
    core.send(final,token,chat,caption="Pentatoon Reel #4 | Ready for Review")

if __name__=="__main__":
    try:
        main()
    except Exception as e:
        msg=core.redact_api_error(str(e))
        if os.getenv("FAL_KEY"):
            msg=msg.replace(os.environ["FAL_KEY"],"[REDACTED]")
        core.log("FAILED: "+msg)
        sys.exit(1)

"""V2 direct production: timed turns, exact clip reuse, local QA and run ledger.
No generation at import or plan validation. Existing historical runners are untouched.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from urllib.parse import urlparse
import requests
import generate_test_reel as core
from asset_catalog import ROOT, ROSTER, WATERMARK, reference_set, choose_background, validate_catalog

OUT = ROOT / "output_production_v2"
PROFILE_PATH = ROOT / "character_profiles.json"
MODEL = core.MODEL
FORMAT = {"type":"video","duration":"10s","aspect_ratio":"9:16","resolution":"720p","delivery":"uri"}

def require(condition, message):
    if not condition:
        raise ValueError(message)

def digest(data):
    return hashlib.sha256(data).hexdigest()

def sha(path):
    return digest(path.read_bytes())

def git_blob(path):
    b=path.read_bytes()
    return hashlib.sha1(f"blob {len(b)}\0".encode()+b).hexdigest()

def canonical(obj):
    return json.dumps(obj,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()

def write_json(path,obj):
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix(path.suffix+".tmp")
    temp.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    temp.replace(path)

def nonempty(v):
    return isinstance(v,str) and bool(v.strip())

def validate_turns(turns,cast):
    require(isinstance(turns,list),"dialogue_turns must be a list")
    last=0.0
    for t in turns:
        a,b=t["start"],t["end"]
        require(type(a) in (int,float) and type(b) in (int,float) and last<=a<b<=10,"Overlapping/out-of-range dialogue turns")
        require(t["speaker"] in cast and t["listener"] in cast and t["speaker"]!=t["listener"],"Unknown speaker/listener")
        require(nonempty(t["text"]) and nonempty(t["delivery"]),"Missing exact dialogue or delivery")
        require(len(t["text"].split())/(b-a)<=4.5,"Dialogue exceeds conservative word budget; shorten or extend its beat")
        last=b

def validate_beats(beats,cast,turns):
    require(isinstance(beats,list) and beats,"Missing action/reaction beats")
    last=0
    for b in beats:
        a,z=b["start"],b["end"]
        require(type(a) in (int,float) and type(z) in (int,float) and abs(a-last)<1e-6 and a<z<=10,"Beats must cover 0–10s chronologically with no gaps or overlap")
        require(set(b["characters"])==set(cast),"Every beat needs direction for each cast member")
        for name,v in b["characters"].items():
            require(all(nonempty(v.get(k)) for k in ("action","target","movement","expression","gaze","reaction")),"Incomplete actor/reaction direction")
            require(v["target"] in (*cast,"environment","none") and v["gaze"] in (*cast,"environment"),"Invalid action/gaze target")
            require(v["target"]!=name and v["gaze"]!=name,"Self target/gaze not allowed")
        require(nonempty(b.get("sound")),"Specify sound or explicit quiet ambience")
        require(type(b.get("impact")) is bool,"Specify impact true/false")
        if b["impact"]:
            require(not any(a<t["end"] and z>t["start"] for t in turns),"Impact beat overlaps speech; separate to protect dialogue")
        last=z
    require(abs(last-10)<1e-6,"Beats must end at 10s")

def state_check(state,cast):
    require(isinstance(state,dict) and set(state)==set(cast),"Boundary state must describe each character")
    for v in state.values():
        require(all(nonempty(v.get(k)) for k in ("position","orientation","pose","hands","gaze","expression","effects")),"Incomplete boundary state")

def build_plan(path):
    p=Path(path)
    require(p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(ROOT/"reels"),"Use committed manifest under reels/")
    m=json.loads(p.read_text(encoding="utf-8"))
    require(m.get("schema_version")==2 and type(m.get("reel")) is int and m["reel"]>=6 and type(m.get("revision")) is int and m["revision"]>=1,"V2 is for new Reel 6+ stories")
    require(m.get("status")=="approved_story_pending_paid_confirmation" and m.get("model")==MODEL and m.get("clip_seconds")==10 and m.get("scene_count")==3 and m.get("aspect_ratio")=="9:16" and m.get("resolution")=="720p","Unapproved model/format/story")
    require(nonempty(m.get("title")) and nonempty(m.get("story_summary")),"Missing story identity")
    validate_catalog()
    cast=(m["left"],m["right"])
    refs=list(reference_set(*cast,choose_background(filename=m["background"])))
    require(m.get("references")==[{"path":x.relative_to(ROOT).as_posix(),"git_blob":git_blob(x)} for x in refs],"Reference path or current pin mismatch")
    require(m.get("watermark")=="assets/logo.png" and m.get("watermark_git_blob")==git_blob(WATERMARK),"Watermark pin mismatch")
    profile=json.loads(PROFILE_PATH.read_text(encoding="utf-8"))["characters"]
    require(set(profile)=={x["name"] for x in ROSTER["characters"]},"Profile roster mismatch")
    direction=m["cast_direction"]
    require(set(direction)==set(cast),"Missing cast direction")
    for n in cast:
        require(all(nonempty(direction[n].get(k)) for k in ("outfit","appearance","scale")),"Need inspected appearance/outfit/scale details")
        for k in ("voice","personality"):
            require(k not in direction[n] or nonempty(direction[n][k]),"Invalid profile override")
    effective={n:{**profile[n],**direction[n]} for n in cast}
    require(effective[cast[0]]["voice"]!=effective[cast[1]]["voice"],"Voices must be distinct")
    common=("Original fictional stylized 3D cartoon comedy, 10 seconds, vertical 9:16, fast lively natural Hindi/Hinglish with occasional regional comedy. "
        "Reference 1 "+cast[0]+" LEFT; reference 2 "+cast[1]+" RIGHT; reference 3 fixed village environment. "
        "Preserve exact complete outfits, identity, proportions, voices and scale. "
        "No unauthorized actor swaps, costume change, morphing, duplicates, missing props, extra limbs, flicker or teleportation. "
        "Only assigned speakers move lips at specified times. No overlap, invented lines, camera speech, dead pauses, music or extra characters. "
        "Harmless stylized non-graphic comedy only; no real-person imitation. "
        +core.EYE_CONTACT_RULE+" "+core.CONTINUITY_RULE+"\nCAST: "+canonical(effective).decode())
    scenes=m["scenes"]
    require([s["number"] for s in scenes]==[1,2,3],"Need exactly three scenes")
    plans=[]
    prev=None
    for s in scenes:
        n=s["number"]
        state_check(s["opening"],cast);state_check(s["closing"],cast)
        require(prev is None or prev==s["opening"],"Adjacent boundary states must match exactly")
        prev=s["closing"]
        require(nonempty(s.get("purpose")) and nonempty(s.get("camera")),"Missing story purpose/camera")
        turns=s["dialogue_turns"]
        validate_turns(turns,cast);validate_beats(s["beats"],cast,turns)
        prompt=(common+"\nSCENE "+str(n)+" ("+str((n-1)*10)+"–"+str(n*10)+"s). Purpose: "+s["purpose"]
            +"\nCamera: "+s["camera"]+"\nOpening: "+canonical(s["opening"]).decode()
            +"\nExact dialogue turns: "+canonical(turns).decode()+"\nTimed per-character action/reaction beats: "+canonical(s["beats"]).decode()
            +"\nClosing: "+canonical(s["closing"]).decode())
        # Include the exact suffix used by the proven shared provider runner in the fingerprint.
        body=core.generation_body(refs,prompt)
        require(body["response_format"]==FORMAT and len(body["input"])==4,"Payload mismatch")
        fingerprint=digest(canonical({"prompt":prompt,"model":MODEL,"format":FORMAT,"references":m["references"],"generator_revision":sha(ROOT/"generate_test_reel.py")}))
        plans.append({"number":n,"prompt":prompt,"fingerprint":fingerprint})
    require(any(s["dialogue_turns"] for s in scenes),"Story must contain dialogue")
    require(len({s["camera"] for s in scenes})==1,"Keep matching camera across scenes")
    rate=m.get("estimated_usd_per_generated_second")
    require(rate is None or (type(rate) in (float,int) and 0<=rate<=100),"Invalid optional rate")
    return m,refs,plans

def quality(path,seconds,has_dialogue=True):
    core.validate(path,seconds)
    cmd=["ffmpeg","-nostdin","-hide_banner","-v","info","-i",str(path),"-vf","blackdetect=d=0.35:pix_th=0.10,freezedetect=n=-50dB:d=1.0","-af","silencedetect=noise=-45dB:d=1.5","-f","null","-"]
    p=subprocess.run(cmd,capture_output=True,text=True,timeout=180)
    require(p.returncode==0,"Media decode QA failed")
    found={}
    for key in ("black_duration","freeze_duration","silence_duration"):
        found[key]=[float(x) for x in re.findall(key+r"\s*[:=]\s*([0-9.]+)",p.stderr)]
    # Open intervals at EOF must count; FFmpeg sometimes omits end/duration for them.
    for key in ("black","freeze","silence"):
        starts=[float(x) for x in re.findall(key+r"_start\s*[:=]\s*([0-9.]+)",p.stderr)]
        ends=[float(x) for x in re.findall(key+r"_end\s*[:=]\s*([0-9.]+)",p.stderr)]
        if len(starts)>len(ends):
            found[key+"_duration"].append(max(0,seconds-starts[-1]))
    hard=[]
    if max(found["black_duration"],default=0)>=seconds-.5: hard.append("nearly all black")
    if max(found["freeze_duration"],default=0)>=seconds-.5: hard.append("nearly all frozen")
    if has_dialogue and max(found["silence_duration"],default=0)>=seconds-.5: hard.append("nearly all silent despite dialogue")
    return {"sha256":sha(path),"duration_seconds":seconds,"heuristic_flags":found,"hard_fail":hard,"manual_semantic_review":"required"}

def download_reuse(spec,plan,m,target):
    require(spec.get("approved_for_reuse") is True and type(spec.get("run_id")) is int and type(spec.get("artifact_id")) is int,"Explicit approved reuse and source IDs required")
    require(re.fullmatch(r"[a-f0-9]{64}",str(spec.get("sha256",""))) is not None,"Pin approved raw clip SHA256")
    repo=os.environ["GITHUB_REPOSITORY"]
    token=core.secret("GITHUB_TOKEN")
    base="https://api.github.com/repos/"+repo+"/actions/artifacts/"+str(spec["artifact_id"])
    headers={"Authorization":"Bearer "+token,"Accept":"application/vnd.github+json","X-GitHub-Api-Version":"2022-11-28"}
    def get(url):
        r=requests.get(url,headers=headers,timeout=60,allow_redirects=False)
        require(r.status_code==200,"Source artifact metadata unavailable")
        return r.json()
    meta=get(base)
    require(meta.get("workflow_run",{}).get("id")==spec["run_id"] and not meta.get("expired"),"Wrong or expired source artifact")
    require(meta.get("name","").startswith("pentatoon-v2-"),"Not a V2 production artifact")
    r=requests.get(base+"/zip",headers=headers,timeout=60,allow_redirects=False)
    loc=r.headers.get("Location","")
    require(r.status_code in (301,302,303,307,308) and urlparse(loc).scheme=="https","Artifact download URL unavailable")
    with tempfile.TemporaryDirectory() as temp:
        archive=Path(temp)/"source.zip"
        with requests.get(loc,stream=True,timeout=(30,120),allow_redirects=False) as res:
            require(res.status_code==200,"Source artifact download failed")
            size=0
            with archive.open("wb") as f:
                for chunk in res.iter_content(1024*1024):
                    size+=len(chunk)
                    require(size<=350_000_000,"Source artifact exceeds size cap")
                    f.write(chunk)
        with zipfile.ZipFile(archive) as z:
            def member(name,cap):
                hits=[i for i in z.infolist() if i.filename in (name,"output_production_v2/"+name)]
                require(len(hits)==1 and hits[0].file_size<=cap,"Missing, duplicate or oversized artifact member")
                return z.read(hits[0])
            ledger=json.loads(member("production_ledger.json",2_000_000))
            require(ledger["reel"]==m["reel"] and str(ledger["run_id"])==str(spec["run_id"]),"Wrong source reel or run")
            old=ledger["scenes"][str(plan["number"])]
            require(old.get("status") in ("generated","reused") and old.get("fingerprint")==plan["fingerprint"],"Clip plan changed or source incomplete")
            require(not old.get("qa",{}).get("hard_fail"),"Source clip failed technical QA")
            raw=member("scene_"+str(plan["number"])+"_raw.mp4",100_000_000)
            require(digest(raw)==spec["sha256"]==old["qa"]["sha256"],"Source raw clip hash mismatch")
            target.write_bytes(raw)

def verify_telegram_before_generation(token, chat):
    """Only non-billable Telegram permission checks may retry on transport failures."""
    for attempt in range(1, 4):
        core.log(f"V2 Telegram permission preflight: attempt {attempt}/3")
        try:
            core.telegram_preflight(token, chat)
            return
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as exc:
            # Never log raw request details: Telegram URLs contain the bot token.
            if attempt == 3:
                raise RuntimeError("Telegram permission preflight transport failure after 3 attempts; no Google submission") from None
            core.log(f"V2 Telegram transient transport failure ({type(exc).__name__}); retrying permission check only")
            time.sleep(2 ** attempt)


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--manifest",required=True,type=Path)
    ap.add_argument("--approve-paid",action="store_true")
    ap.add_argument("--validate-only",action="store_true")
    args=ap.parse_args()
    if not args.validate_only:
        require(args.approve_paid and os.getenv("GITHUB_EVENT_NAME")=="workflow_dispatch" and os.getenv("GITHUB_RUN_ATTEMPT")=="1" and os.getenv("GITHUB_REF")=="refs/heads/main","Explicit fresh manual dispatch on main required")
    m,refs,plans=build_plan(args.manifest)
    require(all(shutil.which(x) for x in ("ffmpeg","ffprobe")),"Required media tools missing")
    for x in (*refs,WATERMARK):
        subprocess.run(["ffmpeg","-nostdin","-v","error","-xerror","-i",str(x),"-frames:v","1","-f","null","-"],check=True,timeout=30)
    reuse=m.get("reuse",{})
    require(isinstance(reuse,dict) and set(reuse)<= {"1","2","3"},"Invalid selective reuse map")
    OUT.mkdir(parents=True,exist_ok=True)
    write_json(OUT/"manifest_snapshot.json",m)
    for p in plans:
        (OUT/f"scene_{p['number']}_prompt.txt").write_text(p["prompt"],encoding="utf-8")
    core.log("V2_PLAN_OK: local only; no provider requests")
    if args.validate_only:
        return
    rate=m.get("estimated_usd_per_generated_second")
    ledger={"schema_version":2,"reel":m["reel"],"revision":m["revision"],"title":m["title"],"story_summary":m["story_summary"],"cast":[m["left"],m["right"]],"background":m["background"],"model":MODEL,"run_id":os.getenv("GITHUB_RUN_ID"),"commit":os.getenv("GITHUB_SHA"),"manifest_sha256":sha(args.manifest),"planned_new_clips":3-len(reuse),"generation_attempts":0,"generated_seconds_confirmed":0,"estimated_usd_per_generated_second":rate,"estimated_attempt_cost_usd":0 if rate is not None else None,"actual_billed_usd":None,"delivery":"not_started","scenes":{str(p["number"]):{"fingerprint":p["fingerprint"],"status":"pending"} for p in plans}}
    report=OUT/"production_ledger.json"
    def save(): write_json(report,ledger)
    save()
    try:
        # Restore and validate every explicitly approved reused clip BEFORE any new paid submission.
        paths={}
        for p in plans:
            n=p["number"]; k=str(n)
            if k in reuse:
                dest=OUT/f"scene_{n}_raw.mp4"
                download_reuse(reuse[k],p,m,dest)
                q=quality(dest,10,bool(m["scenes"][n-1]["dialogue_turns"]))
                ledger["scenes"][k].update(status="reused",qa=q,source_run_id=reuse[k]["run_id"],source_artifact_id=reuse[k]["artifact_id"])
                save();require(not q["hard_fail"],"Reused clip failed local QA")
                paths[n]=dest
        token,chat=(core.secret(n) for n in ("TELEGRAM_TOKEN","TELEGRAM_CHAT_ID"))
        ledger["stage"]="telegram_permission_preflight";save()
        verify_telegram_before_generation(token,chat)
        ledger["stage"]="google_generation";save()
        with requests.Session() as s:
            s.mount("https://",requests.adapters.HTTPAdapter(max_retries=0))
            if len(paths)<3:
                s.headers.update({"x-goog-api-key":core.secret("GEMINI_API_KEY")})
            for p in plans:
                n=p["number"];k=str(n)
                if n in paths: continue
                ledger["generation_attempts"]+=1
                ledger["estimated_attempt_cost_usd"]=round(ledger["generation_attempts"]*10*rate,6) if rate is not None else None
                ledger["scenes"][k]["status"]="submission_attempted_billing_unknown";save()
                path=core.generate(s,n,refs=refs,prompt=p["prompt"],output_dir=OUT)
                ledger["generated_seconds_confirmed"]+=10
                idfile=OUT/f"scene_{n}_interaction_id.txt"
                q=quality(path,10,bool(m["scenes"][n-1]["dialogue_turns"]))
                ledger["scenes"][k].update(status="generated" if not q["hard_fail"] else "technical_qa_failed",qa=q,interaction_id=idfile.read_text().strip() if idfile.exists() else None)
                save();require(not q["hard_fail"],"Generated clip failed severe technical QA; no retry")
                paths[n]=path
        ledger["stage"]="assembly";save()
        final=OUT/f"pentatoon_reel_{m['reel']}_r{m['revision']}.mp4"
        core.assemble([paths[n] for n in (1,2,3)],final,stinger_scenes=())
        q=quality(final,30,True)
        ledger["final_qa"]=q;save();require(not q["hard_fail"],"Final technical QA failed")
        ledger["stage"]="telegram_document_delivery";ledger["delivery"]="attempted_not_confirmed";save()
        core.send(final,token,chat,caption=f"Pentatoon Reel #{m['reel']} r{m['revision']} | Ready for Review")
        ledger["delivery"]="confirmed_document";ledger["status"]="complete_manual_visual_review_required";ledger["stage"]="complete";save()
    except Exception as e:
        ledger["status"]="stopped_no_automatic_retry"
        ledger["error_type"]=type(e).__name__
        for n in (1,2,3):
            f=OUT/f"scene_{n}_interaction_id.txt"
            if f.exists(): ledger["scenes"][str(n)]["interaction_id"]=f.read_text().strip()
        save()
        raise

if __name__=="__main__":
    try:
        main()
    except Exception as e:
        core.log("FAILED: "+core.redact_api_error(str(e)).replace(os.getenv("GITHUB_TOKEN") or "\0","[REDACTED]"))
        sys.exit(1)

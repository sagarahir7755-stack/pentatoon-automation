"""Reel 17+ production engine. Story-specific runner required; no calls on import."""
import reel_17_retention as retention
import prompt_hash_cache as cache
import argparse, base64, json, os, re, shutil, subprocess, sys, tempfile, time, wave
from pathlib import Path
from urllib.parse import urlparse
import requests
import generate_test_reel as core
import generate_reel_v2 as v2
import telegram_delivery_v21 as delivery
from asset_catalog import ROOT, CHARACTERS, BACKGROUNDS, WATERMARK, ROSTER, validate_catalog
from generate_test_reel import BASE, MODEL, log, checked, video_output, validate
from generate_reel_v2 import require, canonical, digest, sha, git_blob, quality, download_reuse, verify_telegram_before_generation
OUT=ROOT/"output_production_v2"
DURATIONS=(3,5,8,10)
FPS=24
RATE=48000

def payload(refs,prompt,seconds):
    require(type(seconds) is int and seconds in DURATIONS,"Unsupported planned duration")
    require(2<=len(refs)<=3 and len(set(refs))==len(refs),"Need approved visible characters and background")
    require(all(x in CHARACTERS.values() for x in refs[:-1]) and refs[-1] in BACKGROUNDS,"Unapproved references")
    require(all(x.is_file() and not x.is_symlink() for x in refs),"Unreadable reference")
    return {"model":MODEL,"input":[core.image_part(x) for x in refs]+[{"type":"text","text":prompt}],"store":True,"background":False,
            "response_format":{"type":"video","duration":f"{seconds}s","aspect_ratio":"9:16","resolution":"720p","delivery":"uri"}}

def plan(path):
    require(path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(ROOT/"reels"),"Committed story manifest required")
    m=json.loads(path.read_text(encoding="utf-8"))
    require(m["schema_version"]==3 and m["reel"]>=8 and m["revision"]>=1 and m["status"]=="approved_story_pending_paid_confirmation","Invalid cinematic manifest")
    require(m["model"]==MODEL and m["aspect_ratio"]=="9:16" and m["resolution"]=="720p" and m["fps"]==24,"Model/format mismatch")
    validate_catalog()
    cast=m["cast"]
    require(cast==["kenowins","seminobren","kodibhai","pankwa"] and all(x in CHARACTERS for x in cast),"Locked Reel 11 four-character story cast required")
    profiles=json.loads((ROOT/"character_profiles.json").read_text())["characters"]
    require(set(profiles)==set(CHARACTERS) and set(m["cast_direction"])==set(cast),"Profile roster mismatch")
    bg=ROOT/m["background"]
    require(bg in BACKGROUNDS and m["watermark"]=="assets/logo.png" and git_blob(WATERMARK)==m["watermark_git_blob"],"Background or logo mismatch")
    require(isinstance(m["object_inventory"],dict) and all(isinstance(x,str) and x.strip() for x in m["object_inventory"].values()),"Object inventory missing")
    require(m.get("estimated_usd_per_generated_second") is None or (0<=m["estimated_usd_per_generated_second"]<=100 and m.get("rate_source")),"Invalid rate")
    shots=m["scenes"]; plans=[]; t=0; prev=None
    require(len(shots)>=1,"At least one shot required")
    for i,s in enumerate(shots,1):
        d=s["seconds"]; vis=s["visible"]
        require(type(d) is int and d in DURATIONS and s["number"]==i and s["start"]==t and s["end"]==t+d,"Shot timecode mismatch")
        require(len(vis) in (1,2) and len(set(vis))==len(vis) and set(vis)<=set(cast) and set(s["offscreen"])==set(cast)-set(vis),"Invalid visible cast")
        refs=[CHARACTERS[x] for x in vis]+[bg]
        require(s["references"]==[{"path":x.relative_to(ROOT).as_posix(),"git_blob":git_blob(x)} for x in refs],"Shot reference hash mismatch")
        for st in (s["opening"],s["closing"]):
            require(set(st["characters"])==set(cast) and set(st["objects"])=={"ground","wardrobe","dust","stars","steam"},"Incomplete world state")
            for v in st["characters"].values():
                require(all(isinstance(v.get(k),str) and v[k].strip() for k in ("position","pose","hands","gaze","expression","effects")),"Incomplete character state")
        require(prev is None or prev==s["opening"],"World-state boundary mismatch")
        prev=s["closing"]
        e=0
        for b in s["beats"]:
            require(b["start"]==e and e<b["end"]<=d and set(b["characters"])==set(cast),"Invalid beat coverage/ownership")
            require(all(isinstance(x,str) and x.strip() for x in (*b["characters"].values(),b["sound"],b["objects"])) and type(b["impact"]) is bool,"Incomplete activity")
            for x in s["offscreen"]:
                require("OFFSCREEN" in b["characters"][x],"Offscreen lock missing")
            e=b["end"]
        require(e==d,"Beats must cover entire shot")
        e=0
        for x in s["dialogue_turns"]:
            require(e<=x["start"]<x["end"]<=d and x["speaker"] in vis and x["listener"] in cast and x["listener"]!=x["speaker"],"Invalid dialogue turn")
            require(x["text"].strip() and x["delivery"].strip() and len(x["text"].split())/(x["end"]-x["start"])<=4.5,"Dialogue too fast or missing")
            require(not any(b["impact"] and b["start"]<x["end"] and b["end"]>x["start"] for b in s["beats"]),"Impact overlaps dialogue")
            e=x["end"]
        vocal=s.get("vocal_intervals",[])
        e=0
        for x in vocal:
            require(e<=x["start"]<x["end"]<=d and x["character"] in vis and x["type"] in ("humming","short laugh","laugh"),"Invalid nonverbal audio cue")
            require(not any(z["start"]<x["end"] and z["end"]>x["start"] for z in s["dialogue_turns"]),"Nonverbal audio overlaps dialogue")
            e=x["end"]
        require(len({x["speaker"] for x in s["dialogue_turns"]})<=1 or (i==9 and [x["speaker"] for x in s["dialogue_turns"]]==cast[2:]),"Only cameo may have two sequential speakers")
        for x in vocal:
            require(not x.get("together_with") or (i==9 and x["type"]=="laugh" and x["character"]==cast[2] and x["together_with"]==cast[3]),"Only final approved joint wordless laugh")
        visible_profiles={x:{"profile":profiles[x],"direction":m["cast_direction"][x]} for x in vis}
        prompt=(f"Exactly {d} seconds, vertical 9:16 720p. Original stylized 3D cartoon family comedy, harmless exaggerated non-graphic action. "
                "One continuous shot; editorial cuts ONLY between clips. No camera gaze, no fourth wall. Look toward partner or assigned action target. "
                "Preserve reference identity, complete original outfit, accessories, scale and environment. Only assigned speaker moves lips for speech; explicitly timed original wordless hum or laugh is allowed; no overlapping speech; only explicitly approved final cameo joint wordless laughter may overlap. No extra dialogue, speaker or activity swap, no instrumental music in generated shots. "
                "No additional people, text, logos, prop invention, morphing, duplication, missing limbs, teleportation, unplanned camera changes or realistic injury. All roles are original fictional cartoon characters; use only supplied approved references. "
                f"Only these characters visible: {', '.join(vis)}. Off-screen characters must NEVER appear, including reflections. "
                "Reference order: "+", ".join(x.name for x in refs)+". Same world geography, screen direction, lighting and wardrobe across planned cuts. "
                "Exact local timing, execute all actions and reactions as written, no improvisation. "
                +"\nVISIBLE CHARACTER PROFILES: "+canonical(visible_profiles).decode()
                +"\nOBJECT INVENTORY: "+canonical(m["object_inventory"]).decode()
                +"\nCAMERA: "+s["camera"]+"\nPURPOSE: "+s["purpose"]
                +"\nOPENING WORLD STATE (offscreen characters remain outside frame): "+canonical(s["opening"]).decode()
                +"\nEXACT DIALOGUE: "+canonical(s["dialogue_turns"]).decode()
                +"\nTIMED NONVERBAL VOCALS (wordless humming/laugh only where assigned; together_with denotes explicitly approved joint wordless laugh): "+canonical(vocal).decode()
                +"\nTIMED ACTIVITY/REACTIONS: "+canonical(s["beats"]).decode()
                +"\nCLOSING WORLD STATE: "+canonical(s["closing"]).decode())
        body=payload(refs,prompt,d)
        require(len(body["input"])==len(vis)+2 and body["response_format"]["duration"]==f"{d}s","Payload mismatch")
        fp=digest(canonical({"prompt":prompt,"refs":s["references"],"format":body["response_format"],"model":MODEL,"runner_sha":sha(Path(__file__)),"core_sha":sha(ROOT/"generate_test_reel.py")}))
        plans.append({"number":i,"seconds":d,"refs":refs,"prompt":prompt,"fingerprint":fp,"has_dialogue":bool(s["dialogue_turns"] or vocal)})
        t+=d
    require(t==m["total_seconds"],"Declared timeline duration mismatch")
    require(any(p["has_dialogue"] for p in plans),"No dialogue")
    reuse=m.get("reuse",{})
    require(isinstance(reuse,dict) and set(reuse)<={str(p["number"]) for p in plans},"Invalid reuse map")
    return m,plans

def generate(session,number,refs,prompt,output_dir,clip_seconds):
    body=payload(refs,prompt,clip_seconds)

    log(f"Scene {number}: {len(refs)} image references, {clip_seconds}s, 9:16, 720p")
    log(f"Scene {number}: {MODEL}; submitting one paid generation request; no automatic POST retry")
    res = checked(session.post(BASE+"/interactions", json=body, timeout=(30,900), allow_redirects=False), f"Scene {number} create").json()
    iid = res.get("id")
    if iid:
        (output_dir / f"scene_{number}_interaction_id.txt").write_text(iid+"\n", encoding="utf-8")
        log(f"Scene {number}: interaction {iid}")
    deadline = time.monotonic()+900
    while res.get("status") in ("in_progress","queued","pending","running"):
        if not iid or time.monotonic()>deadline:
            raise RuntimeError(f"Scene {number}: interaction polling timed out")
        time.sleep(10)
        res = checked(session.get(BASE+"/interactions/"+iid,timeout=60), f"Scene {number} poll").json()
    if res.get("status") not in (None,"completed"):
        raise RuntimeError(f"Scene {number}: interaction status {res.get('status')}")
    part = video_output(res)
    path = output_dir / f"scene_{number}_raw.mp4"
    if part.get("data"):
        path.write_bytes(base64.b64decode(part["data"], validate=True))
    elif part.get("uri"):
        uri = part["uri"]
        parsed = urlparse(uri)
        if parsed.scheme and (parsed.scheme != "https" or parsed.hostname != "generativelanguage.googleapis.com"):
            raise RuntimeError("Unexpected output URI host")
        match = re.search(r"(?:^|/)files/([A-Za-z0-9_-]+)", parsed.path)
        if not match:
            raise RuntimeError("Unexpected output file identifier")
        name = match.group(1)
        deadline = time.monotonic()+600
        while True:
            meta = checked(session.get(BASE+"/files/"+name,timeout=60),f"Scene {number} file status").json()
            state = meta.get("state")
            if state == "ACTIVE":
                break
            if state == "FAILED" or time.monotonic()>deadline:
                raise RuntimeError(f"Scene {number}: output file {state}, or timed out")
            time.sleep(5)
        with checked(session.get(BASE+"/files/"+name+":download",params={"alt":"media"},stream=True,timeout=(30,300)),f"Scene {number} download") as response:
            with path.open("wb") as f:
                for chunk in response.iter_content(1024*1024):
                    f.write(chunk)
    else:
        raise RuntimeError(f"Scene {number}: no video output (possibly filtered or unsupported)")
    validate(path,clip_seconds)
    return path

def ff(*args):
    core.run("ffmpeg","-nostdin","-y","-hide_banner","-loglevel","error",*args)

def exact(path,total):
    core.validate(path,total)
    info=core.inspect(path)
    v=next(s for s in info["streams"] if s["codec_type"]=="video")
    require((v["width"],v["height"],v["r_frame_rate"],int(v["nb_frames"]))==(720,1280,"24/1",total*FPS),"Wrong geometry or frame count")
    require(abs(float(info["format"]["duration"])-total)<=.05,"Final duration mismatch")
    require(all(abs(float(s["duration"])-total)<=.05 for s in info["streams"] if s["codec_type"] in ("video","audio")),"Stream duration mismatch")

def assemble(paths,durations,final,logo=WATERMARK):
    require(len(paths)==len(durations) and all(d in DURATIONS for d in durations),"Assembly length mismatch")
    work=final.parent; total=sum(durations); vids=[]
    wav=work/"final_audio.wav"
    with wave.open(str(wav),"wb") as out:
        out.setparams((2,2,RATE,0,"NONE","not compressed"))
        for i,(path,d) in enumerate(zip(paths,durations),1):
            core.validate(path,d)
            v=work/f"shot_{i}_video.mp4"; a=work/f"shot_{i}_audio.pcm"
            vf="scale=720:1280:force_original_aspect_ratio=decrease,pad=720:1280:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=24,tpad=stop_mode=clone:stop_duration=0.25"
            ff("-i",path,"-map","0:v:0","-an","-vf",vf,"-frames:v",str(d*FPS),"-c:v","libx264","-threads","2","-preset","veryfast","-crf","20","-pix_fmt","yuv420p",v)
            vi=core.inspect(v)["streams"][0]
            require(int(vi["nb_frames"])==d*FPS,"Normalized shot frame count mismatch")
            ff("-i",path,"-map","0:a:0","-vn","-t",str(d),"-ar",str(RATE),"-ac","2","-c:a","pcm_s16le","-f","s16le",a)
            count=d*RATE*4; raw=a.read_bytes()[:count]; out.writeframes(raw.ljust(count,b"\0")); a.unlink()
            vids.append(v)
    manifest=work/"concat.txt"
    manifest.write_text("".join(f"file '{v.name}'\nduration {d:.3f}\n" for v,d in zip(vids,durations)),encoding="utf-8")
    graph="[1:v]format=rgba,scale=96:96:force_original_aspect_ratio=decrease[logo];[0:v][logo]overlay=x=48:y=180:eof_action=repeat:repeatlast=1:shortest=0,format=yuv420p[v]"
    ff("-filter_complex_threads","1","-f","concat","-safe","1","-i",manifest,"-i",logo,"-i",wav,"-filter_complex",graph,"-map","[v]","-map","2:a:0","-t",str(total),"-c:v","libx264","-threads","2","-preset","veryfast","-crf","20","-pix_fmt","yuv420p","-c:a","aac","-ar","48000","-ac","2","-b:a","128k","-movflags","+faststart",final)
    exact(final,total)
    (work/"continuity_report.json").write_text(json.dumps({"cuts":"planned hard movie cuts, no fades or overlap","durations":durations,"total_seconds":total,"frames":total*FPS,"semantic_review":"required"},indent=2))

def local_assembly_check(durations):
    # Synthetic local fixtures only, no Google or Telegram call, no retained fake production clips.
    with tempfile.TemporaryDirectory() as tmp:
        work=Path(tmp); paths=[]
        for i,d in enumerate(durations,1):
            f=work/f"fixture_{i}.mp4"
            ff("-f","lavfi","-i","testsrc2=size=180x320:rate=24","-f","lavfi","-i",f"sine=frequency={300+i*100}:sample_rate=48000","-t",str(d),"-c:v","libx264","-threads","2","-pix_fmt","yuv420p","-c:a","aac",f)
            paths.append(f)
        assemble(paths,durations,work/"fixture_final.mp4")
    log("CINEMATIC_LOCAL_ASSEMBLY_OK: synthetic media only")

def deliver_uploaded_artifact(manifest_path,artifact_url,session=None):
    """Reel 21+ only: same approved run, after final artifact upload succeeded."""
    require(os.getenv('REEL_PRO_APPROVED')=='true' and os.getenv('GITHUB_EVENT_NAME')=='workflow_dispatch'
            and os.getenv('GITHUB_RUN_ATTEMPT')=='1' and os.getenv('GITHUB_REF')=='refs/heads/main',
            'Fresh manual approval and current main run required')
    path=Path(manifest_path).resolve()
    require(path.is_relative_to(ROOT/'reels') and path.is_file(),'Committed story manifest required')
    manifest=json.loads(path.read_text(encoding='utf-8'))
    require(manifest['reel']>=21,'Artifact-only text delivery is Reel 21+')
    ledger_path=OUT/'production_ledger.json'
    ledger=json.loads(ledger_path.read_text(encoding='utf-8'))
    rendered=json.loads((OUT/'rendered_manifest.json').read_text(encoding='utf-8'))
    run=os.getenv('GITHUB_RUN_ID'); commit=os.getenv('GITHUB_SHA')
    delivery.artifact_download_url(artifact_url,os.getenv('GITHUB_REPOSITORY'),run)
    require(bool(commit) and ledger['run_id']==run and ledger['commit']==commit
            and ledger['manifest_sha256']==sha(path)
            and ledger['stage']=='awaiting_final_artifact_upload' and ledger['delivery']=='pending_artifact_upload'
            and ledger['status']=='final_qa_passed_artifact_pending'
            and not ledger['final_qa']['hard_fail']
            and (manifest['reel'],manifest['revision'])==(ledger['reel'],ledger['revision'])==(rendered['reel'],rendered['revision'])
            and ledger['rendered_frames']==rendered['frames']
            and ledger['rendered_seconds']==rendered['total_seconds']
            and delivery.minimal_titles(manifest)==delivery.minimal_titles(rendered),
            'Final QA/delivery ledger or manifest mismatch; no resend')
    final=OUT/f"pentatoon_reel_{manifest['reel']}_r{manifest['revision']}.mp4"
    require(final.is_file() and not final.is_symlink() and sha(final)==ledger['final_media_sha256'],
            'Final artifact media changed')
    require(not (OUT/'telegram_delivery.json').exists(),'Delivery already attempted; no automatic resend')
    from reel_17_audio import check_final
    check_final(final,rendered)
    token,chat=(core.secret(x) for x in ('TELEGRAM_TOKEN','TELEGRAM_CHAT_ID'))
    ledger.update(stage='telegram_minimal_delivery',delivery='attempted_not_confirmed',artifact_url=artifact_url)
    v2.write_json(ledger_path,ledger)
    try:
        ledger['telegram_messages']=delivery.deliver(rendered,final,OUT,token,chat,session,artifact_url=artifact_url)
        ledger.update(delivery='confirmed_minimal_package',stage='complete',status='complete_manual_visual_review_required')
    except Exception as e:
        ledger.update(status='stopped_no_automatic_retry',error_type=type(e).__name__)
        raise
    finally:
        v2.write_json(ledger_path,ledger)


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--manifest",type=Path,required=True)
    ap.add_argument("--validate-only",action="store_true")
    ap.add_argument("--approve-paid",action="store_true")
    ap.add_argument("--enable-vision-qa",action="store_true",help="Local advisory frame report only; no remote API")
    ap.add_argument("--deliver-artifact",action="store_true",help="Reel 21+ same approved run, after successful final artifact upload")
    args=ap.parse_args()
    if args.deliver_artifact:
        require(args.approve_paid and not args.validate_only and not args.enable_vision_qa,'Explicit approved delivery-only step required')
        deliver_uploaded_artifact(args.manifest,os.getenv('FINAL_ARTIFACT_URL'))
        return
    if not args.validate_only:
        require(args.approve_paid and os.getenv("GITHUB_EVENT_NAME")=="workflow_dispatch" and os.getenv("GITHUB_RUN_ATTEMPT")=="1" and os.getenv("GITHUB_REF")=="refs/heads/main","Fresh approved manual main run required")
    m,plans=plan(args.manifest)
    require(m["reel"] >= 17, "New production engine is for Reel 17 onward only")
    require(not args.enable_vision_qa or m["reel"]>=18,"Vision QA is prospective Reel 18+ only")
    retention.validate(m)
    require(not m.get("reuse"),"Use pinned prompt-hash cache, not legacy reuse")
    for p in plans: p["prompt_hash"]=cache.prompt_hash(p,MODEL)
    require(len(plans)==len(m["scenes"]) and all(p["number"]==s["number"] and p["prompt"]==s["prompt"] and p["seconds"]==s["seconds"] for p,s in zip(plans,m["scenes"])),"Cache plan must match manifest")
    delivery.messages(m)  # fail before Telegram or Google credentials/requests
    require(all(shutil.which(x) for x in ("ffmpeg","ffprobe")),"FFmpeg missing")
    OUT.mkdir(parents=True,exist_ok=True)
    v2.write_json(OUT/"manifest_snapshot.json",m)
    for p in plans:
        (OUT/f"scene_{p['number']}_prompt.txt").write_text(p["prompt"],encoding="utf-8")
    for ref in {WATERMARK,*[r for p in plans for r in p["refs"]]}:
        subprocess.run(["ffmpeg","-nostdin","-v","error","-xerror","-i",str(ref),"-frames:v","1","-f","null","-"],check=True,timeout=30)
    log("CINEMATIC_PLAN_OK: no provider requests")
    if args.validate_only:
        local_assembly_check([p["seconds"] for p in plans])
        return
    # Same job must have passed its no-credential syntax, manifest and assembly check.
    reuse=cache.prepare(m,plans,OUT)
    if "repair_only" in m:
        require(set(reuse)=={str(p["number"]) for p in plans if p["number"] not in m["repair_only"]},"Selective repair cache mismatch; no paid requests")
    rate=m.get("estimated_usd_per_generated_second")
    ledger={"schema_version":3,"reel":m["reel"],"revision":m["revision"],"title":m["title"],"story_summary":m["story_summary"],"cast":m["cast"],"model":MODEL,"run_id":os.getenv("GITHUB_RUN_ID"),"commit":os.getenv("GITHUB_SHA"),"manifest_sha256":sha(args.manifest),"planned_seconds":m["total_seconds"],"planned_new_clips":len(plans)-len(reuse),"generation_attempts":0,"attempted_seconds":0,"generated_seconds_confirmed":0,"estimated_usd_per_generated_second":rate,"estimated_attempt_cost_usd":0 if rate is not None else None,"actual_billed_usd":None,"delivery":"not_started","scenes":{str(p["number"]):{"fingerprint":p["fingerprint"],"prompt_hash":p["prompt_hash"],"seconds":p["seconds"],"status":"pending"} for p in plans}}
    def save(): v2.write_json(OUT/"production_ledger.json",ledger)
    save(); paths={}
    try:
        for p in plans:
            n=p["number"];k=str(n)
            if k not in reuse: continue
            dest=OUT/f"scene_{n}_raw.mp4"
            require(cache.sha(dest)==reuse[k]["sha256"],"Prepared cache raw changed")
            q=quality(dest,p["seconds"],p["has_dialogue"])
            ledger["scenes"][k].update(status="reused",qa=q,source_run_id=reuse[k]["run_id"],source_artifact_id=reuse[k]["artifact_id"])
            save(); require(not q["hard_fail"],"Reused clip failed QA")
            paths[n]=dest
        token,chat=(core.secret(x) for x in ("TELEGRAM_TOKEN","TELEGRAM_CHAT_ID"))
        ledger["stage"]="telegram_permission_preflight";save()
        verify_telegram_before_generation(token,chat)
        ledger["stage"]="google_generation";save()
        with requests.Session() as s:
            s.mount("https://",requests.adapters.HTTPAdapter(max_retries=0))
            if len(paths)<len(plans):
                s.headers.update({"x-goog-api-key":core.secret("GEMINI_API_KEY")})
            for p in plans:
                n=p["number"]; k=str(n); d=p["seconds"]
                if n in paths: continue
                ledger["generation_attempts"]+=1; ledger["attempted_seconds"]+=d
                ledger["estimated_attempt_cost_usd"]=round(ledger["attempted_seconds"]*rate,6) if rate is not None else None
                ledger["scenes"][k]["status"]="submission_attempted_billing_unknown";save()
                path=generate(s,n,p["refs"],p["prompt"],OUT,d)
                ledger["generated_seconds_confirmed"]+=d
                q=quality(path,d,p["has_dialogue"])
                ledger["scenes"][k].update(status="generated" if not q["hard_fail"] else "technical_qa_failed",qa=q)
                save();require(not q["hard_fail"],"Generated clip failed QA; no paid retry")
                paths[n]=path
        ledger["stage"]="assembly";save()
        final=OUT/f"pentatoon_reel_{m['reel']}_r{m['revision']}.mp4"
        rendered=assemble([paths[p["number"]] for p in plans],[p["seconds"] for p in plans],final)
        require(rendered["reel"]==m["reel"] and rendered["revision"]==m["revision"] and 0<=m["frames"]-rendered["frames"]<=18,"Rendered trim bounds")
        v2.write_json(OUT/"rendered_manifest.json",rendered)
        ledger["rendered_seconds"]=rendered["total_seconds"]; ledger["rendered_frames"]=rendered["frames"]
        q=quality(final,rendered["total_seconds"],True);ledger["final_qa"]=q;save()
        require(not q["hard_fail"],"Final technical QA failed")
        if args.enable_vision_qa:
            import pentatoon_vision_qa
            try:
                qa_report=pentatoon_vision_qa.report(final,rendered,OUT)
                ledger["vision_qa"]={"mode":qa_report["mode"],"report":"vision_qa_report.json","remote_model_enabled":False}
            except Exception as exc:
                ledger["vision_qa"]={"mode":"advisory_only","status":"report_failed_manual_review_required","error_type":type(exc).__name__}
            save()
        if m['reel']>=21:
            # The Actions artifact does not exist until the upload step finishes.
            # A later same-run, explicitly approved delivery-only step sends its URL.
            ledger.update(stage='awaiting_final_artifact_upload',delivery='pending_artifact_upload',
                          status='final_qa_passed_artifact_pending',final_media_sha256=sha(final))
            save()
            return
        ledger["stage"]="telegram_ordered_delivery";ledger["delivery"]="attempted_not_confirmed";save()
        ledger["telegram_messages"]=delivery.deliver(rendered,final,OUT,token,chat)
        ledger["delivery"]="confirmed_ordered_package";ledger["stage"]="complete";ledger["status"]="complete_manual_visual_review_required";save()
    except Exception as e:
        ledger["status"]="stopped_no_automatic_retry";ledger["error_type"]=type(e).__name__
        for p in plans:
            n=p["number"]; f=OUT/f"scene_{n}_interaction_id.txt"
            if f.exists(): ledger["scenes"][str(n)]["interaction_id"]=f.read_text().strip()
        save();raise

if __name__=="__main__":
    try:
        main()
    except Exception as e:
        core.log("FAILED: "+core.redact_api_error(str(e)).replace(os.getenv("GITHUB_TOKEN") or "\0","[REDACTED]"))
        sys.exit(1)

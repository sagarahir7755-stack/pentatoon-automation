"""Reel 8 revision 2 only. Reuse four approved raw clips from a pinned original archive.
Original cinematic runner remains byte-identical so source scene fingerprints remain valid.
"""
import hashlib, json, os, tempfile, zipfile
from pathlib import Path
from urllib.parse import urlparse
import requests
import generate_reel_cinematic as cine
import generate_test_reel as core
from generate_reel_v2 import require, digest, sha

RUN=48544443976
ARTIFACT=16405532852
ARCHIVE_SHA="03f5c0e69796eca53071a78586282eedda5c16a09e1155c82fac4514024d007d"
SOURCE_COMMIT="ac112ca92135b6eace6a8473ed0cab4d2b323215"
SOURCE=cine.ROOT/"reels/reel_8_cinematic.json"
REPAIR=cine.ROOT/"reels/reel_8_cinematic_r2.json"
CACHE={}

def check_manifest(path):
    require(Path(path).resolve()==REPAIR.resolve(),"Only fixed Reel 8 repair manifest allowed")
    original,old_plans=cine.plan(SOURCE)
    revised,plans=cine.plan(REPAIR)
    require(original["revision"]==1 and revised["revision"]==2 and original["reel"]==revised["reel"]==8,"Wrong source or revision")
    require(original["scenes"][:4]==revised["scenes"][:4],"Approved clips 1-4 changed")
    require([p["fingerprint"] for p in old_plans[:4]]==[p["fingerprint"] for p in plans[:4]],"Approved prompt fingerprint changed")
    require(set(revised["reuse"])=={"1","2","3","4"} and [p["seconds"] for p in plans]==[8,3,10,3,8,5],"Only shots 5-6 may regenerate")
    require(all(p["fingerprint"]!=q["fingerprint"] for p,q in zip(old_plans[4:],plans[4:])),"Repair prompts unchanged")
    for spec in revised["reuse"].values():
        require(spec=={"approved_for_reuse":True,"run_id":RUN,"artifact_id":ARTIFACT,"archive_sha256":ARCHIVE_SHA},"Source pin mismatch")
    return revised,plans

def load_approved():
    if CACHE: return
    token=core.secret("GITHUB_TOKEN")
    repo=os.environ["GITHUB_REPOSITORY"]
    require(repo=="sagarahir7755-stack/pentatoon-automation","Wrong repository")
    base=f"https://api.github.com/repos/{repo}/actions/artifacts/{ARTIFACT}"
    headers={"Authorization":"Bearer "+token,"Accept":"application/vnd.github+json","X-GitHub-Api-Version":"2022-11-28"}
    with requests.Session() as session:
        session.mount("https://",requests.adapters.HTTPAdapter(max_retries=0))
        response=session.get(base,headers=headers,timeout=60,allow_redirects=False)
        require(response.status_code==200,"Original artifact unavailable")
        meta=response.json()
        require(meta.get("workflow_run",{}).get("id")==RUN and meta.get("workflow_run",{}).get("head_sha")==SOURCE_COMMIT and not meta.get("expired"),"Original artifact source mismatch or expired")
        require(meta.get("digest")=="sha256:"+ARCHIVE_SHA,"Original artifact digest mismatch")
        response=session.get(base+"/zip",headers=headers,timeout=60,allow_redirects=False)
        loc=response.headers.get("Location","")
        require(response.status_code in (301,302,303,307,308) and urlparse(loc).scheme=="https","Artifact download redirect unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            archive=Path(tmp)/"source.zip"
            # No GitHub token sent to the signed blob URL.
            with requests.get(loc,stream=True,timeout=(30,120),allow_redirects=False) as res:
                require(res.status_code==200,"Artifact download failed")
                h=hashlib.sha256(); size=0
                with archive.open("wb") as f:
                    for chunk in res.iter_content(1024*1024):
                        size+=len(chunk);require(size<=350_000_000,"Artifact too large")
                        h.update(chunk);f.write(chunk)
            require(h.hexdigest()==ARCHIVE_SHA,"Downloaded original archive SHA256 mismatch")
            revised,plans=check_manifest(REPAIR)
            original=json.loads(SOURCE.read_text(encoding="utf-8"))
            with zipfile.ZipFile(archive) as z:
                def member(name,cap):
                    hits=[i for i in z.infolist() if i.filename in (name,"output_production_v2/"+name)]
                    require(len(hits)==1 and hits[0].file_size<=cap,"Missing or oversized source artifact member")
                    return z.read(hits[0])
                ledger=json.loads(member("production_ledger.json",2_000_000))
                require(ledger["reel"]==8 and ledger["revision"]==1 and str(ledger["run_id"])==str(RUN) and ledger["commit"]==SOURCE_COMMIT and ledger["delivery"]=="confirmed_document","Original ledger mismatch")
                require(ledger["manifest_sha256"]==sha(SOURCE),"Source manifest hash mismatch")
                require(json.loads(member("manifest_snapshot.json",2_000_000))==original,"Source manifest snapshot mismatch")
                pending={}
                for p in plans[:4]:
                    n=p["number"]; old=ledger["scenes"][str(n)]
                    require(old["status"]=="generated" and old["fingerprint"]==p["fingerprint"] and old["seconds"]==p["seconds"] and not old["qa"]["hard_fail"],"Original clip provenance or fingerprint mismatch")
                    raw=member(f"scene_{n}_raw.mp4",100_000_000)
                    require(digest(raw)==old["qa"]["sha256"],"Original raw clip hash mismatch")
                    pending[n]=(raw,old["qa"]["sha256"],p["fingerprint"])
                CACHE.update(pending)
    core.log("REEL8_REUSE_SOURCE_OK: original archive, ledger, four raw hashes and fingerprints verified")

def reuse_only(spec,plan,manifest,target):
    require(manifest["reel"]==8 and manifest["revision"]==2 and plan["number"] in (1,2,3,4),"Only approved shots 1-4 may reuse")
    require(spec==manifest["reuse"][str(plan["number"])],"Wrong reuse entry")
    load_approved()
    raw,h,fp=CACHE[plan["number"]]
    require(digest(raw)==h and fp==plan["fingerprint"],"Reuse cache mismatch")
    target.write_bytes(raw)
    core.log(f"Reused original clip {plan['number']}: SHA256 {h}; no Google request")

def main():
    # Validate fixed repair and unchanged fingerprints before using the original runner.
    check_manifest(REPAIR)
    original_plan=cine.plan
    def locked_plan(path):
        require(Path(path).resolve()==REPAIR.resolve(),"Only Reel 8 revision 2 allowed")
        return original_plan(path)
    cine.plan=locked_plan
    cine.download_reuse=reuse_only
    # Load source before monkey patching plan (load_approved checks both manifests).
    # Only on an explicitly approved fresh workflow run; local validation has no credentials.
    cine.plan=original_plan
    import sys
    if "--validate-only" not in sys.argv:
        require("--approve-paid" in sys.argv and os.getenv("GITHUB_EVENT_NAME")=="workflow_dispatch" and os.getenv("GITHUB_RUN_ATTEMPT")=="1" and os.getenv("GITHUB_REF")=="refs/heads/main","Fresh approved manual run required")
        load_approved()
    cine.plan=locked_plan
    cine.main()

if __name__=="__main__":
    try:
        main()
    except Exception as e:
        import sys
        core.log("FAILED: "+core.redact_api_error(str(e)).replace(os.getenv("GITHUB_TOKEN") or "\0","[REDACTED]"))
        sys.exit(1)

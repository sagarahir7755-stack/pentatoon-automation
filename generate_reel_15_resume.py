"""Reel 15 R2: seven verified reused clips, pending scenes 8-11 only."""
import hashlib
import re
import json
import os
import shutil
import sys
import zipfile
from pathlib import Path
from urllib.parse import urlparse
import requests
import generate_reel_15 as original
import generate_reel_delivery_engine as cin
import telegram_delivery
import reel_15_polish as polish

ROOT = original.ROOT
MANIFEST = ROOT/'reels/reel_15_resume.json'
SOURCE = {'run_id':49559485363,'artifact_id':16888617278,'head_sha':'a55a48a52e1d8709fe13f6a7790a94cff70bee54','zip_sha256':'1ae0ebb457c6e5ee05447d859d2e968ca1d14e4ae5151d3e8e608af5abff8fc2','reuse_scenes':[1,2,3,4,5,6,7],'generate_scenes':[8,9,10,11]}
REPO='sagarahir7755-stack/pentatoon-automation'
GOOD = {1,2,3,4,5,6,7}
BAD = {8,9,10,11}
require=cin.require
ORIGINAL_GENERATE=cin.generate
STORY=None
VERIFIED={}
SUBMITTED=set()

def source_dir():
    return Path(os.environ.get('RUNNER_TEMP',ROOT/'resume_local'))/'reel15_r2_source'

def file_sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''): h.update(chunk)
    return h.hexdigest()

def fetch_source():
    """Read-only GitHub access, no provider or Telegram credentials."""
    require(os.environ.get('GITHUB_REPOSITORY')==REPO,'Wrong repository')
    token=os.environ['GITHUB_TOKEN']
    base=f'https://api.github.com/repos/{REPO}/actions/artifacts/{SOURCE["artifact_id"]}'
    headers={'Authorization':'Bearer '+token,'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28'}
    folder=source_dir(); folder.mkdir(parents=True,exist_ok=True)
    with requests.Session() as client:
        client.mount('https://',requests.adapters.HTTPAdapter(max_retries=0))
        response=client.get(base,headers=headers,timeout=45,allow_redirects=False)
        require(response.status_code==200,'Source artifact metadata unavailable')
        meta=response.json(); run=meta.get('workflow_run',{})
        require(meta['id']==SOURCE['artifact_id'] and not meta['expired'] and meta['name']==f'pentatoon-v2-{SOURCE["run_id"]}' and run['id']==SOURCE['run_id'] and run['head_sha']==SOURCE['head_sha'] and meta['digest']=='sha256:'+SOURCE['zip_sha256'],'Source artifact provenance mismatch')
        response=client.get(base+'/zip',headers=headers,timeout=45,allow_redirects=False)
        location=response.headers.get('Location','')
        require(response.status_code in (301,302,303,307,308) and urlparse(location).scheme=='https','Artifact download unavailable')
        archive=folder/'source.zip'
        # No GitHub token attached to temporary signed artifact URL.
        with requests.get(location,stream=True,timeout=(30,120),allow_redirects=False) as download:
            require(download.status_code==200,'Artifact download failed')
            size=0
            with archive.open('wb') as out:
                for chunk in download.iter_content(1024*1024):
                    size+=len(chunk); require(size<=350_000_000,'Unexpected archive size'); out.write(chunk)
        require(size==meta['size_in_bytes'] and file_sha(archive)==SOURCE['zip_sha256'],'Artifact ZIP integrity mismatch')
    print('REEL15_SOURCE_ARCHIVE_SHA256_OK',flush=True)

def member(z,name):
    candidates=[x for x in z.infolist() if x.filename in (name,'output_production_v2/'+name)]
    require(len(candidates)==1 and not candidates[0].is_dir() and candidates[0].file_size<=100_000_000,'Missing or invalid artifact member: '+name)
    return z.read(candidates[0])

def fingerprint(scene,refs,runner_path):
    body=original.payload(refs,scene['prompt'],scene['seconds'])
    return cin.digest(cin.canonical({'prompt':scene['prompt'],'refs':[{'path':p.relative_to(ROOT).as_posix(),'sha256':cin.sha(p)} for p in refs],'format':body['response_format'],'runner':cin.sha(runner_path),'engine':cin.sha(Path(cin.__file__))}))

LINE='Oho, aa gaye gaon ke sabse bade pehlwan! Ka re Romanwa, aaj teri bhi chhutti kar doon ka? Hehehehe!'

def verify_source(old,plans):
    folder=source_dir(); archive=folder/'source.zip'
    require(archive.is_file() and file_sha(archive)==SOURCE['zip_sha256'],'Missing or changed pinned source artifact')
    with zipfile.ZipFile(archive) as z:
        saved=json.loads(member(z,'manifest_snapshot.json'))
        require(saved==old,'Source manifest snapshot mismatch')
        ledger=json.loads(member(z,'production_ledger.json'))
        require(str(ledger['run_id'])==str(SOURCE['run_id']) and ledger['commit']==SOURCE['head_sha'] and ledger['reel']==15 and ledger['revision']==1 and ledger['manifest_sha256']==cin.sha(original.MANIFEST),'Source ledger mismatch')
        require(ledger['generation_attempts']==8 and ledger['generated_seconds_confirmed']==40 and ledger['delivery']=='not_started' and ledger['status']=='stopped_no_automatic_retry','Unexpected source production state')
        require(ledger['scenes']['8']['status']=='submission_attempted_billing_unknown' and all(ledger['scenes'][str(n)]['status']=='pending' for n in (9,10,11)),'Unexpected pending scene state')
        verified={}
        for p in plans[:7]:
            n=p['number']; k=str(n); item=ledger['scenes'][k]; qa=item['qa']
            require(item['status']=='generated' and item['fingerprint']==p['fingerprint'] and item['seconds']==p['seconds'] and not qa['hard_fail'],'Source scene ledger mismatch '+k)
            raw=member(z,f'scene_{n}_raw.mp4')
            require(hashlib.sha256(raw).hexdigest()==qa['sha256'],'Source raw SHA mismatch '+k)
            target=folder/f'scene_{n}_raw.mp4'; target.write_bytes(raw)
            checked=cin.quality(target,p['seconds'],p['has_dialogue'])
            require(not checked['hard_fail'] and checked['sha256']==qa['sha256'],'Source media QA failed '+k)
            verified[k]={'run_id':SOURCE['run_id'],'artifact_id':SOURCE['artifact_id'],'sha256':qa['sha256'],'approved_for_reuse':True,'fingerprint':p['fingerprint']}
    require(set(verified)=={str(n) for n in GOOD},'All seven approved clips required')
    print('REEL15_R2_SOURCE_SEVEN_SHA256_AND_MEDIA_QA_OK',flush=True)
    return verified

def plan(path):
    global STORY,VERIFIED
    require(Path(path).resolve()==MANIFEST,'Resume manifest only')
    old,plans=original.plan(original.MANIFEST)
    m=json.loads(MANIFEST.read_text(encoding='utf-8'))
    require(m['revision']==2 and m['status']=='resume_pending_8_11_manual_only' and m['resume_source']==SOURCE and m['production_hold']=={'active':False,'authorization':'four_pending_reel15_r2_manual_only','prior_billing_reconciled':False},'Resume scope')
    ignored={'revision','status','resume_source','production_hold','scenes'}
    require({k:v for k,v in m.items() if k not in ignored}=={k:v for k,v in old.items() if k not in ignored},'Unrelated settings changed')
    for n in GOOD|{10,11}:
        require(m['scenes'][n-1]==old['scenes'][n-1],'Locked scene changed '+str(n))
    for n in (8,9):
        s=m['scenes'][n-1]; previous=old['scenes'][n-1]
        editable={'camera','opening','closing','beats','prompt','dialogue_turns'}
        require({k:v for k,v in s.items() if k not in editable}=={k:v for k,v in previous.items() if k not in editable},'Cast/reference/timing changed')
        require(s['visible']==['romanbhau','bumbaga'] and s['references']==['characters/romanbhau.png','characters/bumbaga.png',m['background']] and original.EMPTY in s['prompt'],'Two character cap')
    s=m['scenes'][7]
    require(s['dialogue_turns']==[{'speaker':'bumbaga','text':LINE,'start':0.5,'end':6.8}] and LINE in s['prompt'] and not re.search(r'\b(fight|confrontation|beat|attack)\b',s['prompt'],re.I),'Revised dialogue and banter required')
    require(m['scenes'][8]['dialogue_turns']==[],'Scene9 action only')
    telegram_delivery.messages(m)
    VERIFIED=verify_source(old,plans)
    for n in BAD:
        s=m['scenes'][n-1]; p=plans[n-1]
        p['prompt']=s['prompt']; p['fingerprint']=fingerprint(s,p['refs'],Path(__file__))
    m['reuse']=VERIFIED
    STORY=m; original.STORY=m
    return m,plans

def reuse_only(spec,p,m,dest):
    k=str(p['number'])
    require(k in VERIFIED and spec==VERIFIED[k] and p['fingerprint']==spec['fingerprint'],'Unverified reuse forbidden')
    source=source_dir()/f'scene_{k}_raw.mp4'
    require(file_sha(source)==spec['sha256'],'Source changed before copy')
    shutil.copyfile(source,dest)
    require(file_sha(dest)==spec['sha256'],'Copied clip hash mismatch')

def generate_selective(session,number,refs,prompt,output_dir,clip_seconds):
    require(number in BAD and number==8+len(SUBMITTED) and number not in SUBMITTED and STORY and set(VERIFIED)=={str(n) for n in GOOD},'Only pending scenes 8,9,10,11 once each in order')
    s=STORY['scenes'][number-1]
    require(clip_seconds==s['seconds'] and prompt==s['prompt'] and refs==[ROOT/p for p in s['references']],'Repair payload mismatch')
    require(all((Path(output_dir)/f'scene_{n}_raw.mp4').is_file() and file_sha(Path(output_dir)/f'scene_{n}_raw.mp4')==VERIFIED[str(n)]['sha256'] for n in GOOD),'Seven verified reused clips required before generation')
    SUBMITTED.add(number)
    return ORIGINAL_GENERATE(session,number,refs,prompt,output_dir,clip_seconds)

def assemble(paths,durations,final,logo=cin.WATERMARK):
    require(STORY is not None and list(durations)==original.DURATIONS and SUBMITTED==BAD,'Four pending clips must be complete')
    return polish.assemble(cin,STORY,paths,durations,Path(final),logo)

def fixture(durations):
    # Exercise the exact final-video extraction on the local synthetic assembly.
    real=polish.assemble
    def with_frames(engine,story,paths,durations,final,logo):
        real(engine,story,paths,durations,final,logo)
        telegram_delivery.keyframe_mock_check(story,final,Path(final).parent)
    polish.assemble=with_frames
    try: polish.fixture_check(cin,STORY,durations)
    finally: polish.assemble=real

def main():
    if sys.argv[1:]==['--fetch-source']:
        try: fetch_source()
        except Exception: raise RuntimeError('Read-only pinned Reel15 artifact fetch failed; no paid request') from None
        return
    if '--approve-paid' in sys.argv:
        require(os.getenv('REEL15_RESUME_APPROVED')=='true','Fresh manual approval required')
    cin.plan=plan
    cin.payload=original.payload
    cin.download_reuse=reuse_only
    cin.generate=generate_selective
    cin.assemble=assemble
    cin.local_assembly_check=fixture
    cin.main()

if __name__=='__main__':
    try: main()
    except Exception as e:
        cin.log('FAILED: '+cin.core.redact_api_error(str(e)).replace(os.getenv('GITHUB_TOKEN') or '\0','[REDACTED]'))
        sys.exit(1)

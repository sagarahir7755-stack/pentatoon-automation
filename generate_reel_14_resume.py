"""Reel 14 R3: verified original artifact reuse, one revised scene only."""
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
import generate_reel_14 as original
import generate_reel_delivery_engine as cin
import telegram_delivery
import reel_14_polish as polish

ROOT = original.ROOT
MANIFEST = ROOT/'reels/reel_14_resume.json'
SOURCE = {'run_id':49472753146,'artifact_id':16847394548,'head_sha':'1c0bf3c393e087b93215708e54458d3e6103f319','zip_sha256':'8f92c97acc45f680068cf7c383bf1fa66769b8e3a8e2f0dbdc124469254b27f8','reuse_scenes':list(range(1,10)),'generate_scene':10}
REPO='sagarahir7755-stack/pentatoon-automation'
LINE='Achha hua maine Rollinwa ka saath chhod diya, warna mere saath bhi yahi hota, hehehe!'
require=cin.require
ORIGINAL_GENERATE=cin.generate
STORY=None
VERIFIED={}
SUBMITTED=False

def source_dir():
    return Path(os.environ.get('RUNNER_TEMP',ROOT/'resume_local'))/'reel14_source'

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
                    size+=len(chunk); require(size<=100_000_000,'Unexpected archive size'); out.write(chunk)
        require(size==meta['size_in_bytes'] and file_sha(archive)==SOURCE['zip_sha256'],'Artifact ZIP integrity mismatch')
    print('REEL14_SOURCE_ARCHIVE_SHA256_OK',flush=True)

def member(z,name):
    candidates=[x for x in z.infolist() if x.filename in (name,'output_production_v2/'+name)]
    require(len(candidates)==1 and not candidates[0].is_dir() and candidates[0].file_size<=100_000_000,'Missing or invalid artifact member: '+name)
    return z.read(candidates[0])

def verify_source(old,plans):
    folder=source_dir(); archive=folder/'source.zip'
    require(archive.is_file() and file_sha(archive)==SOURCE['zip_sha256'],'Missing or changed pinned artifact')
    with zipfile.ZipFile(archive) as z:
        saved=json.loads(member(z,'manifest_snapshot.json'))
        ledger=json.loads(member(z,'production_ledger.json'))
        require(saved==old,'Source manifest snapshot mismatch')
        require(str(ledger['run_id'])==str(SOURCE['run_id']) and ledger['commit']==SOURCE['head_sha'] and ledger['reel']==14 and ledger['revision']==1 and ledger['manifest_sha256']==cin.sha(original.MANIFEST),'Source ledger mismatch')
        require(ledger['generation_attempts']==10 and ledger['generated_seconds_confirmed']==62 and ledger['delivery']=='not_started' and ledger['status']=='stopped_no_automatic_retry','Unexpected source production state')
        require(ledger['scenes']['10']['status']=='submission_attempted_billing_unknown','Source scene10 was not a failed submission')
        verified={}
        for p in plans[:9]:
            n=p['number']; k=str(n); item=ledger['scenes'][k]; qa=item['qa']
            require(item['status']=='generated' and item['fingerprint']==p['fingerprint'] and item['seconds']==p['seconds'] and not qa['hard_fail'],'Source scene ledger mismatch '+k)
            raw=member(z,f'scene_{n}_raw.mp4')
            require(hashlib.sha256(raw).hexdigest()==qa['sha256'],'Source raw SHA mismatch '+k)
            target=folder/f'scene_{n}_raw.mp4'; target.write_bytes(raw)
            checked=cin.quality(target,p['seconds'],p['has_dialogue'])
            require(not checked['hard_fail'] and checked['sha256']==qa['sha256'],'Source media QA failed '+k)
            verified[k]={'run_id':SOURCE['run_id'],'artifact_id':SOURCE['artifact_id'],'sha256':qa['sha256'],'approved_for_reuse':True,'fingerprint':p['fingerprint']}
    require(set(verified)=={str(n) for n in range(1,10)},'All nine source clips required')
    print('REEL14_SOURCE_NINE_SHA256_AND_MEDIA_QA_OK',flush=True)
    return verified

def plan(path):
    global STORY,VERIFIED
    require(Path(path).resolve()==MANIFEST,'Resume manifest only')
    old,plans=original.plan(original.MANIFEST)
    m=json.loads(MANIFEST.read_text(encoding='utf-8'))
    require(m['revision']==3 and m['status']=='resume_scene10_manual_only' and m['resume_source']==SOURCE and m['production_hold']=={'active':False,'authorization':'one_revised_scene10_r3_manual_only','prior_billing_reconciled':False},'Resume scope lock')
    require(m['scenes'][:9]==old['scenes'][:9],'Scenes 1-9 changed')
    ignored={'revision','status','resume_source','production_hold','scenes'}
    require({k:v for k,v in m.items() if k not in ignored}=={k:v for k,v in old.items() if k not in ignored},'Unrelated production configuration changed')
    s=m['scenes'][9]; prev=old['scenes'][9]
    for k in ('number','seconds','start','end','visible','offscreen','references','camera','closing','vocal_intervals','impact_intervals'):
        require(s[k]==prev[k],'Cameo timing/cast changed '+k)
    require(s['dialogue_turns']==[{'speaker':'pankwa','text':LINE,'start':0.2,'end':6.2}] and LINE in s['prompt'] and original.EMPTY in s['prompt'],'Revised exact dialogue/background required')
    require(not re.search(r'\b(gang|fight|slap|beat|hit|chase|angry|revenge|attack|violence|threats?|conflict)\b',s['prompt'],re.I),'Scene 10 must be a cheerful conversation')
    telegram_delivery.messages(m)
    VERIFIED=verify_source(old,plans)
    refs=[ROOT/p for p in s['references']]
    body=original.payload(refs,s['prompt'],s['seconds'])
    fingerprint=cin.digest(cin.canonical({'prompt':s['prompt'],'refs':[{'path':p.relative_to(ROOT).as_posix(),'sha256':cin.sha(p)} for p in refs],'format':body['response_format'],'runner':cin.sha(Path(__file__)),'engine':cin.sha(Path(cin.__file__))}))
    plans[9]={'number':10,'seconds':8,'refs':refs,'prompt':s['prompt'],'fingerprint':fingerprint,'has_dialogue':True}
    m['reuse']=VERIFIED
    STORY=m
    original.STORY=m
    return m,plans

def reuse_only(spec,p,m,dest):
    k=str(p['number'])
    require(k in VERIFIED and spec==VERIFIED[k] and p['fingerprint']==spec['fingerprint'],'Unverified reuse forbidden')
    source=source_dir()/f'scene_{k}_raw.mp4'
    require(file_sha(source)==spec['sha256'],'Source changed before copy')
    shutil.copyfile(source,dest)
    require(file_sha(dest)==spec['sha256'],'Copied clip hash mismatch')

def generate_only_10(session,number,refs,prompt,output_dir,clip_seconds):
    global SUBMITTED
    require(not SUBMITTED and number==10 and clip_seconds==8 and STORY and prompt==STORY['scenes'][9]['prompt'] and len(VERIFIED)==9,'Only one new revised scene10 allowed')
    require(all((Path(output_dir)/f'scene_{n}_raw.mp4').is_file() and file_sha(Path(output_dir)/f'scene_{n}_raw.mp4')==VERIFIED[str(n)]['sha256'] for n in range(1,10)),'Nine verified reused clips required before any generation')
    SUBMITTED=True
    return ORIGINAL_GENERATE(session,number,refs,prompt,output_dir,clip_seconds)

def assemble(paths,durations,final,logo=cin.WATERMARK):
    require(STORY is not None and list(durations)==original.DURATIONS,'Timeline lock')
    return polish.assemble(cin,STORY,paths,durations,Path(final),logo)

def fixture(durations):
    polish.fixture_check(cin,STORY,durations)

def main():
    if sys.argv[1:]==['--fetch-source']:
        try: fetch_source()
        except Exception: raise RuntimeError('Read-only pinned artifact fetch failed; no paid request') from None
        return
    if '--approve-paid' in sys.argv:
        require(os.getenv('REEL14_RESUME_APPROVED')=='true','Fresh manual approval required')
    cin.plan=plan
    cin.payload=original.payload
    cin.download_reuse=reuse_only
    cin.generate=generate_only_10
    cin.assemble=assemble
    cin.local_assembly_check=fixture
    cin.main()

if __name__=='__main__':
    try: main()
    except Exception as e:
        cin.log('FAILED: '+cin.core.redact_api_error(str(e)).replace(os.getenv('GITHUB_TOKEN') or '\0','[REDACTED]'))
        sys.exit(1)

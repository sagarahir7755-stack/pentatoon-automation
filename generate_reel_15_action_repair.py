"""Reel 15 R3: seven verified reused clips, four action repairs only."""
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
import generate_reel_15_resume as prior
import action_speed as speed
from types import SimpleNamespace
import generate_reel_delivery_engine as cin
import telegram_delivery
import reel_15_r3_polish as polish

ROOT = original.ROOT
MANIFEST = ROOT/'reels/reel_15_action_repair.json'
SOURCE = {'run_id':49563349516,'artifact_id':16892702968,'head_sha':'c68d444c91da6b77a47fd0e828e293e6dbf79a8b','zip_sha256':'53303faa62227290b4f516512127a2db97bfe0a869322bac2a0d754723e2c7b3','reuse_scenes':[2,4,5,7,8,10,11],'generate_scenes':[1,3,6,9]}
REPO='sagarahir7755-stack/pentatoon-automation'
GOOD = {2,4,5,7,8,10,11}
BAD = {1,3,6,9}
require=cin.require
ORIGINAL_GENERATE=cin.generate
STORY=None
VERIFIED={}
SUBMITTED=set()

def source_dir():
    return Path(os.environ.get('RUNNER_TEMP',ROOT/'resume_local'))/'reel15_r3_source'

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

def verify_source(old,plans):
    folder=source_dir(); archive=folder/'source.zip'
    require(archive.is_file() and file_sha(archive)==SOURCE['zip_sha256'],'Missing or changed R2 source artifact')
    with zipfile.ZipFile(archive) as z:
        saved=json.loads(member(z,'manifest_snapshot.json'))
        saved_reuse=saved.pop('reuse',None)
        require(saved==old and set(saved_reuse or {})=={str(n) for n in range(1,8)},'R2 source manifest snapshot mismatch')
        ledger=json.loads(member(z,'production_ledger.json'))
        require(str(ledger['run_id'])==str(SOURCE['run_id']) and ledger['commit']==SOURCE['head_sha'] and ledger['reel']==15 and ledger['revision']==2 and ledger['manifest_sha256']==cin.sha(prior.MANIFEST),'R2 source ledger mismatch')
        require(ledger['generation_attempts']==4 and ledger['generated_seconds_confirmed']==28 and ledger['delivery']=='confirmed_ordered_package' and ledger['status']=='complete_manual_visual_review_required','R2 source not successfully completed')
        verified={}
        for p in plans:
            n=p['number']; k=str(n)
            if n not in GOOD: continue
            item=ledger['scenes'][k]; qa=item['qa']
            require(item['status']==('generated' if n>=8 else 'reused') and item['fingerprint']==p['fingerprint'] and item['seconds']==p['seconds'] and not qa['hard_fail'],'Source scene ledger mismatch '+k)
            raw=member(z,f'scene_{n}_raw.mp4')
            require(hashlib.sha256(raw).hexdigest()==qa['sha256'],'Source raw SHA mismatch '+k)
            target=folder/f'scene_{n}_raw.mp4'; target.write_bytes(raw)
            checked=cin.quality(target,p['seconds'],p['has_dialogue'])
            require(not checked['hard_fail'] and checked['sha256']==qa['sha256'],'Source media QA failed '+k)
            verified[k]={'run_id':SOURCE['run_id'],'artifact_id':SOURCE['artifact_id'],'sha256':qa['sha256'],'approved_for_reuse':True,'fingerprint':p['fingerprint']}
    require(set(verified)=={str(n) for n in GOOD},'All seven approved clips required')
    print('REEL15_R3_SOURCE_SEVEN_SHA256_AND_MEDIA_QA_OK',flush=True)
    return verified

def plan(path):
    global STORY,VERIFIED
    require(Path(path).resolve()==MANIFEST,'Action repair manifest only')
    base,plans=original.plan(original.MANIFEST)
    old=json.loads(prior.MANIFEST.read_text(encoding='utf-8'))
    m=json.loads(MANIFEST.read_text(encoding='utf-8'))
    require(old['revision']==2 and old['scenes'][:7]==base['scenes'][:7],'R2 provenance')
    require(m['revision']==3 and m['status']=='selective_action_repair_manual_only' and m['resume_source']==SOURCE and m['production_hold']=={'active':False,'authorization':'four_action_repairs_reel15_r3_manual_only','prior_billing_reconciled':False},'R3 scope')
    ignored={'revision','status','resume_source','production_hold','scenes','postprocess','total_seconds','frames','native_total_seconds'}
    require({k:v for k,v in m.items() if k not in ignored}=={k:v for k,v in old.items() if k not in ignored},'Unrelated production settings changed')
    require({k:v for k,v in m['postprocess'].items() if k!='action_speed_segments'}==old['postprocess'],'Original cinematic effects changed')
    require(m['native_total_seconds']==68 and m['total_seconds']==64 and m['frames']==1536,'Raw/rendered timeline lock')
    require(set(m['postprocess']['action_speed_segments'])=={str(n) for n in BAD},'Only four revised clips may be retimed')
    rendered,maps=speed.render_story(m)
    require([sum(c for a,b,c in maps[n]) for n in range(1,12)]==[98,72,92,168,168,92,192,192,174,144,144],'Exact frame schedule lock')
    for n in GOOD:
        require(m['scenes'][n-1]==old['scenes'][n-1],'Approved scene changed')
    for n in BAD:
        s=m['scenes'][n-1]; previous=old['scenes'][n-1]
        editable={'camera','opening','closing','beats','prompt','vocal_intervals'}
        require({k:v for k,v in s.items() if k not in editable}=={k:v for k,v in previous.items() if k not in editable},'Cast, original dialogue or raw timing changed')
        require(len(s['visible'])<=2 and s['references']==[f'characters/{x}.png' for x in s['visible']]+[m['background']] and original.EMPTY in s['prompt'],'Direct original two-character cap')
        require(not re.search(r'\b(hulk|superhero)\b',s['prompt'],re.I),'Original fictional action only')
        if n in {3,6}:
            require('full-speed explosive sprint, rapid lateral tracking camera moving fast alongside the runner, strong motion blur on rushing background trees/huts' in s['prompt'],'Sprint lock')
        else:
            require(all(x in s['prompt'] for x in ['arm/shoulder','eyes squeezed shut','no smiling or laughing','Aaaah!']),'Contact and reaction lock')
    # Reconstruct actual R2 generation fingerprints using unchanged historical runner.
    for n in (8,9,10,11):
        s=old['scenes'][n-1]; refs=[ROOT/p for p in s['references']]
        plans[n-1]={'number':n,'seconds':s['seconds'],'refs':refs,'prompt':s['prompt'],'fingerprint':fingerprint(s,refs,Path(prior.__file__)),'has_dialogue':bool(s['dialogue_turns'] or s['vocal_intervals'])}
    telegram_delivery.messages(rendered)
    VERIFIED=verify_source(old,plans)
    for n in BAD:
        s=m['scenes'][n-1]; p=plans[n-1]
        p['prompt']=s['prompt']; p['fingerprint']=fingerprint(s,p['refs'],Path(__file__)); p['has_dialogue']=bool(s['dialogue_turns'] or s['vocal_intervals'])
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
    require(number in BAD and number==sorted(BAD)[len(SUBMITTED)] and number not in SUBMITTED and STORY and set(VERIFIED)=={str(n) for n in GOOD},'Only scenes 1,3,6,9 once each in order')
    s=STORY['scenes'][number-1]
    require(clip_seconds==s['seconds'] and prompt==s['prompt'] and refs==[ROOT/p for p in s['references']],'Repair payload mismatch')
    require(all((Path(output_dir)/f'scene_{n}_raw.mp4').is_file() and file_sha(Path(output_dir)/f'scene_{n}_raw.mp4')==VERIFIED[str(n)]['sha256'] for n in GOOD),'Seven verified reused clips required before generation')
    SUBMITTED.add(number)
    return ORIGINAL_GENERATE(session,number,refs,prompt,output_dir,clip_seconds)

def assemble(paths,durations,final,logo=cin.WATERMARK):
    require(STORY is not None and list(durations)==original.DURATIONS and SUBMITTED==BAD,'Four action repairs must be complete')
    return polish.assemble(cin,STORY,paths,durations,Path(final),logo)

def fixture(durations):
    polish.fixture_check(cin,STORY,durations,telegram_delivery)

def deliver_rendered(m,final,out,token,chat):
    rendered,_=speed.render_story(m)
    return telegram_delivery.deliver(rendered,final,out,token,chat)

def main():
    if sys.argv[1:]==['--fetch-source']:
        try: fetch_source()
        except Exception: raise RuntimeError('Read-only pinned R2 artifact fetch failed; no paid request') from None
        return
    if '--approve-paid' in sys.argv:
        require(os.getenv('REEL15_ACTION_APPROVED')=='true','Fresh manual approval required')
    cin.plan=plan
    cin.payload=original.payload
    cin.download_reuse=reuse_only
    cin.generate=generate_selective
    cin.assemble=assemble
    cin.local_assembly_check=fixture
    cin.delivery=SimpleNamespace(messages=telegram_delivery.messages,deliver=deliver_rendered)
    cin.main()

if __name__=='__main__':
    try: main()
    except Exception as e:
        cin.log('FAILED: '+cin.core.redact_api_error(str(e)).replace(os.getenv('GITHUB_TOKEN') or '\0','[REDACTED]'))
        sys.exit(1)

"""Reel 14 R5: nine verified reused clips, one two-shot repair only."""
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
import generate_reel_14_resume as prior
import generate_reel_14_selective as r4
import generate_reel_delivery_engine as cin
import telegram_delivery
import reel_14_polish as polish

ROOT = original.ROOT
MANIFEST = ROOT/'reels/reel_14_scene4.json'
SOURCE = {'run_id':49483520447,'artifact_id':16853795073,'head_sha':'b56bec54292f9b53c2c0a80513024011f537340a','zip_sha256':'25e59bdaf08f5c0300bdf008edafd0708ba408840d7d599d3835f924fa79138c','reuse_scenes':[1,2,3,5,6,7,8,9,10],'generate_scenes':[4]}
REPO='sagarahir7755-stack/pentatoon-automation'
GOOD = {1,2,3,5,6,7,8,9,10}
BAD = {4}
require=cin.require
ORIGINAL_GENERATE=cin.generate
STORY=None
VERIFIED={}
SUBMITTED=set()

def source_dir():
    return Path(os.environ.get('RUNNER_TEMP',ROOT/'resume_local'))/'reel14_r5_source'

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
    print('REEL14_SOURCE_ARCHIVE_SHA256_OK',flush=True)

def member(z,name):
    candidates=[x for x in z.infolist() if x.filename in (name,'output_production_v2/'+name)]
    require(len(candidates)==1 and not candidates[0].is_dir() and candidates[0].file_size<=100_000_000,'Missing or invalid artifact member: '+name)
    return z.read(candidates[0])

def fingerprint(scene,refs,runner_path):
    body=original.payload(refs,scene['prompt'],scene['seconds'])
    return cin.digest(cin.canonical({'prompt':scene['prompt'],'refs':[{'path':p.relative_to(ROOT).as_posix(),'sha256':cin.sha(p)} for p in refs],'format':body['response_format'],'runner':cin.sha(runner_path),'engine':cin.sha(Path(cin.__file__))}))

def verify_source(old,plans):
    folder=source_dir(); archive=folder/'source.zip'
    require(archive.is_file() and file_sha(archive)==SOURCE['zip_sha256'],'Missing or changed pinned R4 artifact')
    with zipfile.ZipFile(archive) as z:
        saved=json.loads(member(z,'manifest_snapshot.json'))
        saved_reuse=saved.pop('reuse',None)
        require(saved==old and set(saved_reuse or {})=={'1','2','3','5','7','10'},'R4 source manifest snapshot mismatch')
        ledger=json.loads(member(z,'production_ledger.json'))
        require(str(ledger['run_id'])==str(SOURCE['run_id']) and ledger['commit']==SOURCE['head_sha'] and ledger['reel']==14 and ledger['revision']==4 and ledger['manifest_sha256']==cin.sha(r4.MANIFEST),'R4 source ledger mismatch')
        require(ledger['generation_attempts']==4 and ledger['generated_seconds_confirmed']==30 and ledger['delivery']=='confirmed_ordered_package' and ledger['status']=='complete_manual_visual_review_required','R4 not successfully completed')
        verified={}
        for p in plans:
            n=p['number']; k=str(n)
            if n not in GOOD: continue
            item=ledger['scenes'][k]; qa=item['qa']
            require(item['status']==('generated' if n in {6,8,9} else 'reused') and item['fingerprint']==p['fingerprint'] and item['seconds']==p['seconds'] and not qa['hard_fail'],'R4 scene ledger mismatch '+k)
            raw=member(z,f'scene_{n}_raw.mp4')
            require(hashlib.sha256(raw).hexdigest()==qa['sha256'],'Source raw SHA mismatch '+k)
            target=folder/f'scene_{n}_raw.mp4'; target.write_bytes(raw)
            checked=cin.quality(target,p['seconds'],p['has_dialogue'])
            require(not checked['hard_fail'] and checked['sha256']==qa['sha256'],'Source media QA failed '+k)
            verified[k]={'run_id':SOURCE['run_id'],'artifact_id':SOURCE['artifact_id'],'sha256':qa['sha256'],'approved_for_reuse':True,'fingerprint':p['fingerprint']}
    require(set(verified)=={str(n) for n in GOOD},'All nine approved clips required')
    print('REEL14_R5_SOURCE_NINE_SHA256_AND_MEDIA_QA_OK',flush=True)
    return verified

def plan(path):
    global STORY,VERIFIED
    require(Path(path).resolve()==MANIFEST,'Scene4 repair manifest only')
    base,plans=original.plan(original.MANIFEST)
    old=json.loads(r4.MANIFEST.read_text(encoding='utf-8'))
    m=json.loads(MANIFEST.read_text(encoding='utf-8'))
    require(old['revision']==4 and m['revision']==5 and m['status']=='scene4_two_shot_manual_only' and m['resume_source']==SOURCE and m['production_hold']=={'active':False,'authorization':'one_scene4_two_shot_r5_manual_only','prior_billing_reconciled':False},'R5 scope')
    ignored={'revision','status','resume_source','production_hold','scenes','reference_strategy'}
    require({k:v for k,v in m.items() if k not in ignored}=={k:v for k,v in old.items() if k not in ignored},'Unrelated production settings changed')
    strategy=dict(old['reference_strategy']); strategy['scenes']=[6,8,9]
    require(m['reference_strategy']==strategy,'Pair sheet scope must exclude scene4')
    for n in GOOD:
        require(m['scenes'][n-1]==old['scenes'][n-1],'Approved scene changed')
    s=m['scenes'][3]; prev=old['scenes'][3]
    for k in ('number','seconds','start','end','dialogue_turns','vocal_intervals','impact_intervals'):
        require(s[k]==prev[k],'Scene4 timing/dialogue changed '+k)
    require(s['visible']==['solocholo','jakofattu'] and s['offscreen']==['gandurollins','pankwa','romanbhau'] and s['references']==['characters/solocholo.png','characters/jakofattu.png',m['background']],'Scene4 direct two-character reference lock')
    require(all(x in s['prompt'] for x in ['Exactly TWO','always LEFT','always RIGHT','thick braided dreadlocks with golden/tan beads','thick full beard','black sleeveless vest with grey chevron','entirely offscreen',original.EMPTY,s['dialogue_turns'][0]['text']]),'Missing two-shot identity constraints')
    # Reconstruct source R4 fingerprints using unchanged historical runners.
    for n in (4,6,8,9,10):
        scene=old['scenes'][n-1]; refs=[ROOT/p for p in scene['references']]
        plans[n-1]={'number':n,'seconds':scene['seconds'],'refs':refs,'prompt':scene['prompt'],'fingerprint':fingerprint(scene,refs,Path(prior.__file__) if n==10 else Path(r4.__file__)),'has_dialogue':bool(scene['dialogue_turns'] or scene['vocal_intervals'])}
    telegram_delivery.messages(m)
    VERIFIED=verify_source(old,plans)
    refs=[ROOT/p for p in s['references']]
    plans[3]={'number':4,'seconds':6,'refs':refs,'prompt':s['prompt'],'fingerprint':fingerprint(s,refs,Path(__file__)),'has_dialogue':True}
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
    require(number in BAD and number not in SUBMITTED and STORY and set(VERIFIED)=={str(n) for n in GOOD},'Only scene 4 once permitted')
    s=STORY['scenes'][number-1]
    require(clip_seconds==s['seconds'] and prompt==s['prompt'] and refs==[ROOT/p for p in s['references']],'Repair payload mismatch')
    require(all((Path(output_dir)/f'scene_{n}_raw.mp4').is_file() and file_sha(Path(output_dir)/f'scene_{n}_raw.mp4')==VERIFIED[str(n)]['sha256'] for n in GOOD),'Nine verified reused clips required before generation')
    SUBMITTED.add(number)
    return ORIGINAL_GENERATE(session,number,refs,prompt,output_dir,clip_seconds)

def assemble(paths,durations,final,logo=cin.WATERMARK):
    require(STORY is not None and list(durations)==original.DURATIONS and SUBMITTED==BAD,'Scene4 repair must be complete')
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
        except Exception: raise RuntimeError('Read-only pinned R4 artifact fetch failed; no paid request') from None
        return
    if '--approve-paid' in sys.argv:
        require(os.getenv('REEL14_SCENE4_APPROVED')=='true','Fresh manual approval required')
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

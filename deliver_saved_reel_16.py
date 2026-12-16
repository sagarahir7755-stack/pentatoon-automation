"""Artifact-only Reel16 R2 recovery. Never imports the generation engine or calls Google."""
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse
import requests
import telegram_delivery as delivery
import reel_16_speed as speed

ROOT=Path(__file__).resolve().parent
REPO='sagarahir7755-stack/pentatoon-automation'
SOURCE={'run_id':49757450662,'artifact_id':16978843407,'head_sha':'97c112c5101ae66febbe46537bb9d3b7571b6594','zip_sha256':'f63106b9a1ee39ddfc24b912dfeb4513c4d468dce242adc7b652c918205f8bf9'}
MANIFEST=ROOT/'reels/reel_16_zombista.json'
OUT=ROOT/'saved_reel16_package'
FINAL='pentatoon_reel_16_r2.mp4'

def require(ok, message):
    if not ok: raise RuntimeError(message)

def source_dir():
    return Path(os.environ['RUNNER_TEMP'])/'reel16_saved_source'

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
    print('REEL16_SAVED_ARCHIVE_SHA256_OK',flush=True)

def prepare():
    require(not OUT.exists(),'Saved package workdir already exists')
    fetch_source()
    OUT.mkdir()
    seen=set(); total=0
    with zipfile.ZipFile(source_dir()/'source.zip') as z:
        for info in z.infolist():
            if info.is_dir(): continue
            p=PurePosixPath(info.filename)
            require(not p.is_absolute() and '..' not in p.parts and '\\' not in info.filename and not stat.S_ISLNK(info.external_attr>>16),'Unsafe archive member')
            parts=p.parts
            if parts[0]=='output_production_v2': parts=parts[1:]
            require(len(parts)>0,'Invalid archive path')
            rel=Path(*parts)
            require(rel not in seen,'Duplicate artifact member')
            seen.add(rel); total+=info.file_size
            require(total<=4_000_000_000,'Archive expansion limit')
            dest=OUT/rel; dest.parent.mkdir(parents=True,exist_ok=True)
            with z.open(info) as src, dest.open('xb') as dst: shutil.copyfileobj(src,dst)
    story=json.loads(MANIFEST.read_text(encoding='utf-8'))
    saved=json.loads((OUT/'manifest_snapshot.json').read_text(encoding='utf-8'))
    require(saved==story,'Saved manifest differs from approved R2')
    ledger=json.loads((OUT/'production_ledger.json').read_text(encoding='utf-8'))
    require(str(ledger['run_id'])==str(SOURCE['run_id']) and ledger['commit']==SOURCE['head_sha'] and ledger['reel']==16 and ledger['revision']==2 and ledger['manifest_sha256']==file_sha(MANIFEST),'Source ledger provenance mismatch')
    require(ledger['generation_attempts']==10 and ledger['generated_seconds_confirmed']==65 and all(x['status']=='generated' for x in ledger['scenes'].values()),'Source generation incomplete')
    require(ledger['stage']=='telegram_ordered_delivery' and ledger['delivery']=='attempted_not_confirmed' and ledger['status']=='stopped_no_automatic_retry','Unexpected source delivery state')
    require(not (OUT/'telegram_delivery.json').exists(),'Previous Telegram delivery journal exists; inspect before sending')
    final=OUT/FINAL; qa=ledger['final_qa']
    require(final.is_file() and not qa['hard_fail'] and qa['sha256']==file_sha(final),'Final MP4 source SHA-256 mismatch')
    info=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(final)],timeout=30))
    v=next(x for x in info['streams'] if x['codec_type']=='video')
    require((v['width'],v['height'],v['r_frame_rate'],int(v['nb_frames']))==(1080,1920,'24/1',1464) and abs(float(info['format']['duration'])-61)<=.05,'Final geometry or duration mismatch')
    require(any(x['codec_type']=='audio' for x in info['streams']),'Missing audio')
    rendered,_=speed.render_story(story)
    delivery.messages(rendered)
    pngs=[OUT/f'teaser_scene_{n:02d}.png' for n,t in delivery.keyframe_plan(rendered)]
    if not any(p.exists() for p in pngs):
        delivery.extract_keyframes(rendered,final,OUT)
    else:
        require(all(p.is_file() for p in pngs),'Partial source PNG package')
    (OUT/'saved_delivery_manifest.json').write_text(json.dumps(rendered,indent=2),encoding='utf-8')
    (OUT/'saved_delivery_provenance.json').write_text(json.dumps({'source':SOURCE,'final_filename':FINAL,'sha256':file_sha(final),'size_bytes':final.stat().st_size,'google_generation_calls':0},indent=2),encoding='utf-8')
    print(f'SAVED_REEL16_READY: {final.stat().st_size} bytes, SHA256 {file_sha(final)}',flush=True)

def send():
    require(os.environ.get('GITHUB_EVENT_NAME')=='workflow_dispatch' and os.environ.get('GITHUB_RUN_ATTEMPT')=='1' and os.environ.get('GITHUB_REF')=='refs/heads/main' and os.environ.get('APPROVE_DELIVERY')=='true','Manual delivery approval required')
    p=json.loads((OUT/'saved_delivery_provenance.json').read_text())
    final=OUT/FINAL
    require(p['source']==SOURCE and p['sha256']==file_sha(final),'Prepared MP4 changed')
    m=json.loads((OUT/'saved_delivery_manifest.json').read_text())
    entries=delivery.deliver(m,final,OUT,os.environ['TELEGRAM_TOKEN'],os.environ['TELEGRAM_CHAT_ID'])
    require(len(entries)==11 and all(e['status']=='confirmed' for e in entries),'Incomplete delivery')
    require(p['sha256']==file_sha(final),'Original MP4 changed')
    print('REEL16_SAVED_PACKAGE_CONFIRMED: 11 items, zero Google calls',flush=True)

if __name__=='__main__':
    try:
        require(sys.argv[1:] in (['--prepare'],['--deliver']),'Choose prepare or deliver')
        prepare() if sys.argv[1:] == ['--prepare'] else send()
    except Exception as exc:
        # Never print credentials or signed URLs.
        if isinstance(exc,RuntimeError): print(str(exc),file=sys.stderr)
        else: print(f'Saved delivery stopped: {type(exc).__name__}',file=sys.stderr)
        sys.exit(1)

"""Verified prompt-hash reuse, one pinned previous artifact, no paid calls."""
import hashlib
import json
import os
import re
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import urlparse
import requests

REPO='sagarahir7755-stack/pentatoon-automation'
def require(ok,msg):
    if not ok: raise ValueError(msg)

def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''): h.update(block)
    return h.hexdigest()

def prompt_hash(plan,model):
    refs=plan['refs']
    require(2<=len(refs)<=3,'Invalid cache reference count')
    body={'prompt':plan['prompt'],'character_hashes':[sha(p) for p in refs[:-1]],'background_hash':sha(refs[-1]),'duration':plan['seconds'],'model':model,'resolution':'720p','aspect_ratio':'9:16'}
    return hashlib.sha256(json.dumps(body,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')).hexdigest()

def member(z,name,cap):
    hits=[i for i in z.infolist() if i.filename in (name,'output_production_v2/'+name)]
    require(len(hits)==1 and not hits[0].is_dir() and 0<hits[0].file_size<=cap,'Missing or invalid cache member '+name)
    return z.read(hits[0])

def prepare(story,plans,out):
    """Before paid credentials: authenticate archive, ledger and unchanged media.
    Never silently regenerate on cache retrieval failure or prior ambiguous submission.
    """
    source=story.get('cache_source')
    if source is None:
        require(story['revision']==1,'Revision requires pinned previous artifact')
        return {}
    require(story['revision']>1 and os.environ.get('GITHUB_REPOSITORY')==REPO,'Cache source scope')
    require(type(source['run_id']) is int and type(source['artifact_id']) is int and re.fullmatch(r'[0-9a-f]{40}',source['head_sha']) and re.fullmatch(r'[0-9a-f]{64}',source['zip_sha256']),'Invalid cache provenance pins')
    repair=story.get('repair_only')
    if repair is not None:
        require(out.is_dir() and not out.is_symlink(),'Invalid repair output directory')
        # A fresh repair may have preflight raw clips, never prior submission state.
        targets=[out/'production_ledger.json',out/f"pentatoon_reel_{story['reel']}_r{story['revision']}.mp4"]
        targets += [out/f"scene_{p['number']}_interaction_id.txt" for p in plans]
        targets += [out/f"scene_{p['number']}_raw.mp4" for p in plans if p['number'] in repair]
        for target in targets:
            require(not target.exists() and not target.is_symlink(),'Repair target must be fresh: '+str(target))
    base=f'https://api.github.com/repos/{REPO}/actions/artifacts/{source["artifact_id"]}'
    headers={'Authorization':'Bearer '+os.environ['GITHUB_TOKEN'],'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28'}
    with tempfile.TemporaryDirectory() as temp, requests.Session() as client:
        client.mount('https://',requests.adapters.HTTPAdapter(max_retries=0))
        r=client.get(base,headers=headers,timeout=45,allow_redirects=False)
        require(r.status_code==200,'Cache artifact metadata unavailable')
        meta=r.json(); owner=meta.get('workflow_run') or {}
        require(meta['id']==source['artifact_id'] and not meta['expired'] and owner.get('id')==source['run_id'] and owner.get('head_sha')==source['head_sha'] and meta.get('digest')=='sha256:'+source['zip_sha256'] and (meta['name']=='raw-clips-and-logs-backup' or meta['name']==f'pentatoon-v2-{source["run_id"]}'),'Cache provenance mismatch')
        r=client.get(base+'/zip',headers=headers,timeout=45,allow_redirects=False)
        loc=r.headers.get('Location','')
        require(r.status_code in (301,302,303,307,308) and urlparse(loc).scheme=='https','Cache download unavailable')
        archive=Path(temp)/'cache.zip'; size=0
        with requests.get(loc,stream=True,timeout=(30,120),allow_redirects=False) as download:
            require(download.status_code==200,'Cache download failed')
            with archive.open('wb') as f:
                for block in download.iter_content(1024*1024):
                    size+=len(block); require(size<=750_000_000,'Cache archive too large'); f.write(block)
        require(size==meta['size_in_bytes'] and sha(archive)==source['zip_sha256'],'Cache ZIP digest mismatch')
        result={}
        with zipfile.ZipFile(archive) as z:
            ledger=json.loads(member(z,'production_ledger.json',2_000_000))
            require(ledger['reel']==story['reel'] and ledger['revision']==story['revision']-1 and str(ledger['run_id'])==str(source['run_id']) and ledger['commit']==source['head_sha'],'Cache ledger mismatch')
            for p in plans:
                k=str(p['number']); old=ledger['scenes'].get(k)
                if old is None: continue
                require(re.fullmatch(r'[0-9a-f]{64}',old.get('prompt_hash','')),'Previous clip lacks compatible prompt hash')
                if old['prompt_hash']!=p['prompt_hash']: continue
                require(repair is None or p['number'] not in repair,'Repair clip must have a changed prompt hash: '+k)
                if old['status']=='pending': continue
                require(old['status'] in ('generated','reused') and not old.get('qa',{}).get('hard_fail'),'Unchanged prior attempted/failed clip; manual reconciliation required')
                raw=member(z,f'scene_{k}_raw.mp4',100_000_000)
                expected=old['qa']['sha256']
                require(hashlib.sha256(raw).hexdigest()==expected,'Cached raw SHA mismatch')
                dest=out/f'scene_{k}_raw.mp4'
                if dest.exists() or dest.is_symlink():
                    # The R2 no-provider preflight already seeds this same directory.
                    # Accept only the exact pinned raw bytes; never replace a target.
                    require(repair is not None and dest.is_file() and not dest.is_symlink() and sha(dest)==expected,
                            'Cache target already exists or differs: '+str(dest))
                else:
                    with dest.open('xb') as f:
                        f.write(raw)
                result[k]={'run_id':source['run_id'],'artifact_id':source['artifact_id'],'sha256':expected}
        return result

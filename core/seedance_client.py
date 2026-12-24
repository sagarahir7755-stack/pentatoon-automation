"""Only the four reviewed fal queue endpoints; no automatic submissions/retries."""
from __future__ import annotations
import os
import re
import time
from urllib.parse import urlparse
from core.studio_common import require, file_hash, input_hash, save_json, ff, probe, StudioError
from core.prompt_compiler import compile_seedance_prompt

MODELS = {'standard':'bytedance/seedance-2.0/reference-to-video',
          'fast':'bytedance/seedance-2.0/fast/reference-to-video'}
SYNCS = ('fal-ai/sync-lipsync/v3','fal-ai/sync-lipsync/v2/pro')
ALLOWED = set(MODELS.values()) | set(SYNCS)
SCHEMA_VERIFIED = '2026-12-23'
MAX_IMAGES = 9


def route(scene):
    require(not (scene.get('seedance_tier') and scene.get('video_tier')) or
            scene['seedance_tier'] == scene['video_tier'], 'Conflicting Seedance tiers')
    tier=scene.get('seedance_tier') or scene.get('video_tier') or ('fast' if scene['action_type'] in ('chase','run','slapstick','reaction') else 'standard')
    require(tier in MODELS,'Invalid Seedance tier')
    configured=os.getenv('FAL_MODEL_ENDPOINT')
    require(not configured or configured in MODELS.values(),'Unverified FAL_MODEL_ENDPOINT')
    return MODELS[tier] if tier=='fast' else configured or MODELS[tier]


def request(method,url,**kwargs):
    # Retain proven response redaction, no redirect, and HTTPAdapter(max_retries=0).
    from core.legacy_seedance import request as legacy_request, Invalid
    try:
        return legacy_request(method,url,**kwargs)
    except Invalid as exc:
        raise StudioError(str(exc)) from None


def queue_url(url):
    p=urlparse(url)
    require(p.scheme=='https' and p.netloc=='queue.fal.run' and not p.query,'Untrusted queue URL')
    return url


def media_url(url):
    p=urlparse(url)
    require(p.scheme=='https' and not p.username and (p.hostname=='fal.media' or
            (p.hostname or '').endswith('.fal.media') or p.hostname=='storage.googleapis.com'),'Untrusted media host')
    return url


class FalClient:
    def __init__(self,cache):
        self.cache=cache
        self.uploaded={}

    def upload(self,path):
        # fal SDK is used ONLY for storage; its inference retry loop is never used.
        import fal_client
        key=file_hash(path)
        if key not in self.uploaded:
            self.uploaded[key]=media_url(fal_client.upload_file(str(path)))
        return self.uploaded[key]

    def job(self,endpoint,body_factory,path,key):
        require(endpoint in ALLOWED,'Endpoint outside verified allowlist')
        old=self.cache.lookup(path,key)
        if old and old['status']=='done': return path
        auth={'Authorization':'Key '+os.environ['FAL_KEY']}
        if old and old['status']=='queued':
            job=old['job']
        else:
            body=body_factory()
            self.cache.mark(path,key,'submitting')
            try:
                job=request('POST','https://queue.fal.run/'+endpoint,
                            headers={**auth,'X-Fal-No-Retry':'1','x-app-fal-disable-fallback':'true'},payload=body)
            except StudioError as exc:
                if 'Provider refused HTTP' in str(exc): self.cache.mark(path,key,'failed')
                raise
            job={k:job[k] for k in ('status_url','response_url','request_id')}
            require(re.fullmatch(r'[\w-]{1,100}',job['request_id']),'Invalid provider request ID')
            for field in ('status_url','response_url'):
                require(job['request_id'] in urlparse(queue_url(job[field])).path,'Mismatched queue request')
            self.cache.mark(path,key,'queued',job=job)
        print('fal accepted',path.name,job['request_id'],flush=True)
        deadline=time.monotonic()+1800
        while time.monotonic()<deadline:
            # Polling GET is not a generation retry. Never resubmit a refused/ambiguous POST.
            result=request('GET',queue_url(job['status_url']),headers=auth)
            if result.get('error') or result.get('status')=='FAILED':
                self.cache.mark(path,key,'failed',job=job)
                raise StudioError('Provider stopped generation; saved request requires review')
            if result['status']=='COMPLETED':
                result=request('GET',queue_url(job['response_url']),headers=auth)
                request('GET',media_url(result['video']['url']),target=path)
                ff('-i',path,'-f','null','-')
                video=next(s for s in probe(path)['streams'] if s['codec_type']=='video')
                require(video['width']>=720 and abs(video['width']/video['height']-9/16)<.005,'Invalid provider geometry')
                self.cache.mark(path,key,'done')
                return path
            require(result['status'] in ('IN_QUEUE','IN_PROGRESS'),'Unexpected queue state')
            time.sleep(5)
        raise StudioError('Queue timed out; resume this request, never automatically resubmit')

    def generate(self,scene,references,timing,folder):
        endpoint=route(scene)
        ordered=[{**ref,'url':str(ref['path'])} for ref in references]
        prompt=compile_seedance_prompt(scene,[r['url'] for r in ordered],ordered,timing)
        body={'prompt':prompt,'duration':str(timing.provider_duration),'aspect_ratio':'9:16',
              'resolution':'720p','generate_audio':False,'codec':'H264','bitrate_mode':'high'}
        key=input_hash([endpoint,body,[file_hash(r['path']) for r in references]])
        save_json(folder/'compiled_prompt.json',dict(endpoint=endpoint,**body,reference_hashes=[file_hash(r['path']) for r in references]))
        def payload():
            refs=[{**r,'url':self.upload(r['path'])} for r in references]
            urls=[r['url'] for r in refs]
            # Compile against the actual ordered URLs, not assumptions about asset upload order.
            actual=compile_seedance_prompt(scene,urls,refs,timing)
            require(actual==prompt,'Payload slot binding changed after upload')
            return dict(body,prompt=actual,image_urls=urls)
        output=self.job(endpoint,payload,folder/'seedance.mp4',key)
        meta=probe(output)
        video=next(s for s in meta['streams'] if s['codec_type']=='video')
        require(float(video.get('duration',meta['format']['duration']))+1/30 >= timing.provider_duration,
                'Seedance source is short; refusing a paid lip-sync submission')
        return output


def add_continuity(references,previous_clip,dest,max_images=MAX_IMAGES,trim_end=None):
    if len(references)>=max_images:
        return references, 'reference slot limit: retained original cast/background'
    # Find the last crisp frame among three near the edit, not an untrimmed provider tail.
    from PIL import Image, ImageFilter, ImageStat
    from core.studio_common import duration
    length=min(duration(previous_clip),trim_end) if trim_end is not None else duration(previous_clip)
    candidates=[]
    for index,offset in enumerate((.10,.067,.034)):
        path=dest.with_name(f'continuity_candidate_{index}.png')
        ff('-ss',max(0,length-offset),'-i',previous_clip,'-frames:v',1,'-update',1,path)
        with Image.open(path) as im:
            score=sum(ImageStat.Stat(im.convert('L').filter(ImageFilter.FIND_EDGES)).var)
        candidates.append((score,path))
    best=max(candidates,key=lambda x:x[0])[1]
    __import__('shutil').copyfile(best,dest)
    return [*references,{'path':dest,'role':'continuity'}], 'attached last crisp edited frame'

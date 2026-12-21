"""Reel 21+ titles and uploaded artifact URL; historical delivery remains unmodified."""
import json
import os
import re
import sys
from pathlib import Path
import telegram_delivery as legacy
from telegram_delivery import BLOCKED, PLATFORMS, check, final_geometry, keyframe_mock_check


def minimal_titles(manifest):
    """Reel 21+ schema rejects all legacy teaser/description/tag fields."""
    d=manifest['telegram_delivery']
    check(set(d)=={'schema_version','editorial_review','public_names','titles'}
          and d['schema_version']==2 and d['editorial_review'] is True,
          'Reel 21+ requires reviewed titles-only delivery schema 2')
    names=d['public_names']
    check(isinstance(names,dict) and set(names)==set(manifest['cast']),'Public name mapping must cover cast')
    forbidden=[k for k,v in names.items() if isinstance(v,str) and k.casefold()!=v.casefold()]
    def clean(value):
        check(isinstance(value,str) and value==value.strip() and 0<len(value.encode('utf-16-le'))//2<=100,
              'Title must be short and clean')
        check(len(value.splitlines())==1 and not any(ch in value for ch in ('#','\t')) and
              not re.search(r'(?i)youtube|instagram|facebook|https?://|www\.|\b(?:title|description|seo tags|pinned comment)\s*:',value),
              'One line only; no platform names, labels, hashtags, links or metadata')
        check(not BLOCKED.search(value) and not any(re.search(r'(?<!\w)'+re.escape(k)+r'(?!\w)',value,re.I) for k in forbidden),
              'Unsafe public title/internal name')
        return value
    for value in names.values(): clean(value)
    titles=d['titles']
    check(isinstance(titles,dict) and set(titles)==set(PLATFORMS),'Three reviewed platform titles required')
    final_geometry(manifest)
    return [clean(titles[p]) for p in PLATFORMS]


def artifact_download_url(url,repo,run):
    """Accept only the authenticated Actions upload-artifact output for this run."""
    check(re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+',repo or '') is not None and
          re.fullmatch(r'[1-9][0-9]*',run or '') is not None,'Current GitHub run unavailable')
    prefix=f'https://github.com/{repo}/actions/runs/{run}/artifacts/'
    check(isinstance(url,str) and url.startswith(prefix) and
          re.fullmatch(r'[1-9][0-9]*',url[len(prefix):]) is not None,
          'Verified current-run final artifact download URL required')
    return url


def messages(manifest):
    if manifest.get('reel',0)<21:
        return legacy.messages(manifest)
    return [],minimal_titles(manifest)


def keyframe_plan(manifest):
    if manifest.get('reel',0)<21:
        return legacy.keyframe_plan(manifest)
    minimal_titles(manifest)
    return []


def deliver(manifest,final,out,token,chat,session=None,*,artifact_url=None):
    if manifest.get('reel',0)<21:
        return legacy.deliver(manifest,final,out,token,chat,session)
    titles=minimal_titles(manifest)
    artifact_url=artifact_download_url(artifact_url,os.getenv('GITHUB_REPOSITORY'),os.getenv('GITHUB_RUN_ID'))
    out,final=Path(out),Path(final)
    check(final.is_file() and not final.is_symlink() and final.stat().st_size>0,'Missing final file; artifact retained')
    journal=out/'telegram_delivery.json'
    check(not journal.exists(),'Delivery already attempted; check channel and journal before any resend')
    if session is None:
        import requests
        with requests.Session() as client:
            client.mount('https://',requests.adapters.HTTPAdapter(max_retries=0))
            return deliver(manifest,final,out,token,chat,client,artifact_url=artifact_url)
    entries=[]
    def record():
        tmp=journal.with_suffix('.tmp')
        tmp.write_text(json.dumps(entries,indent=2),encoding='utf-8')
        tmp.replace(journal)
    for label,text in zip(('title_youtube','title_facebook','title_instagram','final_artifact_link'),titles+[artifact_url]):
        entry={'step':label,'status':'attempted_not_confirmed','method':'sendMessage'}
        entries.append(entry); record()
        try:
            response=session.post(f'https://api.telegram.org/bot{token}/sendMessage',
                                  data={'chat_id':chat,'text':text,'link_preview_options':json.dumps({'is_disabled':True})},
                                  timeout=(30,300),allow_redirects=False)
            body=response.json()
            check(response.status_code==200 and body.get('ok') is True,'Telegram rejected delivery')
            mid=body['result']['message_id']
            check(type(mid) is int and mid>0,'Missing Telegram message ID')
            entry.update(status='confirmed',message_id=mid); record()
        except Exception:
            raise RuntimeError(f'Telegram delivery stopped at {label}; inspect channel and journal; no automatic retry') from None
    return entries


def minimal_mock_check(manifest,final,out):
    """Exact text payload, no image/video upload, no network, no automatic retry."""
    from unittest.mock import patch
    class Response:
        status_code=200
        def __init__(self,n): self.n=n
        def json(self): return {'ok':True,'result':{'message_id':self.n}}
    class Fake:
        def __init__(self,fail=None): self.calls=[]; self.fail=fail
        def post(self,url,**kw):
            check(url.endswith('/sendMessage') and not kw.get('files'),'Unexpected media or API method')
            self.calls.append(kw['data']['text'])
            if self.fail==len(self.calls): raise OSError('offline failure')
            return Response(len(self.calls))
    repo,run='offline/fixture','123'
    link=f'https://github.com/{repo}/actions/runs/{run}/artifacts/456'
    fake=Fake()
    with patch.dict(os.environ,{'GITHUB_REPOSITORY':repo,'GITHUB_RUN_ID':run}):
        entries=deliver(manifest,final,out,'offline','offline',fake,artifact_url=link)
        check(fake.calls==minimal_titles(manifest)+[link] and len(entries)==4 and
              all(e['status']=='confirmed' and e['method']=='sendMessage' for e in entries),
              'Minimal delivery payload or order mismatch')
        # An ambiguous partial failure never proceeds or resends.
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            failed=Fake(fail=2)
            try: deliver(manifest,final,tmp,'offline','offline',failed,artifact_url=link)
            except RuntimeError: pass
            else: raise AssertionError('Expected delivery failure')
            check(len(failed.calls)==2,'Unexpected resend or continuation')
            try: deliver(manifest,final,tmp,'offline','offline',failed,artifact_url=link)
            except ValueError: pass
            else: raise AssertionError('Replay allowed')
            check(len(failed.calls)==2,'Replay sent a message')
    check(not list(Path(out).glob('teaser_scene_*.png')) and not (Path(out)/'telegram_keyframes.json').exists(),
          'Unexpected teaser extraction')
    print('TELEGRAM_MINIMAL_FOUR_TEXT_MESSAGES_OFFLINE_OK',flush=True)


def self_test():
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        out=Path(tmp); final=out/'final.mp4'; final.write_bytes(b'fixture')
        m={'reel':21,'cast':['gandurollins'],'final_dimensions':[1080,1920],
           'telegram_delivery':{'schema_version':2,'editorial_review':True,'public_names':{'gandurollins':'Rollins'},
                                'titles':dict(zip(PLATFORMS,['Rollins Ka Surprise','Kya Plan Tha','Funny Twist']))}}
        minimal_mock_check(m,final,out)


if __name__=='__main__':
    if sys.argv[1:]!=['--self-test']: raise SystemExit('Use --self-test for credential-free validation')
    self_test()

"""Reel 14+ delivery only. No generation calls; --self-test is offline."""
import json
import hashlib
import math
import struct
import subprocess
import re
import sys
import os
from pathlib import Path

LINKS = ('https://youtube.com/@pentatoon7', 'https://www.instagram.com/pentatoon7', 'https://www.facebook.com/pentatoon7')
PLATFORMS = ('youtube', 'facebook', 'instagram')
LIMIT = 49_000_000
BLOCKED = re.compile(r'(?i)\b(?:gandu|chutiya|madarchod|behenchod|bhosdike|fuck|shit|bitch|asshole|sasur\s+ke\s+nati)\b|[\w-]+\.(?:png|jpg|jpeg|webp|mp4)\b')


def check(ok, message):
    if not ok:
        raise ValueError(message)


def messages(manifest):
    d = manifest['telegram_delivery']
    check(d['schema_version'] == 1 and d['editorial_review'] is True, 'Delivery schema/review missing')
    names = d['public_names']
    check(set(names) == set(manifest['cast']), 'Public name mapping must cover cast')
    forbidden = [k for k, v in names.items() if k.casefold() != v.casefold()]
    def clean(s, limit=4096):
        check(isinstance(s, str) and s.strip() and len(s.encode('utf-16-le')) // 2 <= limit, 'Empty or oversized public text')
        check(not BLOCKED.search(s) and not any(re.search(r'(?<!\w)'+re.escape(k)+r'(?!\w)', s, re.I) for k in forbidden), 'Unsafe public text/internal name')
        return s
    for name in names.values(): clean(name, 80)
    check(set(d['teasers']) == set(PLATFORMS) and set(d['reels']) == set(PLATFORMS), 'Six platform messages required')
    teaser = [clean(d['teasers'][p]) for p in PLATFORMS]
    check(all('#' in s for s in teaser), 'Teaser hashtags required')
    yt = d['reels']['youtube']
    title, desc, tags = clean(yt['title'], 100), clean(yt['description'], 4096), clean(yt['seo_tags'], 500)
    check(all(link in desc for link in LINKS) and '#' in desc and ',' in tags, 'YouTube links/hashtags/comma-separated tags required')
    reels = [clean(f'Title: {title}\n\nDescription:\n{desc}\n\nSEO Tags:\n{tags}'), clean(d['reels']['facebook']), clean(d['reels']['instagram'])]
    if manifest.get('reel',0)>=17:
        pinned=clean(d['pinned_comment'],280)
        check('\n' not in pinned,'Pinned comment must be one line')
        reels=[clean(s+'\n\nPinned Comment: '+pinned) for s in reels]
    check(all('#' in s for s in reels), 'Reel hashtags required')
    check(len(set(teaser)) == 3 and reels[1] != reels[2], 'Platform copy must be distinct')
    images = d['generated_images']
    check(isinstance(images, list) and len(set(images)) == len(images), 'Image list invalid')
    for name in images:
        check(isinstance(name, str) and Path(name).name == name and Path(name).suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp'), 'Generated image must be an explicit output filename')
    final_geometry(manifest)
    keyframe_plan(manifest)
    return teaser, reels


def final_geometry(manifest):
    dimensions=manifest.get('final_dimensions',[720,1280])
    check(dimensions in ([720,1280],[1080,1920]),'Invalid final render geometry')
    if manifest.get('reel',0)>=16:
        check(dimensions==[1080,1920],'Reel 16+ Full HD required')
    return tuple(dimensions)


def keyframe_plan(manifest):
    d=manifest['telegram_delivery']
    spec=d.get('keyframe_fallback')
    if spec is None: return []
    check(isinstance(spec,list) and len(spec)==4,'Four fallback keyframes required')
    scenes={s['number']:s for s in manifest['scenes']}
    result=[]
    for item in spec:
        n=item['scene']; off=item['offset_seconds']
        check(type(n) is int and n in scenes and type(off) in (int,float) and math.isfinite(off) and 0<=off<scenes[n]['seconds']-.1,'Invalid keyframe position')
        result.append((n,scenes[n]['start']+off))
    check(len(set(n for n,t in result))==4 and result==sorted(result),'Keyframe scene order')
    return result


def extract_keyframes(manifest,final,out):
    """Native final-frame PNGs for delivery only, never generation references."""
    result=[]; report=[]
    for n,t in keyframe_plan(manifest):
        p=out/f'teaser_scene_{n:02d}.png'
        check(not p.is_symlink(),'Unsafe PNG output')
        subprocess.run(['ffmpeg','-nostdin','-v','error','-y','-ss',str(t),'-i',str(final),'-map','0:v:0','-frames:v','1','-c:v','png','-threads','1',str(p)],check=True,timeout=45)
        data=p.read_bytes()
        check(data[:8]==b'\x89PNG\r\n\x1a\n' and struct.unpack('>II',data[16:24])==final_geometry(manifest) and 0<len(data)<=LIMIT,'Keyframe PNG geometry/size invalid')
        result.append(p)
        report.append({'scene':n,'seconds':t,'path':p.name,'sha256':hashlib.sha256(data).hexdigest(),'source':'final_polished_video'})
    (out/'telegram_keyframes.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    return result


def keyframe_mock_check(manifest,final,out):
    class Response:
        status_code=200
        def __init__(self,result): self.result=result
        def json(self): return {'ok':True,'result':self.result}
    class Fake:
        def __init__(self): self.calls=[]
        def post(self,url,**kw):
            self.calls.append(url.rsplit('/',1)[-1])
            result={'message_id':len(self.calls)}
            for k,(_,f) in kw.get('files',{}).items(): result[k]={'file_size':len(f.read())}
            return Response(result)
    f=Fake()
    entries=deliver(manifest,final,out,'offline','offline',f)
    video_method='sendVideo' if Path(final).stat().st_size<=LIMIT else 'sendMessage'
    check(f.calls==['sendDocument']*4+['sendMessage']*3+[video_method]+['sendMessage']*3 and len(entries)==11,'Keyframe delivery order failure')
    print('TELEGRAM_FOUR_KEYFRAME_ORDER_OFFLINE_OK',flush=True)


def deliver(manifest, final, out, token, chat, session=None):
    """Explicit generated files only; no refs, fixtures, or paid image creation."""
    teaser, reels = messages(manifest)
    out, final = Path(out), Path(final)
    images = [out / name for name in manifest['telegram_delivery']['generated_images']]
    check(final.is_file() and not final.is_symlink() and final.stat().st_size > 0, 'Missing final file; artifact retained')
    for path in images:
        check(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= LIMIT, 'Invalid image delivery file; artifact retained')
    journal = out / 'telegram_delivery.json'
    check(not journal.exists(), 'Delivery already attempted; check channel and journal before any resend')
    entries = []
    def record():
        tmp = journal.with_suffix('.tmp')
        tmp.write_text(json.dumps(entries, indent=2), encoding='utf-8')
        tmp.replace(journal)
    def send(method, label, text=None, file=None):
        entry = {'step': label, 'status': 'attempted_not_confirmed', 'method': method}
        if file is not None:
            entry.update(filename=file.name, file_size=file.stat().st_size, local_sha256=hashlib.sha256(file.read_bytes()).hexdigest())
        entries.append(entry); record()
        data = {'chat_id': chat}
        try:
            if file is None:
                data['text'] = text
                response = session.post(f'https://api.telegram.org/bot{token}/{method}', data=data, timeout=(30, 300), allow_redirects=False)
            else:
                field = 'document' if method == 'sendDocument' else 'video'
                data.update({'disable_content_type_detection': 'true'} if field == 'document' else {'supports_streaming': 'true'})
                with file.open('rb') as stream:
                    response = session.post(f'https://api.telegram.org/bot{token}/{method}', data=data, files={field: (file.name, stream)}, timeout=(30, 300), allow_redirects=False)
            body = response.json()
            check(response.status_code == 200 and body.get('ok') is True, 'Telegram rejected delivery')
            result = body['result']; mid = result['message_id']
            check(isinstance(mid, int) and mid > 0, 'Missing Telegram message ID')
            if file is not None:
                if field == 'document':
                    check(result[field]['file_size'] == file.stat().st_size, 'Telegram document size mismatch')
                else:
                    check(isinstance(result[field].get('file_size'),int) and result[field]['file_size'] > 0, 'Missing Telegram video size')
                    entry['telegram_reported_size']=result[field]['file_size']
            entry.update(status='confirmed', message_id=mid); record()
        except Exception:
            raise RuntimeError(f'Telegram delivery stopped at {label}; inspect channel and journal; no automatic retry') from None
    if session is None:
        import requests
        with requests.Session() as client:
            client.mount('https://', requests.adapters.HTTPAdapter(max_retries=0))
            return deliver(manifest, final, out, token, chat, client)
    if not images and keyframe_plan(manifest):
        saved=[out/f'teaser_scene_{n:02d}.png' for n,t in keyframe_plan(manifest)]
        if any(p.exists() for p in saved):
            check(all(p.is_file() and not p.is_symlink() for p in saved),'Incomplete saved keyframe package')
            for p in saved:
                raw=p.read_bytes()
                check(len(raw)>=24 and raw[:8]==b'\x89PNG\r\n\x1a\n' and struct.unpack('>II',raw[16:24])==final_geometry(manifest) and len(raw)<=LIMIT,'Saved PNG geometry/size invalid')
            images=saved
        else:
            images = extract_keyframes(manifest,final,out)
    for i, file in enumerate(images, 1): send('sendDocument', f'image_{i}', file=file)
    for label, text in zip('ABC', teaser): send('sendMessage', label, text=text)
    # Original local MP4 is always retained; size alone never blocks the text package.
    if final.stat().st_size <= LIMIT:
        send('sendVideo', 'video', file=final)
    else:
        link=''
        repo=os.getenv('GITHUB_REPOSITORY',''); run=os.getenv('GITHUB_RUN_ID','')
        if re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+',repo) and run.isdigit():
            link=f'\nhttps://github.com/{repo}/actions/runs/{run}'
        notice=f'🎬 Full HD reel exceeds the 49 MB Telegram upload limit ({final.stat().st_size/1_000_000:.1f} MB). Original max quality preserved. Download from GitHub Actions Artifacts: final-reel-mp4!'+link
        send('sendMessage','video_artifact_notice',text=notice)
    for label, text in zip('DEF', reels): send('sendMessage', label, text=text)
    return entries


def self_test():
    import tempfile
    class Response:
        status_code = 200
        def __init__(self, result): self.result = result
        def json(self): return {'ok': True, 'result': self.result}
    class Fake:
        def __init__(self, fail=None): self.calls = []; self.fail = fail
        def post(self, url, **kw):
            self.calls.append(url.rsplit('/', 1)[-1]); i = len(self.calls)
            if i == self.fail: raise OSError('secret must not escape')
            result = {'message_id': i}
            for k, (_, f) in kw.get('files', {}).items(): result[k] = {'file_size': len(f.read())}
            return Response(result)
    m = {'cast':['gandurollins'], 'telegram_delivery':{'schema_version':1,'editorial_review':True,'public_names':{'gandurollins':'Rollins'},'generated_images':['one.png','two.png'],'teasers':{p:f'Coming tomorrow on {p}! #PentaToon' for p in PLATFORMS},'reels':{'youtube':{'title':'Rollins has a surprise','description':'\n'.join(LINKS)+'\n#PentaToon','seo_tags':'cartoon, comedy'},'facebook':'Watch now! #PentaToon','instagram':'See the twist! #PentaToon'}}}
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp); final = out/'final.mp4'
        for p in [out/'one.png', out/'two.png', final]: p.write_bytes(b'fixture')
        f = Fake(); entries = deliver(m, final, out, 'fake', 'fake', f)
        assert f.calls == ['sendDocument']*2 + ['sendMessage']*3 + ['sendVideo'] + ['sendMessage']*3
        assert len(entries) == 9 and all(e['status']=='confirmed' for e in entries)
        assert entries[5]['step']=='video' and entries[5]['method']=='sendVideo'
        assert entries[5]['local_sha256']==hashlib.sha256(final.read_bytes()).hexdigest()
        (out/'telegram_delivery.json').unlink(); f = Fake(4)
        try: deliver(m, final, out, 'fake', 'fake', f)
        except RuntimeError as e: assert 'secret' not in str(e)
        else: raise AssertionError('Expected delivery stop')
        assert len(f.calls)==4 and json.loads((out/'telegram_delivery.json').read_text())[-1]['status']=='attempted_not_confirmed'
        (out/'telegram_delivery.json').unlink(); m['telegram_delivery']['generated_images']=[]
        f=Fake(); deliver(m, final, out, 'fake', 'fake', f)
        assert f.calls == ['sendMessage']*3+['sendVideo']+['sendMessage']*3
        (out/'telegram_delivery.json').unlink()
        with final.open('wb') as stream: stream.truncate(LIMIT+1)
        before=hashlib.sha256(final.read_bytes()).hexdigest()
        m['telegram_delivery']['generated_images']=['one.png','two.png']
        f=Fake(); entries=deliver(m,final,out,'fake','fake',f)
        assert f.calls==['sendDocument']*2+['sendMessage']*7
        assert entries[5]['step']=='video_artifact_notice' and all(e['status']=='confirmed' for e in entries)
        assert hashlib.sha256(final.read_bytes()).hexdigest()==before
        m['telegram_delivery']['reels']['facebook']='gandurollins #PentaToon'
        try: messages(m)
        except ValueError: pass
        else: raise AssertionError('Unsafe text accepted')
    print('TELEGRAM_DELIVERY_OFFLINE_OK')


if __name__ == '__main__':
    if sys.argv[1:] != ['--self-test']: raise SystemExit('Use --self-test for credential-free validation')
    self_test()

"""One manually approved fal.ai full-body action clip; no Google calls or paid retry."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlparse
import requests

ROOT = Path(__file__).resolve().parent
MODEL = 'fal-ai/kling-video/o3/pro/reference-to-video'
OUT = ROOT / 'output_fal_action_5s'
PLAN = ROOT / 'reels/fal_action_test_5s.json'
PATHS = ['characters/archive/roktaklu.png', 'characters/archive/ortanwa.png',
         'backgrounds/village_bg3.png', 'bgm/cartoon_comedy_1.mp3', 'assets/logo.png']
LINES = ["Oye Ortanwa, aaj kisko patak ke aaya be?"]

def require(ok, message):
    if not ok:
        raise RuntimeError(message)

def run(*args):
    return subprocess.run([str(x) for x in args], check=True, capture_output=True, text=True, timeout=180)

def ff(*args):
    return run('ffmpeg', '-hide_banner', '-nostdin', '-y', '-threads', '2', *args)

def plan():
    m = json.loads(PLAN.read_text())
    require(m['kind'] == 'manual_action_test' and m['production_hold'] is False, 'Production not enabled')
    require((m['provider'], m['model'], m['duration'], m['aspect_ratio'], m['resolution']) == ('fal.ai', MODEL, 5, '9:16', 'provider-pro'), 'Model settings changed')
    require([x['path'] for x in m['assets']] == PATHS, 'Asset paths changed')
    require([x['speaker'] for x in m['dialogue']] == ['roktaklu'] and [x['side'] for x in m['dialogue']] == ['LEFT'] and [x['text'] for x in m['dialogue']] == LINES, 'Story changed')
    refs = []
    for a in m['assets']:
        p = ROOT / a['path']
        require(p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(ROOT), 'Asset missing')
        b = p.read_bytes()
        require(len(b) == a['size_bytes'] and hashlib.sha256(b).hexdigest() == a['sha256'] and hashlib.sha1(f'blob {len(b)}\0'.encode()+b).hexdigest() == a['git_blob'], 'Asset hash mismatch: '+a['path'])
        ff('-v','error','-xerror','-i',p,'-f','null','-')
        if len(refs) < 3:
            require(b.startswith(b'\x89PNG\r\n\x1a\n'), 'Reference not PNG')
            refs.append('data:image/png;base64,'+base64.b64encode(b).decode('ascii'))
        print('ASSET_OK', a['path'], flush=True)
    prompt = "ACTION FIRST, uninterrupted 5s 9:16 full-body 3D cartoon comedy. @Image1 Roktaklu LEFT, @Image2 Ortanwa RIGHT, @Image3 sunny village path. Wide eye-level shot, both actors head to toe including shoes visible. Preserve exact outfits and identities, use references for appearance NOT static poses. 0-0.9s Roktaklu takes two quick grounded steps toward Ortanwa, knees bend, feet lift and plant, hips translate, arms swing; Ortanwa turns torso and shifts weight. 0.9-1.4s Roktaklu reaches out and playfully pats Ortanwa's near shoulder with his right palm; shoulder visibly recoils, natural hand contact. 1.4-3.9s Roktaklu chuckles and speaks exactly in Hindi/Bhojpuri: \"Oye Ortanwa, aaj kisko patak ke aaya be?\" while gesturing with free arm, continuously moving torso and legs. Ortanwa silently frowns, shifts weight and raises his near hand. 3.9-5s Ortanwa angrily brushes Roktaklu's hand away, turns his torso and steps back toward screen right; Roktaklu retracts hand and recoils naturally. Slight camera push-in in final reaction but both feet remain visible. Native original voice, footstep and shoulder pat sounds, no music, no extra words. No frozen neck-down bodies, mouth-only animation, talking heads, foot sliding, teleporting, side flips, costume swaps, extra limbs, cuts, text or extra actors. No camera gaze. Grounded shadows, sunny daylight, physically coherent full-body movement."
    require(m['shot'] == prompt, 'Action direction changed')
    return refs, prompt

def probe(p):
    return json.loads(run('ffprobe','-v','error','-count_frames','-show_streams','-show_format','-of','json',p).stdout)

def loud(p):
    s = ff('-i',p,'-af','loudnorm=I=-14:TP=-1.5:LRA=7:print_format=json','-f','null','-').stderr
    return json.loads(re.findall(r'\{[^{}]+\}',s,re.S)[-1])

def polish(raw, final):
    info = probe(raw)
    v = next((s for s in info['streams'] if s['codec_type']=='video'),None)
    require(v and any(s['codec_type']=='audio' for s in info['streams']) and abs(v['width']/v['height']-9/16)<.015 and abs(float(info['format']['duration'])-5)<.25, 'Expected native-audio portrait 5s')
    native = loud(raw)
    require(float(native['input_i']) > -55, 'Native audio absent or too quiet')
    with tempfile.TemporaryDirectory() as d:
        mix = Path(d)/'mix.wav'
        ff('-i',raw,'-stream_loop','-1','-i',ROOT/PATHS[3],'-filter_complex_threads','1','-filter_complex',
           '[0:a]aformat=sample_rates=48000:channel_layouts=stereo,apad=whole_dur=5,atrim=duration=5,asplit=2[voice][key];[1:a]aformat=sample_rates=48000:channel_layouts=stereo,atrim=duration=5,volume=-25dB,afade=t=out:st=4.7:d=0.3[bg];[bg][key]sidechaincompress=threshold=0.025:ratio=6:attack=20:release=250[duck];[voice][duck]amix=inputs=2:duration=first:normalize=0[out]',
           '-map','[out]','-t','5','-c:a','pcm_s16le',mix)
        stats=loud(mix)
        filt='loudnorm=I=-14:TP=-1.5:LRA=7:linear=true:'+':'.join(f'{k}={stats[v]}' for k,v in [('measured_I','input_i'),('measured_TP','input_tp'),('measured_LRA','input_lra'),('measured_thresh','input_thresh'),('offset','target_offset')])
        ff('-i',raw,'-i',ROOT/PATHS[4],'-i',mix,'-filter_complex_threads','1','-filter_complex',
           '[0:v]scale=720:1280:force_original_aspect_ratio=decrease,pad=720:1280:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=24,tpad=stop_mode=clone:stop_duration=0.25[base];[1:v]scale=108:-1[wm];[base][wm]overlay=24:100[v]',
           '-map','[v]','-map','2:a','-af',filt,'-ar','48000','-ac','2','-c:a','aac','-b:a','192k','-c:v','libx264','-threads','2','-pix_fmt','yuv420p','-r','24','-frames:v','120','-t','5','-movflags','+faststart',final)
    info=probe(final); v=next(s for s in info['streams'] if s['codec_type']=='video'); actual=loud(final)
    require((v['width'],v['height'],int(v['nb_read_frames']))==(720,1280,120) and any(s['codec_type']=='audio' for s in info['streams']) and abs(float(info['format']['duration'])-5)<.06, 'Final technical QA failed')
    require(abs(float(actual['input_i'])+14)<=1 and float(actual['input_tp'])<=-.9,'Final audio QA failed')
    ff('-v','error','-xerror','-i',final,'-f','null','-')
    print('FINAL_QA_OK',actual,flush=True)

def fixture():
    with tempfile.TemporaryDirectory() as d:
        raw=Path(d)/'raw.mp4'; final=Path(d)/'final.mp4'
        ff('-f','lavfi','-i','color=c=gray:s=720x1280:r=24:d=5','-f','lavfi','-i','sine=frequency=500:sample_rate=48000:duration=5','-c:v','libx264','-threads','2','-c:a','aac','-t','5',raw)
        polish(raw,final)
    print('LOCAL_FIXTURE_OK: synthetic, no provider or Telegram calls',flush=True)

def log(message):
    print(message, flush=True)

def secret(name):
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing repository secret: {name}")
    return value

def queue_url(url):
    p=urlparse(url)
    if p.scheme!="https" or p.hostname!="queue.fal.run" or p.username or p.password or p.port not in (None,443):
        raise RuntimeError("Unexpected queue URL")
    return url

def checked(r,stage):
    if not 200<=r.status_code<300:
        # Avoid printing request bodies or signed URLs/credentials.
        raise RuntimeError(f"{stage}: HTTP {r.status_code}; stop, no automatic retry")
    return r

def telegram_preflight(token, chat):
    url = f"https://api.telegram.org/bot{token}"
    me = checked(requests.get(url+"/getMe",timeout=30),"Telegram getMe").json()
    if not me.get("ok"):
        raise RuntimeError("Telegram bot verification failed")
    member = checked(requests.post(url+"/getChatMember",data={"chat_id":chat,"user_id":me["result"]["id"]},timeout=30),"Telegram channel access").json()
    role = member.get("result",{})
    if not member.get("ok") or role.get("status") not in ("creator","administrator") or (role.get("status")=="administrator" and role.get("can_post_messages") is False):
        raise RuntimeError("Telegram bot must be an administrator allowed to post to channel")
    log("Telegram channel posting permission preflight OK")

def send(final, token, chat, *, caption='Pentatoon | 5s action test review'):
    """Deliver the original rendered MP4 as a Telegram file, never as a compressed video message."""
    size = final.stat().st_size
    if size > 49_000_000:
        raise RuntimeError("Final file exceeds conservative Telegram document upload limit; artifact retained")
    with final.open("rb") as f:
        r = checked(requests.post(
            f"https://api.telegram.org/bot{token}/sendDocument",
            data={"chat_id": chat, "caption": caption, "disable_content_type_detection": "true"},
            files={"document": (final.name, f, "video/mp4")},
            timeout=(30, 300), allow_redirects=False), "Telegram sendDocument").json()
    if not r.get("ok"):
        raise RuntimeError("Telegram returned unsuccessful document delivery")
    document = r.get("result", {}).get("document")
    if not document:
        raise RuntimeError("Telegram did not confirm document delivery; check channel before retrying")
    if document.get("file_size") is not None and document["file_size"] != size:
        raise RuntimeError("Telegram document size differs from local MP4; check channel and retained artifact")
    log(f"Telegram delivered as document: message_id={r['result']['message_id']}, bytes={size}")
    return r['result']['message_id']

def generate(s,n,urls,prompt):
    payload={"prompt":prompt,"image_urls":urls,"duration":"5","aspect_ratio":"9:16","generate_audio":True}
    log(f"Scene {n}: submitting one fal generation request; no retry")
    res=checked(s.post("https://queue.fal.run/"+MODEL,json=payload,headers={"X-Fal-No-Retry":"1"},timeout=(20,120),allow_redirects=False),f"Scene {n} submit").json()
    rid=res["request_id"]
    (OUT/f"scene_{n}_request_id.txt").write_text(str(rid)+"\n",encoding="utf-8")
    log(f"Scene {n}: request ID {rid}")
    status_url=queue_url(res["status_url"])
    response_url=queue_url(res["response_url"])
    deadline=time.monotonic()+1200
    while time.monotonic()<deadline:
        status=checked(s.get(status_url,timeout=45,allow_redirects=False),f"Scene {n} status").json()
        state=status["status"]
        if state=="COMPLETED":
            break
        if state not in ("IN_QUEUE","IN_PROGRESS"):
            raise RuntimeError(f"Scene {n}: provider did not complete; no retry")
        time.sleep(10)
    else:
        raise RuntimeError(f"Scene {n}: polling deadline exceeded; check request ID, no retry")
    result=checked(s.get(response_url,timeout=90,allow_redirects=False),f"Scene {n} result").json()
    if result.get("error") or not isinstance(result.get("video"),dict):
        raise RuntimeError(f"Scene {n}: no video returned; stop")
    url=result["video"]["url"];p=urlparse(url)
    if p.scheme!="https" or not p.hostname or not (p.hostname=="fal.media" or p.hostname.endswith(".fal.media")) or p.username or p.password or p.port not in (None,443):
        raise RuntimeError("Unexpected result download host")
    dest=OUT/f"scene_{n}_raw.mp4"
    with requests.get(url,stream=True,timeout=(20,90),allow_redirects=False) as r:
        checked(r,"Video download")
        size=0
        with dest.open("wb") as out:
            for chunk in r.iter_content(1024*1024):
                size+=len(chunk)
                if size>200_000_000:
                    raise RuntimeError("Video download exceeds size limit")
                out.write(chunk)
    require(dest.stat().st_size > 0, 'Empty provider video')
    return dest

def main():
    refs,prompt=plan()
    if sys.argv[1:]==['--preflight']:
        fixture(); return
    require(sys.argv[1:]==['--approve-paid'] and os.getenv('GITHUB_EVENT_NAME')=='workflow_dispatch' and os.getenv('GITHUB_REF')=='refs/heads/main' and os.getenv('GITHUB_RUN_ATTEMPT')=='1','Fresh explicit manual approval required')
    OUT.mkdir(exist_ok=False)
    (OUT/'prompt.txt').write_text(prompt)
    (OUT/'manifest.json').write_text(PLAN.read_text())
    def ledger(state):
        (OUT/'ledger.json').write_text(json.dumps({'state':state,'model':MODEL,'estimated_usd':0.70,'actual_billed_usd':None},indent=2))
    ledger('preflight')
    key,token,chat=(secret(x) for x in ('FAL_KEY','TELEGRAM_TOKEN','TELEGRAM_CHAT_ID'))
    telegram_preflight(token,chat)
    with requests.Session() as s:
        s.mount('https://',requests.adapters.HTTPAdapter(max_retries=0)); s.headers.update({'Authorization':'Key '+key})
        ledger('submission_attempted_billing_unknown')
        raw=generate(s,1,refs,prompt)
    ledger('raw_video_received')
    ff('-i',raw,'-vf','fps=2,scale=180:-2,tile=5x2','-frames:v','1',OUT/'action_contact_sheet.jpg')
    final=OUT/'pentatoon_action_5s.mp4'
    polish(raw,final)
    ledger('delivery_attempted_not_confirmed')
    message_id=send(final,token,chat)
    ledger('telegram_document_confirmed')
    (OUT/'telegram_message_id.txt').write_text(str(message_id)+'\n')

if __name__=='__main__':
    try:
        main()
    except Exception as e:
        print('STOPPED_NO_RETRY:', type(e).__name__, flush=True)
        if isinstance(e, RuntimeError):
            print(str(e), flush=True)
        sys.exit(1)

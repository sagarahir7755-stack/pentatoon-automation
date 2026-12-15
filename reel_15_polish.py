"""Reel 15 local-only cinematic polish. No external services or provider calls."""
import array
import json
import math
import statistics
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from reel_15_audio import mix_audio, check_final

RATE = 48000
FPS = 24


def pcm(path, seconds, cin):
    raw = subprocess.check_output([
        'ffmpeg','-nostdin','-v','error','-i',str(path),'-map','0:a:0',
        '-vn','-t',str(seconds),'-ar',str(RATE),'-ac','2','-f','s16le','pipe:1'], timeout=60)
    count = seconds * RATE * 4
    cin.require(len(raw) >= count - RATE*4//FPS - 4, 'Materially short audio')
    a = array.array('h', raw[:count].ljust(count, b'\0'))
    if sys.byteorder != 'little':
        a.byteswap()
    return a


def rms(a):
    return math.sqrt(sum(v*v for v in a)/max(1,len(a)))


def impact_candidate(path, audio, window, seconds):
    # Actual media evidence, not blind planned timestamp. Conservative audio
    # transient + nearby picture-motion test; semantic identity remains reviewable.
    step = RATE//100 * 2
    env = [rms(audio[i:i+step]) for i in range(0,len(audio),step)]
    lo, hi = (round(x*100) for x in window['search'])
    base = max(60.0, statistics.median(env[lo:hi]))
    candidates = [i for i in range(max(lo,3),min(hi,len(env)-2))
                  if env[i] >= max(650,base*3.5) and env[i] >= 2.2*max(60,statistics.mean(env[i-3:i]))]
    if not candidates:
        return None, 'No clear isolated audio onset'
    best = max(candidates,key=lambda i:max(env[i:i+3]))
    strength = max(env[best:best+3])
    if any(abs(i-best)>18 and max(env[i:i+3])>.70*strength for i in candidates):
        return None, 'Competing audio transients'
    raw = subprocess.check_output(['ffmpeg','-nostdin','-v','error','-i',str(path),'-an',
        '-vf','fps=12,scale=90:160,format=gray','-threads','1','-f','rawvideo','pipe:1'],timeout=60)
    n = 90*160
    frame = round(best/100*12)
    motion=[]
    for j in range(max(1,frame-2),min(len(raw)//n,frame+3)):
        a,b=raw[(j-1)*n:j*n],raw[j*n:(j+1)*n]
        motion.append(sum(abs(x-y) for x,y in zip(a,b))/n)
    if not motion or max(motion)<1.5:
        return None,'Audio onset lacks nearby picture motion'
    return best/100, 'Actual audio onset and nearby motion; semantic/face review required'


def video_filter(impacts):
    base='scale=720:1280:force_original_aspect_ratio=decrease,pad=720:1280:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=24,tpad=stop_mode=clone:stop_duration=0.05'
    if not impacts:
        return base
    firsts=[round(impact*FPS) for impact in impacts]
    cond='+'.join(f'between(on,{first},{first+3})' for first in firsts)
    # 4 frames = 0.167s at 24fps; crop is bounded, watermark applied later.
    return base + (f",scale=1440:2560,zoompan=z='if({cond},1.07,1)'"
                   f":x='iw/2-iw/zoom/2+if({cond},4*sin(on*2),0)'"
                   f":y='ih/2-ih/zoom/2+if({cond},3*cos(on*2),0)'"
                   ":d=1:s=720x1280:fps=24,setsar=1")


def quiet_overlap(audios, story):
    # Only quiet, non-vocal, non-impact boundary material; no retiming or
    # overlap of dialogue. When native tracks are uncertain, keep hard cuts.
    n=round(.25*RATE)*2
    results=[]
    def busy(scene, lo, hi):
        events=scene['dialogue_turns']+scene.get('vocal_intervals',[])+scene.get('impact_intervals',[])
        return any(e['start']<hi and e['end']>lo for e in events)
    for i in range(len(audios)-1):
        a,b=audios[i],audios[i+1]
        s,t=story['scenes'][i:i+2]
        tail,head=a[-n:],b[:n]
        # Very quiet signal only; avoid any potentially audible speech/SFX.
        safe=(not busy(s,s['seconds']-.35,s['seconds']) and not busy(t,0,.35)
              and 5<rms(tail)<150 and 5<rms(head)<150
              and max(map(abs,tail))<650 and max(map(abs,head))<650)
        if safe:
            for j in range(0,n,2):
                f=j/n
                for ch in (0,1):
                    b[j+ch]=round(tail[j+ch]*(1-f)+head[j+ch]*f)
            results.append({'cut':s['end'],'mode':'0.25s quiet ambience L-cut; exact duration retained'})
        else:
            results.append({'cut':s['end'],'mode':'Clean native cut; overlap not verified safe, continuous BGM'})
    return results


def write_wave(path, data):
    if sys.byteorder!='little':
        data=array.array('h',data); data.byteswap()
    with wave.open(str(path),'wb') as w:
        w.setparams((2,2,RATE,len(data)//2,'NONE','not compressed'))
        w.writeframes(data.tobytes())


def assemble(cin, story, paths, durations, final, logo):
    cin.require(len(paths)==len(durations)==11 and sum(durations)==68,'Timeline mismatch')
    work=final.parent; audios=[]; decisions={}; vids=[]; hits=[]
    windows=story['postprocess']['impact_windows']
    for i,(path,d) in enumerate(zip(paths,durations),1):
        cin.core.validate(path,d)
        info=cin.core.inspect(path)
        for kind in ('video','audio'):
            stream=next(x for x in info['streams'] if x['codec_type']==kind)
            cin.require(float(stream.get('duration',info['format']['duration']))>=d-1/FPS-.005,'Materially short shot')
        a=pcm(path,d,cin); audios.append(a)
        zoom=[]
        for w in (w for w in windows if w['scene']==i):
            onset,reason=impact_candidate(path,a,w,d)
            decisions[w['id']]={'scene':i,'planned':w['planned'],'detected':onset,'reason':reason,'semantic_verified':False,'zoom':bool(w['zoom'] and onset is not None)}
            if onset is not None:
                hits.append(story['scenes'][i-1]['start']+onset)
                if w['zoom']:
                    zoom.append(onset)
        vf=video_filter(zoom)
        if i==11:
            vf+=',trim=end_frame=132,tpad=stop_mode=clone:stop_duration=0.5'
        vid=work/f'shot_{i}_video.mp4'
        cin.ff('-i',path,'-map','0:v:0','-an','-vf',vf,
            '-frames:v',str(d*FPS),'-c:v','libx264','-threads','2','-preset','veryfast','-crf','20','-pix_fmt','yuv420p',vid)
        cin.require(int(cin.core.inspect(vid)['streams'][0]['nb_frames'])==d*FPS,'Shot frame count mismatch')
        vids.append(vid)
    cuts=quiet_overlap(audios,story)
    native=array.array('h')
    for samples in audios:
        native.extend(samples)
    cin.require(len(native)==68*RATE*2,'Native audio length mismatch')
    write_wave(work/'native_joined.wav',native)
    encoded, loops=mix_audio(work/'native_joined.wav',cin.ROOT/story['bgm']['path'],work,confirmed_hits=hits,story=story)
    manifest=work/'concat.txt'; manifest.write_text(''.join(f"file '{v.name}'\nduration {d:.3f}\n" for v,d in zip(vids,durations)))
    graph='[1:v]format=rgba,scale=96:96:force_original_aspect_ratio=decrease[logo];[0:v][logo]overlay=x=48:y=180:eof_action=repeat:repeatlast=1:shortest=0,format=yuv420p[v]'
    cin.ff('-filter_complex_threads','1','-f','concat','-safe','1','-i',manifest,'-i',logo,'-i',encoded,
        '-filter_complex',graph,'-map','[v]','-map','2:a:0','-c:v','libx264','-threads','2','-preset','veryfast','-crf','20','-maxrate','5M','-bufsize','10M','-pix_fmt','yuv420p','-c:a','copy','-t','68','-movflags','+faststart',final)
    cin.exact(final,68)
    report=check_final(final)
    report.update({'impact_decisions':decisions,'confirmed_hit_seconds':hits,'cuts':cuts,'bgm':story['bgm']['path'],'music_loops':loops,'base_gain_db':-19,'final_visual_hold_seconds':0.5,'semantic_review':'Required: actual impact, face framing, speaker identity, native speech, continuity and listening. Ambiguous impacts omitted, no paid retry.'})
    (work/'continuity_report.json').write_text(json.dumps(report,indent=2))
    cin.log('REEL_15_FINAL_QA: '+json.dumps(report))

def fixture_check(cin, story, durations):
    with tempfile.TemporaryDirectory() as tmp:
        work=Path(tmp); paths=[]
        windows=story['postprocess']['impact_windows']
        for i,d in enumerate(durations,1):
            f=work/f'fixture_{i}.mp4'
            audio=r'aevalsrc=0.008*sin(2*PI*440*t)'
            filters=[]
            for w in (w for w in windows if w['scene']==i):
                h=w['planned']
                audio+=rf'+if(between(t\,{h}\,{h+.035})\,0.55*sin(2*PI*900*t)\,0)'
                filters.append(f"drawbox=x=0:y=0:w=iw:h=ih:color=white:t=fill:enable='between(t,{h},{h+.18})'")
            audio+=':s=48000'
            vf=','.join(filters) or 'null'
            cin.ff('-f','lavfi','-i','testsrc2=size=180x320:rate=24','-f','lavfi','-i',audio,'-vf',vf,'-t',str(d),'-c:v','libx264','-threads','2','-pix_fmt','yuv420p','-c:a','aac',f)
            paths.append(f)
        assemble(cin,story,paths,durations,work/'fixture_final.mp4',cin.WATERMARK)
        report=json.loads((work/'continuity_report.json').read_text())
        cin.require(all(report['impact_decisions'][w['id']]['detected'] is not None for w in windows),'Synthetic impact detector did not exercise every effect branch')
        (cin.OUT/'reel15_full_fixture_report.json').write_text(json.dumps(report,indent=2))
    cin.log('REEL_15_FULL_FIXTURE_OK: synthetic fixtures, no provider or Telegram calls')

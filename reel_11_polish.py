"""Reel 11 local-only cinematic polish. No external services or provider calls."""
import array
import json
import math
import statistics
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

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


def video_filter(impact):
    base='scale=720:1280:force_original_aspect_ratio=decrease,pad=720:1280:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=24,tpad=stop_mode=clone:stop_duration=0.05'
    if impact is None:
        return base
    first=round(impact*FPS)
    cond=f'between(on,{first},{first+3})'
    # 4 frames = 0.167s at 24fps; crop is bounded, watermark applied later.
    return base + (f",scale=1440:2560,zoompan=z='if({cond},1.06,1)'"
                   f":x='iw/2-iw/zoom/2+if({cond},4*sin(on*2),0)'"
                   f":y='ih/2-ih/zoom/2+if({cond},3*cos(on*2),0)'"
                   ":d=1:s=720x1280:fps=24,setsar=1")


def quiet_overlap(audios, story):
    # Only quiet, non-vocal, non-impact boundary material; no retiming or
    # overlap of dialogue. When native tracks are uncertain, keep hard cuts.
    n=round(.25*RATE)*2
    results=[]
    def busy(scene, lo, hi):
        events=scene['dialogue_turns']+scene.get('vocal_intervals',[])+[b for b in scene['beats'] if b['impact']]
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


def mix(audios, story, impacts, work):
    native=array.array('h')
    for a in audios: native.extend(a)
    total=story['total_seconds']; frames=total*RATE
    assert len(native)==frames*2
    intervals=[(s['start']+e['start'],s['start']+e['end']) for s in story['scenes']
               for e in s['dialogue_turns']+s.get('vocal_intervals',[])]
    hits=[s['start']+impacts[s['number']] for s in story['scenes'] if s['number'] in impacts]
    def gain(t):
        duck=1.0
        for a,b in intervals:
            if a-.1<=t<=b+.1:
                duck=min(duck,.30+.70*min(1,max(a-t,t-b,0)/.1))
        for h in hits:
            if h-.22<=t<h-.20: duck=min(duck,(h-.20-t)/.02)
            elif h-.20<=t<=h+.15: duck=0
            elif h+.15<t<h+.30: duck=min(duck,(t-h-.15)/.15)
        return duck*min(1,t/.18,max(0,(total-t)/.28))
    block=480; gains=[gain(i*.01) for i in range(total*100+1)]
    music=array.array('h'); out=array.array('h')
    beat=60/104; pitches=(196.,293.66,261.63,220.,293.66,196.,246.94,220.)
    for i in range(frames):
        t=i/RATE; k=int(t/beat); p=t-k*beat; f=pitches[k%len(pitches)]
        pluck=min(1,p/.012)*math.exp(-13*p)*(math.sin(2*math.pi*f*p)+.22*math.sin(4*math.pi*f*p))
        drum=min(1,p/.008)*math.exp(-24*p)*math.sin(2*math.pi*(110*p-30*p*p))
        j,rem=divmod(i,block); g=gains[j]+(gains[j+1]-gains[j])*rem/block
        sample=round(800*(.72*pluck+.28*drum)*g)
        music.extend((sample,sample))
        out.extend((round(native[2*i]*.9)+sample,round(native[2*i+1]*.9)+sample))
    write_wave(work/'original_bgm.wav',music)
    write_wave(work/'mixed_audio.wav',out)
    return work/'mixed_audio.wav'


def measure(path):
    p=subprocess.run(['ffmpeg','-nostdin','-hide_banner','-v','info','-i',str(path),'-map','0:a:0','-vn',
        '-af','loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json','-f','null','-'],
        capture_output=True,text=True,check=True,timeout=120)
    start=p.stderr.rfind('{'); end=p.stderr.rfind('}')
    if start<0 or end<start: raise RuntimeError('Missing loudness measurement')
    return json.loads(p.stderr[start:end+1])


def normalized_filter(stats):
    mapping={'measured_I':'input_i','measured_TP':'input_tp','measured_LRA':'input_lra','measured_thresh':'input_thresh','offset':'target_offset'}
    vals={k:float(stats[v]) for k,v in mapping.items()}
    if not all(math.isfinite(x) for x in vals.values()): raise RuntimeError('Invalid loudness measurement')
    return 'loudnorm=I=-14:TP=-1.5:LRA=11:linear=true:'+':'.join(f'{k}={v}' for k,v in vals.items())


def normalize_audio(cin, mixed, work):
    # Measure the complete mix, then apply all measured loudnorm parameters.
    # A lossless 48 kHz intermediate makes the two passes independent of video
    # filter scheduling and keeps dynamic loudnorm's 192 kHz output explicit.
    stats=measure(mixed)
    af=normalized_filter(stats)
    normalized=work/'normalized_audio.wav'
    cin.ff('-i',mixed,'-map','0:a:0','-vn','-af',af,
        '-ar','48000','-ac','2','-c:a','pcm_f32le',normalized)
    encoded=work/'normalized_audio.m4a'
    def encode(gain_db=0.0):
        cin.ff('-i',normalized,'-map','0:a:0','-vn','-af',f'volume={gain_db:.3f}dB',
            '-c:a','aac','-ar','48000','-ac','2','-b:a','160k',encoded)
    encode()
    aac_stats=measure(encoded)
    peak=float(aac_stats['input_tp'])
    cin.require(math.isfinite(peak),'Invalid AAC true peak')
    gain_db=0.0
    # AAC can overshoot the PCM true-peak target. One bounded local correction
    # from the lossless intermediate (never a provider call or AAC re-encode).
    if peak>-1.0:
        gain_db=-1.5-peak
        encode(gain_db)
    cin.log(f'REEL_11_LOUDNORM: input={stats["input_i"]} LUFS; initial AAC peak={peak:.2f} dBTP; AAC headroom correction={gain_db:.2f} dB')
    return encoded, gain_db


def assemble(cin, story, paths, durations, final, logo):
    cin.require(len(paths)==len(durations)==9 and sum(durations)==57,'Timeline mismatch')
    work=final.parent; audios=[]; impacts={}; decisions={}; vids=[]
    windows={x['scene']:x for x in story['postprocess']['impact_windows']}
    for i,(path,d) in enumerate(zip(paths,durations),1):
        cin.core.validate(path,d)
        info=cin.core.inspect(path)
        for kind in ('video','audio'):
            stream=next(x for x in info['streams'] if x['codec_type']==kind)
            cin.require(float(stream.get('duration',info['format']['duration']))>=d-1/FPS-.005,'Materially short shot')
        a=pcm(path,d,cin); audios.append(a)
        if i in windows:
            onset,reason=impact_candidate(path,a,windows[i],d)
            decisions[str(i)]={'planned':windows[i]['planned'],'detected':onset,'reason':reason,'semantic_verified':False}
            if onset is not None: impacts[i]=onset
        vid=work/f'shot_{i}_video.mp4'
        cin.ff('-i',path,'-map','0:v:0','-an','-vf',video_filter(impacts.get(i)),
            '-frames:v',str(d*FPS),'-c:v','libx264','-threads','2','-preset','veryfast','-crf','20','-pix_fmt','yuv420p',vid)
        cin.require(int(cin.core.inspect(vid)['streams'][0]['nb_frames'])==d*FPS,'Shot frame count mismatch')
        vids.append(vid)
    cuts=quiet_overlap(audios,story)
    mixed=mix(audios,story,impacts,work)
    encoded, gain_db=normalize_audio(cin,mixed,work)
    manifest=work/'concat.txt'; manifest.write_text(''.join(f"file '{v.name}'\nduration {d:.3f}\n" for v,d in zip(vids,durations)))
    graph='[1:v]format=rgba,scale=96:96:force_original_aspect_ratio=decrease[logo];[0:v][logo]overlay=x=48:y=180:eof_action=repeat:repeatlast=1:shortest=0,format=yuv420p[v]'
    cin.ff('-filter_complex_threads','1','-f','concat','-safe','1','-i',manifest,'-i',logo,'-i',encoded,
        '-filter_complex',graph,'-map','[v]','-map','2:a:0','-c:v','libx264','-threads','2','-preset','veryfast','-crf','20','-maxrate','5M','-bufsize','10M','-pix_fmt','yuv420p','-c:a','copy','-t','57','-movflags','+faststart',final)
    cin.exact(final,57)
    actual=measure(final)
    integrated,peak=float(actual['input_i']),float(actual['input_tp'])
    report={'duration':57,'frames':1368,'impact_decisions':decisions,'cuts':cuts,'bgm':'original procedural pluck/percussion; timed dialogue ducking and detected impact dips','loudness_target':-14,'loudness_qa_range_lufs':[-16.5,-12.0],'true_peak_target_dbtp':-1.5,'true_peak_qa_ceiling_dbtp':-1.0,'aac_headroom_correction_db':gain_db,'measured_lufs':integrated,'true_peak_dbtp':peak,'semantic_review':'Required: exact impact timing, face framing, native dialogue, visual identity, continuity and audio mix. Ambiguous impacts safely omitted, not automatically regenerated.'}
    (work/'continuity_report.json').write_text(json.dumps(report,indent=2))
    cin.log(f'REEL_11_FINAL_AUDIO_QA: {integrated:.2f} LUFS, {peak:.2f} dBTP')
    cin.require(math.isfinite(integrated) and -16.5<=integrated<=-12.0 and
                math.isfinite(peak) and peak<=-1.0,
                'Final loudness outside tolerance; retained for review')


def fixture_check(cin, story, durations):
    with tempfile.TemporaryDirectory() as tmp:
        work=Path(tmp); paths=[]
        windows={x['scene']:x for x in story['postprocess']['impact_windows']}
        for i,d in enumerate(durations,1):
            f=work/f'fixture_{i}.mp4'; h=windows.get(i,{}).get('planned')
            # The synthetic media exercises the actual transient + picture motion branch.
            audio='sine=frequency=440:sample_rate=48000'
            if h is None:
                audio=f'aevalsrc=0.01*sin(2*PI*440*t):s=48000'
                vf='null'
            else:
                audio=rf"aevalsrc=0.008*sin(2*PI*440*t)+if(between(t\,{h}\,{h+.035})\,0.55*sin(2*PI*900*t)\,0):s=48000"
                vf=f"drawbox=x=0:y=0:w=iw:h=ih:color=white:t=fill:enable='between(t,{h},{h+.18})'"
            cin.ff('-f','lavfi','-i','testsrc2=size=180x320:rate=24','-f','lavfi','-i',audio,'-vf',vf,'-t',str(d),'-c:v','libx264','-threads','2','-pix_fmt','yuv420p','-c:a','aac',f)
            paths.append(f)
        assemble(cin,story,paths,durations,work/'fixture_final.mp4',cin.WATERMARK)
        report=json.loads((work/'continuity_report.json').read_text())
        cin.require(all(report['impact_decisions'][str(i)]['detected'] is not None for i in windows),'Synthetic impact detector did not exercise effect branch')
    cin.log('REEL_11_LOCAL_POLISH_OK: synthetic fixtures, no provider or Telegram calls')

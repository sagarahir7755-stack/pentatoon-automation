"""Reel 17+ local retention and impact helpers."""
import copy
import math
import statistics
import subprocess

FPS=24
RATE=48000
SPF=2000
SFX={'slap':'slap_whip.wav','slam':'slam_thud.wav','dizzy':'dizzy_boing.wav','chase':'chase_bongo.wav'}

def require(ok,message):
    if not ok: raise ValueError(message)

def validate(story):
    from cinematic_continuity import validate_plan, stage_side
    validate_plan(story)
    pp=story['postprocess']
    require(pp['final_visual_hold_seconds']==0.0,'No final freeze')
    first=story['scenes'][0]
    require(first['continuity'].get('mid_action_hook') is True and 'frame 1' in first['prompt'].lower() and 'mid-action' in first['prompt'].lower(),'Frame-1 hook required')
    stage_sides={}
    for s in story['scenes']:
        c=s['continuity']; prompt=s['prompt'].lower()
        for who,side in c['sides'].items():
            key=(c['stage'],who)
            if story['reel'] >= 18:
                side=s.get('stage_positions',{}).get(who,side)
            require(key not in stage_sides or stage_sides[key]==stage_side(side),'Stage side changed after cutaway')
            stage_sides[key]=stage_side(side)
        turns=s['dialogue_turns']
        if turns:
            require(max(x['end'] for x in turns)<=s['seconds']-.35+1e-7 and '0.35s' in prompt and 'silently' in prompt,'Dialogue reaction tail missing')
            for turn in turns:
                speaker=turn['speaker']
                require(f'{speaker.lower()} speaks with clear expressive lip-sync' in prompt,'Speaker prompt lock')
                for listener in s['visible']:
                    if listener!=speaker:
                        require(f'{listener.lower()} listens silently with mouth firmly closed and reactive eyebrows' in prompt,'Listener prompt lock')
        if c['kind']=='chase':
            p=pp['running_pan'].get(str(s['number']),{})
            require(p.get('zoom')==1.12 and p.get('direction')==c['travel'],'Progressive pan lock')
            require('treadmill' in prompt and 'background' in prompt and 'tracking' in prompt,'Anti-treadmill lock')
    for w in pp['impact_windows']:
        require(w.get('sfx') in ('slap','slam') and w['zoom'] is True,'Impact type/zoom required')
    for e in pp.get('sfx_events',[]):
        require(e['kind'] in ('dizzy','chase') and 1<=e['scene']<=len(story['scenes']) and 0<=e['at']<story['scenes'][e['scene']-1]['seconds'],'SFX event invalid')
    return True

def motion(path):
    data=subprocess.check_output(['ffmpeg','-nostdin','-v','error','-i',str(path),'-an','-vf','fps=24,scale=90:160,format=gray','-threads','1','-f','rawvideo','pipe:1'],timeout=90)
    n=90*160
    require(len(data)>=2*n and len(data)%n==0,'Motion sample unavailable')
    return [0.0]+[sum(abs(a-b) for a,b in zip(data[i-n:i],data[i:i+n]))/n for i in range(n,len(data),n)]

def impact_motion(moves,w):
    lo=max(1,math.ceil(w['search'][0]*FPS)); hi=min(len(moves)-1,math.floor(w['search'][1]*FPS))
    if hi<lo: return None,'No usable motion window'
    indexes=range(lo,hi+1)
    baseline=statistics.median(moves[max(1,lo-8):min(len(moves),hi+9)])
    best=max(indexes,key=lambda i:moves[i])
    if moves[best]>=max(2.5,1.6*baseline) and not any(abs(i-best)>4 and moves[i]>.9*moves[best] for i in indexes):
        return best/FPS,'Motion-spike fallback; semantic review required'
    i=round(w['planned']*FPS)
    if w.get('allow_planned_fallback') is True and lo<=i<=hi and max(moves[max(lo,i-2):min(hi+1,i+3)])>=1.5:
        return i/FPS,'Approved planned fallback with nearby motion; review required'
    return None,'Uncorroborated impact omitted; manual review required'

def camera_filter(scene,frames,dialogue_index):
    c=scene['continuity']
    if c['kind']=='chase':
        x=f'86*min(1,max(0,t/{max(1,frames-1)/FPS:.9f}))'
        if c['travel']=='left': x='86-('+x+')'
        return f",scale=806:1434:flags=lanczos,crop=720:1280:x='{x}':y=77,setsar=1"
    if c['kind']=='dialogue':
        progress=f'min(1,on/{max(1,frames-1)})'
        z=f'1+0.045*{progress}' if dialogue_index%2 else f'1.045-0.045*{progress}'
        return f",scale=1440:2560,zoompan=z='{z}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=1:s=720x1280:fps=24,setsar=1"
    return ''

def flash_filter(times):
    frames=sorted(set(max(0,round(t*FPS)) for t in times))
    if not frames: return ''
    return ",drawbox=x=0:y=0:w=iw:h=ih:color=white@0.30:t=fill:enable='"+'+'.join(f'eq(n,{f})' for f in frames)+"'"

def trim_bounds(scene,samples,moves,parts,map_time,keyframes,first,last):
    frames=sum(c for a,b,c in parts)
    if not (first or last): return 0,0
    events=scene['dialogue_turns']+scene.get('vocal_intervals',[])+scene.get('impact_intervals',[])
    protected=[(e['start'],e['end']) for e in events]+[(k,k+.15) for k in keyframes]
    active=[]
    for i in range(frames):
        a=samples[i*SPF*2:(i+1)*SPF*2]
        if a and (max(map(abs,a))>=650 or math.sqrt(sum(x*x for x in a)/len(a))>=150): active.append(i)
    for i,v in enumerate(moves):
        if v>=2.5: active.append(min(frames-1,round(map_time(min(i/FPS,parts[-1][1]/FPS),parts)*FPS)))
    if not active: return 0,0
    earliest=min([frames]+[max(0,math.floor(a*FPS)) for a,b in protected])
    latest=max([0]+[math.ceil(b*FPS) for a,b in protected])
    head=min(12,max(0,min(active)-1),earliest) if first else 0
    tail=min(6,max(0,frames-1-max(active)),max(0,frames-latest)) if last else 0
    if frames-head-tail<4: return 0,0
    return head,tail

def required_tail(event):
    singing=event.get('singing') is True or event.get('type') in ('humming','singing')
    return 1.5 if singing else .6


def trimmed_story(rendered,trims):
    out=copy.deepcopy(rendered); cursor=0
    for s in out['scenes']:
        h,t=trims[s['number']]; frames=round(s['seconds']*FPS)-h-t; shift=h/FPS
        for e in s['dialogue_turns']+s.get('vocal_intervals',[])+s.get('impact_intervals',[]):
            e['start']-=shift; e['end']-=shift
            require(e['start']>=-1e-8 and e['end']<=frames/FPS+1e-8,'Trim crosses event')
        if out['reel']>=21:
            for e in s['dialogue_turns']+s.get('vocal_intervals',[]):
                require(frames/FPS-e['end']>=required_tail(e)-1e-7,'Retimed reaction tail too short')
        s['start']=cursor/FPS; s['seconds']=frames/FPS; cursor+=frames; s['end']=cursor/FPS
    for k in ([] if out['reel']>=21 else out['telegram_delivery']['keyframe_fallback']):
        k['offset_seconds']-=trims[k['scene']][0]/FPS
        require(0<=k['offset_seconds']<out['scenes'][k['scene']-1]['seconds']-.1,'Trim crosses teaser')
    for w in out['postprocess']['impact_windows']:
        shift=trims[w['scene']][0]/FPS
        w['planned']-=shift; w['search']=[v-shift for v in w['search']]
    if out['reel']>=21:
        events=out['postprocess'].get('sfx_events',[])
        for e in events:
            e['at']-=trims[e['scene']][0]/FPS
        out['postprocess']['sfx_events']=[e for e in events if 0<=e['at']<out['scenes'][e['scene']-1]['seconds']]
    out['frames']=cursor; out['total_seconds']=cursor/FPS
    return out

def mix_sfx(native,root,work,events,frames):
    from reel_17_audio import ff
    n=frames*SPF
    valid=[]; report=[]
    for kind,at in events:
        p=root/'sfx'/SFX[kind]
        if not p.is_file() or p.is_symlink():
            report.append({'kind':kind,'at':at,'status':'absent_skipped'}); continue
        if not 0<=at<frames/FPS: continue
        valid.append((p,kind,round(at*RATE)))
        report.append({'kind':kind,'at':at,'status':'mixed','gain_db':-12 if kind=='chase' else -10})
    if not valid: return native,report
    args=['-i',native]; graph=['[0:a]aformat=sample_fmts=flt:sample_rates=48000:channel_layouts=stereo[base]']; labels=['[base]']
    for i,(p,kind,offset) in enumerate(valid,1):
        args+=['-i',p]
        length=min(n-offset,RATE*(4 if kind=='chase' else 2))
        gain=-12 if kind=='chase' else -10
        graph.append(f'[{i}:a]aresample=48000,aformat=sample_fmts=flt:channel_layouts=stereo,atrim=end_sample={length},asetpts=PTS-STARTPTS,volume={gain}dB,adelay={offset}S:all=1[s{i}]')
        labels.append(f'[s{i}]')
    graph.append(''.join(labels)+f'amix=inputs={len(labels)}:duration=first:normalize=0,atrim=end_sample={n}[out]')
    dest=work/'native_with_sfx.wav'
    ff(*args,'-filter_complex',';'.join(graph),'-map','[out]','-c:a','pcm_f32le',dest)
    return dest,report

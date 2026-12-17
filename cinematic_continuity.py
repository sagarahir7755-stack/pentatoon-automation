"""Reel 17+ continuity: frame-preserving visual joins and safe ambience bridges."""
import math
import pentatoon_v2_extensions as ext
import subprocess
from pathlib import Path

FPS = 24
RATE = 48000
SHOTS = {'knee_up_two_shot', 'ots_medium_close_up', 'waist_up_medium_close_up',
         'full_body_action', 'side_lateral_tracking', 'front_3_4_chase', 'reaction_medium'}
DIALOGUE = {'knee_up_two_shot', 'ots_medium_close_up', 'waist_up_medium_close_up'}
SHOTS.update({'group_medium','reverse_medium'})
DIALOGUE.update({'group_medium','reverse_medium'})

def stage_side(slot):
    return {'far-left':'LEFT','mid-left':'LEFT','mid-right':'RIGHT','far-right':'RIGHT'}.get(slot,slot)

CHASE = {'side_lateral_tracking', 'front_3_4_chase'}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def validate_plan(story):
    """Structured directing metadata accompanies each actual generation prompt."""
    require(story['reel'] >= 17, 'Continuity applies to new reels only')
    scenes = story['scenes']
    require(len(scenes) >= 1, 'No scenes')
    for s in scenes:
        c = s['continuity']; visible = s['visible']; prompt = s['prompt'].lower()
        require(c['shot'] in SHOTS and c['kind'] in ('dialogue','action','chase','reaction','other'), f"Shot or kind invalid: clip {s['number']} {c['shot']}/{c['kind']}")
        require((c['shot']=='group_medium') == (len(visible)>2), 'Group camera/cast mismatch')
        if c['shot']=='reverse_medium':
            require(len(visible)==1 and 'reverse' in prompt and '3/4' in prompt, 'Reverse medium framing required')
        require(isinstance(c['stage'], str) and c['stage'], 'Stage required')
        ext.validate(s,visible)
        require(set(c['sides']) == set(visible) == set(c['poses']), 'Side/pose assignments required')
        require(all(v in (ext.SLOTS if len(visible)>2 else ('LEFT','RIGHT','CENTER')) for v in c['sides'].values()) and len(set(c['sides'].values())) == len(visible), 'Side lock invalid')
        require(all(isinstance(v,str) and v.strip() for v in c['poses'].values()), 'Explicit standing/falling role required')
        require(c['headroom_percent'] == 15 and c['eye_line'] == 'upper_third', 'Medium framing scale targets')
        require('15% headroom' in prompt and 'upper-third' in prompt and 'no camera stare' in prompt, 'Actual prompt scale/eyeline lock required')
        for who in visible:
            require(who.lower() in prompt and c['sides'][who].lower() in prompt and c['poses'][who].lower() in prompt, 'Actual prompt stage/pose lock required')
        if c['kind'] == 'dialogue':
            require(c['shot'] in DIALOGUE, 'Dialogue shot must alternate medium setups')
        if c['shot'] == 'ots_medium_close_up':
            require(len(visible) == 2 and 'over-the-shoulder' in prompt and '3/4' in prompt, 'OTS needs two original characters and 3/4 framing')
        if c['kind'] == 'chase':
            require(c['shot'] in CHASE and c.get('travel') in ('left','right'), 'Chase camera/direction lock')
        require(c.get('transition_direction','right') in ('left','right'), 'Wipe direction invalid')
    for a,b in zip(scenes,scenes[1:]):
        x,y=a['continuity'],b['continuity']
        if x['kind']==y['kind']=='dialogue':
            require(x['shot'] != y['shot'], 'Repeated dialogue camera setup')
        if x['kind']==y['kind']=='chase':
            require((x['shot'],y['shot']) == ('side_lateral_tracking','front_3_4_chase') and x['travel']==y['travel'], 'Chase requires distinct side-to-front camera and same travel')
        if x['stage']==y['stage']:
            for who in set(a['visible']) & set(b['visible']):
                p, q = x['sides'][who], y['sides'][who]
                if story['reel'] >= 18:
                    p = a.get('stage_positions', {}).get(who, p)
                    q = b.get('stage_positions', {}).get(who, q)
                require(stage_side(p)==stage_side(q), 'Same-stage screen-side flip')
    return True


def busy(scene, lo, hi):
    events = scene.get('dialogue_turns',[]) + scene.get('vocal_intervals',[]) + scene.get('impact_intervals',[])
    return any(e['start'] < hi and e['end'] > lo for e in events)


def quiet(samples):
    return bool(samples) and max(map(abs,samples)) < 650 and 5 < math.sqrt(sum(v*v for v in samples)/len(samples)) < 150


def bridge_audio(audios, rendered):
    """Quiet ambience only; no words/sound events retimed, no sample-count changes."""
    result=[]
    for i,(s,t) in enumerate(zip(rendered['scenes'], rendered['scenes'][1:])):
        a,b=audios[i:i+2]; applied=False
        for duration in (.25,):
            n=round(duration*RATE)*2
            if len(a)<n or len(b)<n or busy(s,s['seconds']-duration-.05,s['seconds']) or busy(t,0,duration+.05):
                continue
            tail,head=a[-n:],b[:n]
            if not (quiet(tail) and quiet(head)):
                continue
            # J/L ambience bridge on both sides, zero change to the timeline.
            for j in range(0,n,2):
                f=j/(n-2) if n>2 else 1
                for ch in (0,1):
                    k=j+ch
                    a[len(a)-n+k]=round(tail[k]*(1-.5*f)+head[ch]*.5*f)
                    b[k]=round(head[k]*(.5+.5*f)+tail[-2+ch]*(.5-.5*f))
            result.append({'cut':s['end'],'mode':'quiet J/L ambience bridge','seconds':duration}); applied=True; break
        if not applied:
            result.append({'cut':s['end'],'mode':'native audio cut; boundary not safe for overlap'})
    return result


def transitions(rendered):
    """Apply only within the incoming shot's opening; never shorten timeline."""
    decisions=[]
    for a,b in zip(rendered['scenes'],rendered['scenes'][1:]):
        x,y=a['continuity'],b['continuity']
        mode='cut'; duration=0.0
        if x['kind']==y['kind']=='dialogue':
            mode='fade'; duration=.10
        elif x['kind'] in ('action','chase') or y['kind'] in ('action','chase'):
            mode='wipe'+y.get('transition_direction',y.get('travel','right')); duration=.12
        # Keep speech, lip sync, impacts and reactions clean at the boundary.
        if mode!='cut' and (busy(a,max(0,a['seconds']-.13),a['seconds']) or busy(b,0,.13)):
            mode='cut'; duration=0.0
        decisions.append({'after':a['number'],'before':b['number'],'mode':mode,'seconds':duration})
    return decisions


def stitch_graph(rendered):
    """Use previous last frame as short outgoing handle; incoming timeline stays intact."""
    scenes=rendered['scenes']; joins=transitions(rendered); graph=[]
    for i,s in enumerate(scenes):
        frames=round(s['seconds']*FPS)
        require(frames>=4, 'Shot too short')
        chain=f'[{i}:v]fps=24,format=yuv444p,setsar=1,trim=end_frame={frames},settb=AVTB,setpts=N/(24*TB),fps=24,settb=AVTB'
        if i<len(joins) and joins[i]['mode']!='cut':
            graph.append(chain+f',split=2[main{i}][tail{i}]')
            graph.append(f'[tail{i}]trim=start_frame={frames-1}:end_frame={frames},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop=3,settb=AVTB,setpts=N/(24*TB),fps=24,settb=AVTB[hold{i}]')
        else:
            graph.append(chain+f'[main{i}]')
        if i and joins[i-1]['mode']!='cut':
            j=joins[i-1]
            graph.append(f'[hold{i-1}][main{i}]xfade=transition={j["mode"]}:duration={j["seconds"]:.2f}:offset=0,fps=24,trim=end_frame={frames},settb=AVTB,setpts=N/(24*TB)[shot{i}]')
        else:
            graph.append(f'[main{i}]null[shot{i}]')
    graph.append(''.join(f'[shot{i}]' for i in range(len(scenes)))+f'concat=n={len(scenes)}:v=1:a=0,fps=24,settb=AVTB,setpts=N/(24*TB)[stitched]')
    return ';'.join(graph),joins


def encode_final(paths, rendered, logo, audio, final):
    """One final CRF17 Full HD encode, no additional lossy intermediate."""
    graph,joins=stitch_graph(rendered)
    n=len(paths); frames=sum(round(s['seconds']*FPS) for s in rendered['scenes'])
    require(n==len(rendered['scenes']) and frames==rendered['frames'], 'Exact final timeline')
    graph+=f';[stitched]scale=1080:1920:flags=lanczos,cas=0.35,eq=contrast=1.04:saturation=1.06,setsar=1[base];[{n}:v]format=rgba,scale=144:144:force_original_aspect_ratio=decrease:flags=lanczos[logo];[base][logo]overlay=x=72:y=270:eof_action=repeat:repeatlast=1:shortest=0,format=yuv420p[v]'
    cmd=['ffmpeg','-nostdin','-y','-hide_banner','-loglevel','error','-filter_complex_threads','1']
    for p in paths:
        cmd+=['-threads','1','-i',str(p)]
    cmd+=['-i',str(logo),'-i',str(audio),'-filter_complex',graph,'-map','[v]','-map',f'{n+1}:a:0','-c:v','libx264','-threads','4','-preset','medium','-crf','17','-pix_fmt','yuv420p','-c:a','copy','-r','24','-fps_mode','cfr','-t',f'{frames/FPS:.9f}','-movflags','+faststart',str(final)]
    subprocess.run(cmd,check=True,timeout=900)
    return joins

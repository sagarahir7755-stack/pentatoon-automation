"""Local, frame-exact action retiming. No external service or generation call."""
import array
import pentatoon_v2_extensions as ext
import copy
import sys
import wave
from pathlib import Path

FPS=24
RATE=48000
SPF=RATE//FPS


def segments(frames, spec):
    out=[]; pos=0
    for item in spec:
        a,b,c=(item[k] for k in ('start_frame','end_frame','output_frames'))
        if not (type(a) is type(b) is type(c) is int and pos<=a<b<=frames and c>0 and 1.25<=(b-a)/c<=1.32):
            raise ValueError('Invalid action speed segment')
        if pos<a: out.append((pos,a,a-pos))
        out.append((a,b,c)); pos=b
    if pos<frames: out.append((pos,frames,frames-pos))
    return out


def map_time(t, parts):
    f=t*FPS; cursor=0
    for a,b,c in parts:
        if f<=b+1e-7:
            return (cursor+max(0,f-a)*c/(b-a))/FPS
        cursor+=c
    if abs(f-parts[-1][1])<1e-5: return cursor/FPS
    raise ValueError('Timestamp outside raw scene')


def pacing_kind(scene):
    """Structured classification; never infer a chase from negated prompt prose."""
    c=scene['continuity']
    chase=c['kind']=='chase' or c.get('shot') in ('side_lateral_tracking','front_3_4_chase')
    inferred='chase' if chase else 'normal'
    flag=scene.get('pacing_kind',inferred)
    if flag not in ('normal','chase') or flag!=inferred or (chase and c['kind']!='chase'):
        raise ValueError('Pacing flag must agree with the validated continuity chase/running kind')
    return flag


def uniform_parts(scene):
    """Reel 21+: nearest whole output frame, identical effective A/V ratio."""
    frames=scene['seconds']*FPS
    a,b=ext.reaction_window(scene) or (0,frames)
    numer,denom=(6,5) if pacing_kind(scene)=='chase' else (21,20)
    count=((b-a)*denom*2+numer)//(2*numer)
    if count<4: raise ValueError('Paced shot too short')
    return [(a,b,count)]


def render_story(story):
    result=copy.deepcopy(story); cursor=0; maps={}
    uniform=story['reel']>=21
    spec=story['postprocess'].get('action_speed_segments',{}) if uniform else story['postprocess']['action_speed_segments']
    if uniform and spec!={}:
        raise ValueError('Reel 21+ uniform pacing replaces legacy action speed segments; do not double-retime')
    for s in result['scenes']:
        n=s['number']
        if uniform:
            parts=uniform_parts(s)
        else:
            parts=ext.parts(s,segments(round(s['seconds']*FPS),spec.get(str(n),[])))
        maps[n]=parts
        frames=sum(c for a,b,c in parts)
        s['start']=cursor/FPS; s['seconds']=frames/FPS; cursor+=frames; s['end']=cursor/FPS
        for e in s['dialogue_turns']+s.get('vocal_intervals',[])+s.get('impact_intervals',[]):
            e['start']=map_time(e['start'],parts); e['end']=map_time(e['end'],parts)
    for w in result['postprocess']['impact_windows']:
        parts=maps[w['scene']]; w['planned']=map_time(w['planned'],parts); w['search']=[map_time(t,parts) for t in w['search']]
    if uniform:
        for e in result['postprocess'].get('sfx_events',[]):
            e['at']=map_time(e['at'],maps[e['scene']])
    for k in ([] if uniform else result['telegram_delivery']['keyframe_fallback']):
        k['offset_seconds']=map_time(k['offset_seconds'],maps[k['scene']])
    if cursor!=story['frames'] or cursor/FPS!=story['total_seconds']:
        raise ValueError('Rendered duration mismatch')
    return result,maps


def video_graph(parts, finish):
    n=len(parts)
    split=''.join(f'[v{i}]' for i in range(n))
    raw='[0:v]fps=24,tpad=stop_mode=clone:stop_duration=0.05'
    graph=[raw+(f',split={n}'+split if n>1 else '[v0]')]
    for i,(a,b,c) in enumerate(parts):
        graph.append(f'[v{i}]trim=start_frame={a}:end_frame={b},settb=AVTB,setpts=(PTS-STARTPTS)*{c}/{b-a},fps=24,tpad=stop_mode=clone:stop_duration=0.10,trim=end_frame={c},setpts=PTS-STARTPTS[o{i}]')
    if n>1:
        graph.append(''.join(f'[o{i}]' for i in range(n))+f'concat=n={n}:v=1:a=0,setpts=N/(24*TB)[joined]')
    else: graph.append('[o0]setpts=N/(24*TB)[joined]')
    graph.append('[joined]'+finish+'[vout]')
    return ';'.join(graph)


def audio_graph(parts):
    n=len(parts); split=''.join(f'[a{i}]' for i in range(n))
    graph=['[0:a]'+(f'asplit={n}'+split if n>1 else 'anull[a0]')]
    for i,(a,b,c) in enumerate(parts):
        rate=(b-a)/c
        tempo=f',atempo={rate:.12f}' if b-a!=c else ''
        graph.append(f'[a{i}]atrim=start_sample={a*SPF}:end_sample={b*SPF},asetpts=PTS-STARTPTS{tempo},apad,atrim=end_sample={c*SPF},asetpts=N/SR/TB[o{i}]')
    if n>1: graph.append(''.join(f'[o{i}]' for i in range(n))+f'concat=n={n}:v=0:a=1[out]')
    else: graph.append('[o0]anull[out]')
    return ';'.join(graph)


def retime_audio(cin, samples, parts, work, n):
    if all(b-a==c for a,b,c in parts): return samples[parts[0][0]*SPF*2:parts[-1][1]*SPF*2]
    src=Path(work)/f'action_{n}_source.wav'; dest=Path(work)/f'action_{n}_retimed.wav'
    data=array.array('h',samples)
    if sys.byteorder!='little': data.byteswap()
    with wave.open(str(src),'wb') as w:
        w.setparams((2,2,RATE,len(data)//2,'NONE','not compressed')); w.writeframes(data.tobytes())
    cin.ff('-i',src,'-filter_complex',audio_graph(parts),'-map','[out]','-c:a','pcm_s16le',dest)
    with wave.open(str(dest),'rb') as w:
        if (w.getnchannels(),w.getsampwidth(),w.getframerate(),w.getnframes())!=(2,2,RATE,sum(c for a,b,c in parts)*SPF):
            raise ValueError('Retime audio sample count mismatch')
        result=array.array('h',w.readframes(w.getnframes()))
    if sys.byteorder!='little': result.byteswap()
    return result

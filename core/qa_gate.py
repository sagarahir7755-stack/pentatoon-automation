"""Decoded technical QA and labelled contact sheets; semantic art needs human review."""
from __future__ import annotations
import json
import re
from pathlib import Path
from PIL import Image,ImageOps,ImageDraw,ImageFont
from core.studio_common import FPS,require,ff,probe,run,save_json,file_hash
from core.ffmpeg_master import loudness
from core.camera_director import SAFE_ZONE


def stream_seconds(stream, fallback=0.):
    from fractions import Fraction
    if 'duration_ts' in stream and stream.get('time_base'):
        return float(int(stream['duration_ts'])*Fraction(stream['time_base']))
    return float(stream.get('duration',fallback))


def freeze_spans(logs, seconds):
    spans=[];start=None
    for kind,value in re.findall(r'freeze_(start|end):\s*([\d.]+)',logs):
        if kind=='start':start=float(value)
        elif start is not None:
            spans.append(max(0,float(value)-start));start=None
    if start is not None:spans.append(max(0,seconds-start))
    return spans


def silence_edges(log, seconds):
    """Detect only the boundaries. FFmpeg also closes a silence interval at EOF."""
    events = re.findall(r'silence_(start|end):\s*([-+.0-9eE]+)', log)
    first, last = 0., seconds
    if events and events[0][0] == 'start' and float(events[0][1]) <= .02:
        first = float(events[1][1]) if len(events) > 1 else seconds
    if events and events[-1][0] == 'start':
        last = float(events[-1][1])
    elif len(events) >= 2 and float(events[-1][1]) >= seconds - .04:
        last = float(events[-2][1])
    return first, last


def inspect_clip(path,*,expected_dimensions=(1080,1920),storyboard=False,
                 target_lufs=-14,trailing_limit=.65+1/FPS):
    meta=probe(path);video=next(s for s in meta['streams'] if s['codec_type']=='video')
    audio=next((s for s in meta['streams'] if s['codec_type']=='audio'),None)
    require(audio is not None,'QA requires the mastered audio stream')
    length=float(meta['format']['duration'])
    video_sec=stream_seconds(video,length);audio_sec=stream_seconds(audio,length)
    av_delta=abs(video_sec-audio_sec)
    start_delta=abs(float(video.get('start_time',0))-float(audio.get('start_time',0)))
    measure=loudness(path)
    integrated,peak=float(measure['input_i']),float(measure['input_tp'])
    # A genuinely silent decode already failed the finite loudness check.
    # Lower the edge detector floor for audible but unusually quiet material.
    silence_db=min(-45., integrated-20.)
    # Spatial averaging prevents the final ultra-light grain from hiding a freeze.
    logs=ff('-i',path,'-vf','blackdetect=d=0.10:pix_th=0.10,scale=270:480,gblur=sigma=1.2,freezedetect=n=-50dB:d=0.70',
            '-af',f'silencedetect=noise={silence_db:.3f}dB:d=0.1','-f','null','-',report=True).stderr.decode()
    freezes=[float(x) for x in re.findall(r'freeze_start: ([\d.]+)',logs)]
    stalls=freeze_spans(logs,video_sec)
    black=[float(x) for x in re.findall(r'black_duration:([\d.]+)',logs)]
    _,last_sound=silence_edges(logs,audio_sec)
    trailing=max(0.,audio_sec-last_sound)
    # Check actual decoded frame timestamp increments, not just an avg_frame_rate label.
    frames=json.loads(run('ffprobe','-v','error','-select_streams','v:0','-show_entries',
        'frame=best_effort_timestamp_time','-of','json',path).stdout)['frames']
    pts=[float(f['best_effort_timestamp_time']) for f in frames]
    cfr=len(pts)>1 and all(abs((b-a)-1/FPS)<.0001 for a,b in zip(pts,pts[1:]))
    checks={'resolution':(video['width'],video['height'])==tuple(expected_dimensions),
            'cfr_30fps':cfr and video['avg_frame_rate']=='30/1',
            'h264_yuv420p':video['codec_name']=='h264' and video.get('pix_fmt')=='yuv420p',
            'no_black_stalls':not black,'no_frozen_stalls':True if storyboard else max(stalls,default=0)<=.70+1e-6,
            'av_sync':av_delta<=.08 and start_delta<=.08,
            'trailing_silence':trailing<=trailing_limit+1e-6,'integrated_loudness':abs(integrated-target_lufs)<=1.5,
            'true_peak':peak<=-.8}
    audio_warnings=[]
    # Warn about small measured drift even inside the broader delivery tolerance.
    if abs(integrated-target_lufs) > .5 or peak > -1.:
        audio_warnings.append(f'{integrated:.2f} LUFS, {peak:.2f} dBTP (target {target_lufs} LUFS, -1.0 dBTP)')
        print(f'WARN {Path(path).name} mastered audio loudness/true-peak drift: '
              f'{audio_warnings[-1]}',flush=True)
    # Loudness is advisory for valid non-silent media; other QA stays fatal.
    technical_ok=all(value for key,value in checks.items() if key not in ('integrated_loudness','true_peak'))
    return {'path':Path(path).name,'sha256':file_hash(path),'target_lufs':target_lufs,'duration_sec':length,'frames':len(pts),
            'shot_review':'storyboard cards: freeze detection exempt' if storyboard else 'semantic motion/identity/lip-sync requires visual review',
            'trailing_silence_sec':round(trailing,4),'LUFS':integrated,'dBTP':peak,
            'video_duration_sec':video_sec,'audio_duration_sec':audio_sec,'av_sync_delta_sec':round(av_delta,6),
            'av_start_delta_sec':round(start_delta,6),'max_frozen_sec':round(max(stalls,default=0),6),
            'freeze_durations_sec':stalls,'freeze_starts':freezes,'black_durations':black,'checks':checks,
            'audio_warnings':audio_warnings,'pass':technical_ok}


def safe_zone_guides(frame):
    """Guides are review-only: never burned into the delivery MP4 or cover."""
    frame=frame.convert('RGBA');w,h=frame.size
    layer=Image.new('RGBA',(w,h),(0,0,0,0));draw=ImageDraw.Draw(layer)
    draw.rectangle((0,int(h*SAFE_ZONE['ui_bottom']),w,h),fill=(255,120,70,38))
    draw.rectangle((int(w*SAFE_ZONE['ui_right']),0,w,h),fill=(255,120,70,38))
    draw.rectangle((int(w*.04),int(h*SAFE_ZONE['face_top']),int(w*.84),int(h*SAFE_ZONE['face_bottom'])),
                   outline=(100,230,190,160),width=2)
    draw.rectangle((int(w*.12),int(h*.35),int(w*.80),int(h*.76)),outline=(250,215,110,90),width=1)
    draw.text((6,int(h*.22)+4),'face band 22–55%',fill=(170,255,220,180))
    return Image.alpha_composite(frame,layer).convert('RGB')


def contact_sheet(scenes,clips,dest):
    width,height,bar=360,640,52
    canvas=Image.new('RGB',(width*3,(height+bar)*len(clips)),(15,17,23))
    draw=ImageDraw.Draw(canvas)
    font=ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',15)
    for row,(scene,path) in enumerate(zip(scenes,clips)):
        length=float(probe(path)['format']['duration'])
        for col,stamp in enumerate((0,length/2,max(0,length-1/FPS-.001))):
            raw=ff('-ss',stamp,'-i',path,'-frames:v',1,'-f','image2pipe','-vcodec','png','pipe:1').stdout
            import io
            with Image.open(io.BytesIO(raw)) as im:frame=ImageOps.fit(im.convert('RGB'),(width,height))
            y=row*(height+bar);x=col*width
            canvas.paste(safe_zone_guides(frame),(x,y+bar))
            label=f'S{scene["scene_id"]} {length:.3f}s | {("start","middle","end")[col]}'
            draw.text((x+8,y+4),label,fill='white',font=font)
            draw.text((x+8,y+25),scene['shot_type'],fill=(225,190,100),font=font)
    canvas.save(dest,quality=94,subsampling=0)
    return dest


def cover_frame(scenes,clips,final,dest):
    """Choose a contrast/edge-rich hook or climax frame; no captions or guides."""
    import io
    import numpy as np
    from PIL import ImageFilter
    candidates=[];offset=0.
    for scene,clip in zip(scenes,clips):
        seconds=stream_seconds(next(s for s in probe(clip)['streams'] if s['codec_type']=='video'))
        if scene.get('archetype') in ('hook','twist','punchline') or not candidates:
            for fraction in (.30,.50,.70):candidates.append((offset+seconds*fraction,scene['scene_id']))
        offset+=seconds
    ranked=[]
    for stamp,sid in candidates:
        raw=ff('-ss',stamp,'-i',final,'-frames:v',1,'-vf','scale=270:480','-f','image2pipe','-vcodec','png','pipe:1').stdout
        with Image.open(io.BytesIO(raw)) as image:
            gray=image.convert('L');a=np.asarray(gray,dtype=float)
            edge=np.asarray(gray.filter(ImageFilter.FIND_EDGES),dtype=float)[2:-2,2:-2]
            score=float(edge.var()*.7+a.std()*3-500*((a<10).mean()+(a>248).mean()))
            ranked.append((score,stamp,sid))
    score,stamp,sid=max(ranked)
    ff('-ss',stamp,'-i',final,'-frames:v',1,'-vf','scale=1080:1920:flags=lanczos','-q:v',2,dest)
    return {'path':Path(dest).name,'scene_id':sid,'time_sec':round(stamp,4),'selection':'local contrast/edge heuristic',
            'score':round(score,3),'sha256':file_hash(dest),'dimensions':[1080,1920]}


def run_qa(scenes,clips,final,folder,*,storyboard=False,light=None,
           scene_lufs=-14,trailing_limit=.65+1/FPS):
    def allowed_tail(scene):
        # Only an explicitly planned reaction may extend the silence allowance.
        # The independent decoded-frame freeze and audible stream gates still run.
        if scene.get('_v231') and (scene.get('dialogue_turns') or scene.get('speaker')):
            return max(trailing_limit, scene['_timing']['hold_sec'] + 2/FPS)
        return trailing_limit
    rows=[dict(inspect_clip(p,storyboard=storyboard,target_lufs=scene_lufs,
                           trailing_limit=allowed_tail(s)),
               scene_id=s['scene_id'],shot_type=s['shot_type']) for s,p in zip(scenes,clips)]
    master=inspect_clip(final,storyboard=storyboard,trailing_limit=allowed_tail(scenes[-1]))
    report={'schema_version':2,'cinema_version':'2.1','scenes':rows,'master':master,'safe_zone_guides':SAFE_ZONE,
            'semantic_review_required':['identity/cast/prop geometry','actual lip-sync and pronunciation','comedy/contact/loop quality','faces/props inside safe zones and unobstructed mouths'],
            'pass':all(x['pass'] for x in rows) and master['pass']}
    if light:
        report['lightweight']=inspect_clip(light,expected_dimensions=(720,1280),storyboard=storyboard,trailing_limit=allowed_tail(scenes[-1]))
        report['pass'] &= report['lightweight']['pass']
    contact_sheet(scenes,clips,folder/'qa_contact_sheet.jpg')
    report['cover_frame']=cover_frame(scenes,clips,final,folder/'cover_frame.jpg')
    save_json(folder/'qa_report.json',report)
    require(report['pass'],'Studio technical QA failed; inspect qa_report.json and contact sheet before delivery')
    return report

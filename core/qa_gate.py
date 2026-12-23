"""Decoded technical QA and labelled contact sheets; semantic art needs human review."""
from __future__ import annotations
import json
import re
from pathlib import Path
from PIL import Image,ImageOps,ImageDraw,ImageFont
from core.studio_common import FPS,require,ff,probe,run,save_json,file_hash
from core.ffmpeg_master import loudness


def inspect_clip(path,*,expected_dimensions=(1080,1920),storyboard=False):
    meta=probe(path);video=next(s for s in meta['streams'] if s['codec_type']=='video')
    length=float(meta['format']['duration'])
    logs=ff('-i',path,'-vf','blackdetect=d=0.10:pix_th=0.10,freezedetect=n=-50dB:d=0.65',
            '-af','silencedetect=noise=-45dB:d=0.1','-f','null','-',report=True).stderr.decode()
    freezes=[float(x) for x in re.findall(r'freeze_start: ([\d.]+)',logs)]
    black=[float(x) for x in re.findall(r'black_duration:([\d.]+)',logs)]
    events=re.findall(r'silence_(start|end): ([\d.]+)',logs)
    trailing=length-float(events[-1][1]) if events and events[-1][0]=='start' else 0.
    # Check actual decoded frame timestamp increments, not just an avg_frame_rate label.
    frames=json.loads(run('ffprobe','-v','error','-select_streams','v:0','-show_entries',
        'frame=best_effort_timestamp_time','-of','json',path).stdout)['frames']
    pts=[float(f['best_effort_timestamp_time']) for f in frames]
    cfr=len(pts)>1 and all(abs((b-a)-1/FPS)<.0001 for a,b in zip(pts,pts[1:]))
    measure=loudness(path)
    integrated,peak=float(measure['input_i']),float(measure['input_tp'])
    checks={'resolution':(video['width'],video['height'])==tuple(expected_dimensions),
            'cfr_30fps':cfr and video['avg_frame_rate']=='30/1',
            'h264_yuv420p':video['codec_name']=='h264' and video.get('pix_fmt')=='yuv420p',
            'no_black_stalls':not black,'no_frozen_stalls':True if storyboard else not freezes,
            'trailing_silence':trailing<=.65+1/FPS,'integrated_loudness':-15.5<=integrated<=-12.5,
            'true_peak':peak<=-.8}
    return {'path':Path(path).name,'sha256':file_hash(path),'duration_sec':length,'frames':len(pts),
            'shot_review':'storyboard cards: freeze detection exempt' if storyboard else 'semantic motion/identity/lip-sync requires visual review',
            'trailing_silence_sec':round(trailing,4),'LUFS':integrated,'dBTP':peak,
            'freeze_starts':freezes,'black_durations':black,'checks':checks,'pass':all(checks.values())}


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
            canvas.paste(frame,(x,y+bar))
            label=f'S{scene["scene_id"]} {length:.3f}s | {("start","middle","end")[col]}'
            draw.text((x+8,y+4),label,fill='white',font=font)
            draw.text((x+8,y+25),scene['shot_type'],fill=(225,190,100),font=font)
    canvas.save(dest,quality=94,subsampling=0)
    return dest


def run_qa(scenes,clips,final,folder,*,storyboard=False,light=None):
    rows=[inspect_clip(p,storyboard=storyboard) for p in clips]
    master=inspect_clip(final,storyboard=storyboard)
    report={'schema_version':2,'scenes':rows,'master':master,
            'semantic_review_required':['identity/cast/prop geometry','actual lip-sync and pronunciation','comedy/contact/loop quality'],
            'pass':all(x['pass'] for x in rows) and master['pass']}
    if light:
        report['lightweight']=inspect_clip(light,expected_dimensions=(720,1280),storyboard=storyboard)
        report['pass'] &= report['lightweight']['pass']
    save_json(folder/'qa_report.json',report)
    contact_sheet(scenes,clips,folder/'qa_contact_sheet.jpg')
    require(report['pass'],'Studio technical QA failed; inspect qa_report.json and contact sheet before delivery')
    return report

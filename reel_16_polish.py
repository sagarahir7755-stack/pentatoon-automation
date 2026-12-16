"""Reel 16 frame-exact action retiming and local-only cinematic polish."""
import array
import json
from pathlib import Path
import reel_16_speed as speed
import reel_15_polish as prior
from reel_16_audio import mix_audio, check_final

FPS=24
RATE=48000

def assemble(cin,story,paths,durations,final,logo):
    cin.require(len(paths)==len(durations)==10 and sum(durations)==65,'Raw timeline mismatch')
    rendered,maps=speed.render_story(story)
    work=Path(final).parent
    audios=[]; decisions={}; vids=[]; hits=[]; report_segments={}
    for i,(path,d) in enumerate(zip(paths,durations),1):
        cin.core.validate(path,d)
        info=cin.core.inspect(path)
        for kind in ('video','audio'):
            stream=next(x for x in info['streams'] if x['codec_type']==kind)
            cin.require(float(stream.get('duration',info['format']['duration']))>=d-1/FPS-.005,'Materially short raw shot')
        raw=prior.pcm(path,d,cin)
        parts=maps[i]; frames=sum(c for a,b,c in parts)
        audios.append(speed.retime_audio(cin,raw,parts,work,i))
        report_segments[str(i)]=[{'source_start_frame':a,'source_end_frame':b,'rendered_frames':c,'speed':(b-a)/c} for a,b,c in parts]
        zoom=[]
        # Detect on the actual raw audio/picture first; remap detected timestamps to output.
        for w in (w for w in story['postprocess']['impact_windows'] if w['scene']==i):
            onset,reason=prior.impact_candidate(path,raw,w,d)
            mapped=speed.map_time(onset,parts) if onset is not None else None
            decisions[w['id']]={'scene':i,'planned_raw':w['planned'],'detected_raw':onset,'detected':mapped,'reason':reason,'semantic_verified':False,'zoom':bool(w['zoom'] and mapped is not None)}
            if mapped is not None:
                hits.append(rendered['scenes'][i-1]['start']+mapped)
                if w['zoom']: zoom.append(mapped)
        vf=prior.video_filter(zoom)
        if str(i) in story['postprocess']['running_pan']:
            pan=story['postprocess']['running_pan'][str(i)]
            cin.require(pan=={'zoom':1.06,'direction':'right'},'Chase pan direction lock')
            # 764x1358 even-sized scaled canvas, bounded 44-pixel horizontal sweep.
            vf+=f",scale=764:1358:flags=lanczos,crop=720:1280:x='44*min(1,n/{max(1,frames-1)})':y=39,setsar=1"
        if i==10: vf+=f',trim=end_frame={frames-12},tpad=stop_mode=clone:stop_duration=0.5'
        vid=work/f'shot_{i}_video.mp4'
        if any(b-a!=c for a,b,c in parts):
            filters=['-filter_complex_threads','1','-filter_complex',speed.video_graph(parts,vf),'-map','[vout]']
        else:
            filters=['-map','0:v:0','-vf',vf]
        cin.ff('-i',path,'-an',*filters,'-frames:v',str(frames),'-c:v','libx264','-threads','2','-preset','veryfast','-crf','20','-pix_fmt','yuv420p',vid)
        cin.require(int(cin.core.inspect(vid)['streams'][0]['nb_frames'])==frames,'Shot frame count mismatch')
        vids.append(vid)
    cuts=prior.quiet_overlap(audios,rendered)
    native=array.array('h')
    for a in audios: native.extend(a)
    cin.require(len(native)==61*RATE*2,'Exact rendered audio length required')
    prior.write_wave(work/'native_joined.wav',native)
    encoded,loops=mix_audio(work/'native_joined.wav',cin.ROOT/story['bgm']['path'],work,confirmed_hits=hits,story=rendered)
    concat=work/'concat.txt'
    concat.write_text(''.join(f"file '{v.name}'\nduration {s['seconds']:.9f}\n" for v,s in zip(vids,rendered['scenes'])))
    graph='[0:v]setpts=N/(24*TB),'+story['postprocess']['visual_filter']+'[base];[1:v]format=rgba,scale=144:144:force_original_aspect_ratio=decrease:flags=lanczos[logo];[base][logo]overlay=x=72:y=270:eof_action=repeat:repeatlast=1:shortest=0,format=yuv420p[v]'
    # Full HD encode has a longer bounded local timeout; no provider calls.
    import subprocess
    subprocess.run(['ffmpeg','-nostdin','-y','-hide_banner','-loglevel','error','-filter_complex_threads','1','-f','concat','-safe','1','-i',str(concat),'-i',str(logo),'-i',str(encoded),'-filter_complex',graph,'-map','[v]','-map','2:a:0','-c:v','libx264','-threads','4','-preset','medium','-crf','17','-pix_fmt','yuv420p','-c:a','copy','-frames:v','1464','-t','61','-movflags','+faststart',str(final)],check=True,timeout=600)
    cin.core.validate(final,61)
    cin.require(all(abs(float(s['duration'])-61)<=.05 for s in cin.core.inspect(final)['streams'] if s['codec_type'] in ('video','audio')),'Final stream duration mismatch')
    report=check_final(final)
    report.update({'raw_seconds':65,'action_speed_segments':report_segments,'impact_decisions':decisions,'confirmed_hit_seconds':hits,'cuts':cuts,'bgm':story['bgm']['path'],'music_loops':loops,'base_gain_db':-19,'final_visual_hold_seconds':0.5,'final_dimensions':[1080,1920],'visual_filter':story['postprocess']['visual_filter'],'running_pan':story['postprocess']['running_pan'],'semantic_review':'Actual generated action, expressions, continuity, intelligibility, and impact timing require visual/audio review. Ambiguous impacts omitted; no paid retry.'})
    (work/'rendered_timeline.json').write_text(json.dumps({'scenes':[{'number':s['number'],'start':s['start'],'end':s['end'],'seconds':s['seconds']} for s in rendered['scenes']],'keyframes':rendered['telegram_delivery']['keyframe_fallback']},indent=2))
    (work/'continuity_report.json').write_text(json.dumps(report,indent=2))
    cin.log('REEL_16_FINAL_QA: '+json.dumps(report))

def fixture_check(cin, story, durations, delivery):
    import tempfile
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
        rendered,_=speed.render_story(story)
        delivery.keyframe_mock_check(rendered,work/'fixture_final.mp4',work)
        report=json.loads((work/'continuity_report.json').read_text())
        cin.require(all(report['impact_decisions'][w['id']]['detected'] is not None for w in windows),'Synthetic impact detector did not exercise every effect branch')
        (cin.OUT/'reel16_full_fixture_report.json').write_text(json.dumps(report,indent=2))
    cin.log('REEL_16_FULL_FIXTURE_OK: synthetic fixtures, no provider or Telegram calls')

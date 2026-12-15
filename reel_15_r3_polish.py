"""Reel 15 R3 frame-exact action retiming and local-only cinematic polish."""
import array
import json
from pathlib import Path
import action_speed as speed
import reel_15_polish as prior
from reel_15_r3_audio import mix_audio, check_final

FPS=24
RATE=48000

def assemble(cin,story,paths,durations,final,logo):
    cin.require(len(paths)==len(durations)==11 and sum(durations)==68,'Raw timeline mismatch')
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
        if i==11: vf+=',trim=end_frame=132,tpad=stop_mode=clone:stop_duration=0.5'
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
    cin.require(len(native)==64*RATE*2,'Exact rendered audio length required')
    prior.write_wave(work/'native_joined.wav',native)
    encoded,loops=mix_audio(work/'native_joined.wav',cin.ROOT/story['bgm']['path'],work,confirmed_hits=hits,story=rendered)
    concat=work/'concat.txt'
    concat.write_text(''.join(f"file '{v.name}'\nduration {s['seconds']:.9f}\n" for v,s in zip(vids,rendered['scenes'])))
    graph='[0:v]setpts=N/(24*TB)[base];[1:v]format=rgba,scale=96:96:force_original_aspect_ratio=decrease[logo];[base][logo]overlay=x=48:y=180:eof_action=repeat:repeatlast=1:shortest=0,format=yuv420p[v]'
    cin.ff('-filter_complex_threads','1','-f','concat','-safe','1','-i',concat,'-i',logo,'-i',encoded,'-filter_complex',graph,'-map','[v]','-map','2:a:0','-c:v','libx264','-threads','2','-preset','veryfast','-crf','20','-maxrate','5M','-bufsize','10M','-pix_fmt','yuv420p','-c:a','copy','-frames:v','1536','-t','64','-movflags','+faststart',final)
    cin.exact(final,64)
    report=check_final(final)
    report.update({'raw_seconds':68,'action_speed_segments':report_segments,'impact_decisions':decisions,'confirmed_hit_seconds':hits,'cuts':cuts,'bgm':story['bgm']['path'],'music_loops':loops,'base_gain_db':-19,'final_visual_hold_seconds':0.5,'semantic_review':'Actual generated action, expressions, continuity, intelligibility, and impact timing require visual/audio review. Ambiguous impacts omitted; no paid retry.'})
    (work/'rendered_timeline.json').write_text(json.dumps({'scenes':[{'number':s['number'],'start':s['start'],'end':s['end'],'seconds':s['seconds']} for s in rendered['scenes']],'keyframes':rendered['telegram_delivery']['keyframe_fallback']},indent=2))
    (work/'continuity_report.json').write_text(json.dumps(report,indent=2))
    cin.log('REEL_15_R3_FINAL_QA: '+json.dumps(report))

def fixture_check(cin,story,durations,delivery):
    real=prior.assemble
    def wrapper(engine,m,paths,durs,final,logo):
        assemble(engine,m,paths,durs,final,logo)
        rendered,_=speed.render_story(m)
        delivery.keyframe_mock_check(rendered,final,Path(final).parent)
    prior.assemble=wrapper
    try: prior.fixture_check(cin,story,durations)
    finally: prior.assemble=real

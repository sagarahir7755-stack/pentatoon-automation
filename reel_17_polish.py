"""Reel 17+ frame-exact action retiming and local-only cinematic polish."""
import array
import json
from pathlib import Path
import reel_16_speed as speed
import reel_15_polish as prior
from reel_17_audio import mix_audio, check_final
import cinematic_continuity as continuity
import reel_17_retention as pro
import pentatoon_v2_extensions as ext

FPS=24
RATE=48000

def assemble(cin,story,paths,durations,final,logo):
    pro.validate(story)
    cin.require(len(paths)==len(durations)==len(story['scenes']) and sum(durations)==story['native_total_seconds'],'Raw timeline mismatch')
    rendered,maps=speed.render_story(story)
    work=Path(final).parent
    audios=[]; decisions={}; vids=[]; hits=[]; report_segments={}; trims={}; dialogue_index=0; sfx_events=[]
    for i,(path,d) in enumerate(zip(paths,durations),1):
        cin.core.validate(path,d)
        info=cin.core.inspect(path)
        for kind in ('video','audio'):
            stream=next(x for x in info['streams'] if x['codec_type']==kind)
            cin.require(float(stream.get('duration',info['format']['duration']))>=d-1/FPS-.005,'Materially short raw shot')
        raw=prior.pcm(path,d,cin)
        parts=maps[i]; frames=sum(c for a,b,c in parts)
        samples=speed.retime_audio(cin,raw,parts,work,i)
        moves=pro.motion(path) if i in (1,len(paths)) or any(w['scene']==i for w in story['postprocess']['impact_windows']) else []
        scene=rendered['scenes'][i-1]
        keyframes=[] if story['reel']>=21 else [k['offset_seconds'] for k in rendered['telegram_delivery']['keyframe_fallback'] if k['scene']==i]
        protected=dict(scene,impact_intervals=scene.get('impact_intervals',[])+[{'start':w['search'][0],'end':w['search'][1]} for w in rendered['postprocess']['impact_windows'] if w['scene']==i])
        if story['reel']>=21:
            protected['impact_intervals'] += [
                {'start':e['start'],'end':e['end']+pro.required_tail(e)}
                for e in scene['dialogue_turns']+scene.get('vocal_intervals',[])]
        h,t=pro.trim_bounds(protected,samples,moves,parts,speed.map_time,keyframes,i==1,i==len(paths))
        trims[i]=(h,t)
        audios.append(samples[h*(RATE//FPS)*2:(frames-t)*(RATE//FPS)*2])
        report_segments[str(i)]=[{'source_start_frame':a,'source_end_frame':b,'rendered_frames':c,'speed':(b-a)/c} for a,b,c in parts]
        zoom=[]
        # Detect on the actual raw audio/picture first; remap detected timestamps to output.
        for w in (w for w in story['postprocess']['impact_windows'] if w['scene']==i):
            onset,reason=prior.impact_candidate(path,raw,w,d)
            if onset is None:
                onset,reason=pro.impact_motion(moves,w)
            mapped=speed.map_time(onset,parts) if onset is not None else None
            decisions[w['id']]={'scene':i,'planned_raw':w['planned'],'detected_raw':onset,'detected':mapped,'reason':reason,'semantic_verified':False,'zoom':bool(w['zoom'] and mapped is not None)}
            if mapped is not None:
                hits.append((i,mapped))
                sfx_events.append((i,w['sfx'],mapped))
                if w['zoom']: zoom.append(mapped)
        vf=prior.video_filter(zoom)
        if story['scenes'][i-1]['continuity']['kind']=='dialogue': dialogue_index+=1
        custom=ext.zoom_filter(story['scenes'][i-1],frames,dialogue_index,zoom)
        vf+=custom if custom is not None else pro.camera_filter(story['scenes'][i-1],frames,dialogue_index)
        vf+=pro.flash_filter(zoom)
        if h or t: vf+=f',trim=start_frame={h}:end_frame={frames-t},setpts=PTS-STARTPTS'
        vid=work/f'shot_{i}_video.mp4'
        if any(b-a!=c for a,b,c in parts) or parts[0][0]!=0 or parts[-1][1]!=d*FPS:
            filters=['-filter_complex_threads','1','-filter_complex',speed.video_graph(parts,vf),'-map','[vout]']
        else:
            filters=['-map','0:v:0','-vf',vf]
        cin.ff('-i',path,'-an',*filters,'-frames:v',str(frames-h-t),'-c:v','libx264','-threads','2','-preset','veryfast','-crf','20','-pix_fmt','yuv420p',vid)
        cin.require(int(cin.core.inspect(vid)['streams'][0]['nb_frames'])==frames-h-t,'Shot frame count mismatch')
        vids.append(vid)
    rendered=pro.trimmed_story(rendered,trims)
    hits=[rendered['scenes'][i-1]['start']+at-trims[i][0]/FPS for i,at in hits]
    for e in story['postprocess'].get('sfx_events',[]):
        sfx_events.append((e['scene'],e['kind'],speed.map_time(e['at'],maps[e['scene']])))
    events=[(kind,rendered['scenes'][i-1]['start']+at-trims[i][0]/FPS) for i,kind,at in sfx_events if trims[i][0]/FPS<=at<trims[i][0]/FPS+rendered['scenes'][i-1]['seconds']]
    cuts=continuity.bridge_audio(audios,rendered)
    native=array.array('h')
    for a in audios: native.extend(a)
    cin.require(len(native)==rendered['frames']*(RATE//FPS)*2,'Exact rendered audio length required')
    prior.write_wave(work/'native_joined.wav',native)
    sfx_native,sfx_report=pro.mix_sfx(work/'native_joined.wav',cin.ROOT,work,events,rendered['frames'])
    encoded,loops=mix_audio(sfx_native,cin.ROOT/story['bgm']['path'],work,confirmed_hits=hits,story=rendered)
    joins=continuity.encode_final(vids,rendered,logo,encoded,final)
    cin.core.validate(final,rendered['frames']/FPS)
    report=check_final(final,rendered)
    report.update({'raw_seconds':story['native_total_seconds'],'action_speed_segments':report_segments,'impact_decisions':decisions,'confirmed_hit_seconds':hits,'cuts':cuts,'visual_transitions':joins,'bgm':story['bgm']['path'],'music_loops':loops,'base_gain_db':story['bgm']['base_gain_db'],'final_visual_hold_seconds':0.0,'retention_trim_frames':trims,'sfx':sfx_report,'final_dimensions':[1080,1920],'visual_filter':story['postprocess']['visual_filter'],'running_pan':story['postprocess']['running_pan'],'semantic_review':'Actual generated action, expressions, continuity, intelligibility, and impact timing require visual/audio review. Impact fallbacks require semantic review; uncertain impacts omitted; no paid retry.'})
    (work/'rendered_timeline.json').write_text(json.dumps({'scenes':[{'number':s['number'],'start':s['start'],'end':s['end'],'seconds':s['seconds']} for s in rendered['scenes']],'keyframes':[] if story['reel']>=21 else rendered['telegram_delivery']['keyframe_fallback']},indent=2))
    (work/'continuity_report.json').write_text(json.dumps(report,indent=2))
    cin.log('REEL_17_PLUS_FINAL_QA: '+json.dumps(report))
    return rendered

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
        rendered=assemble(cin,story,paths,durations,work/'fixture_final.mp4',cin.WATERMARK)
        if story['reel']>=21:
            delivery.minimal_mock_check(rendered,work/'fixture_final.mp4',work)
        else:
            delivery.keyframe_mock_check(rendered,work/'fixture_final.mp4',work)
        report=json.loads((work/'continuity_report.json').read_text())
        cin.require(all(report['impact_decisions'][w['id']]['detected'] is not None for w in windows),'Synthetic impact detector did not exercise every effect branch')
        (cin.OUT/'reel17_full_fixture_report.json').write_text(json.dumps(report,indent=2))
    cin.log('REEL_17_PLUS_FULL_FIXTURE_OK: synthetic fixtures, no provider or Telegram calls')

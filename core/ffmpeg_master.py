"""Finite audio graphs, audio/picture lockstep pacing and 30fps studio mastering."""
from __future__ import annotations
import json
import math
import os
import tempfile
from pathlib import Path
from core.studio_common import ROOT,FPS,HZ,require,ff,probe,duration,save_json

LOUDNORM='loudnorm=I=-14:TP=-1.0:LRA=7'


def audio_lock(samples):
    return f'aresample={HZ},aformat=channel_layouts=stereo,apad=whole_len={samples},atrim=end_sample={samples},asetpts=N/SR/TB'


def freeze_gain(at_sec):
    # Sample-evaluated hard mute through this scene's END, never an early fade-in.
    return f"aeval='val(ch)*lt(t,{at_sec:.9f})':c=stereo"


def bgm_gain(scene,timing):
    if scene.get('speaker'):
        # The sidechain reduces this bed by about 10 dB during matched speech.
        gain='-14'
    else:
        gain='-14' if scene['action_type'] in ('slapstick','run','chase') else '-25'
    return f"aeval='val(ch)*pow(10,({gain})/20)':c=stereo"


def ambience_bed(folder):
    """Deterministic 128 KB, two-second periodic pink breeze; zero provider calls."""
    configured=ROOT/'assets/ambience/village_outdoor_bed.wav'
    if configured.is_file():return configured
    path=Path(folder)/'village_outdoor_bed.wav'
    if path.exists():return path
    path.parent.mkdir(parents=True,exist_ok=True)
    graph=('highpass=f=85,lowpass=f=2200,asplit=3[m][t][h];'
           '[m]atrim=start=0.25:end=2,asetpts=PTS-STARTPTS[mid];'
           '[t]atrim=start=2:end=2.25,asetpts=PTS-STARTPTS,afade=t=out:st=0:d=0.25[tail];'
           '[h]atrim=end=0.25,asetpts=PTS-STARTPTS,afade=t=in:st=0:d=0.25[head];'
           '[tail][head]amix=inputs=2:normalize=0:duration=longest[seam];'
           '[mid][seam]concat=n=2:v=0:a=1[out]')
    ff('-f','lavfi','-i','anoisesrc=color=pink:amplitude=0.8:sample_rate=32000:duration=2.25:seed=21021',
       '-filter_complex',graph,'-map','[out]','-ar',32000,'-ac',1,'-c:a','pcm_s16le',path)
    require(path.stat().st_size<150_000,'Ambience loop too large')
    return path


def sidechain(kind='music'):
    return ('sidechaincompress=threshold=0.035:ratio=6:attack=12:release=220:knee=2.5:link=average:detection=rms'
            if kind=='music' else
            'sidechaincompress=threshold=0.06:ratio=2:attack=20:release=300:knee=2:link=average:detection=rms')


def join_fades(seconds):
    return f'afade=t=in:d=0.015,afade=t=out:st={max(0,seconds-.015):.9f}:d=0.015'


def build_audio_graph(scene,timing,has_voice,effects,has_music,has_ambience=False,export_stems=False):
    samples=math.ceil(timing.native_trim_sec*HZ)
    graph=[f'[0:a]{audio_lock(samples)}[zero]'];labels=['[zero]','[voice]'];index=1
    if has_voice:
        graph.append(f'[{index}:a]aresample={HZ},highpass=f=85,equalizer=f=2800:t=q:w=1:g=2.5,'
                     f'acompressor=threshold=0.18:ratio=2:attack=10:release=100:makeup=1,'
                     f'adelay=150:all=1,{audio_lock(samples)}[voicebase]')
        index+=1
    else:graph.append(f'[0:a]{audio_lock(samples)}[voicebase]')
    graph.append('[voicebase]asplit=4[voice][scm][sca][keyout]')
    if not export_stems:graph.append('[keyout]anullsink')
    for i,effect in enumerate(effects):
        at=effect['at_sec'];length=effect['duration_sec']
        gain=f'if(between(t,0.15,{timing.speech_end_sec:.9f}),-8,-2)' if has_voice else '-2'
        graph.append(f'[{index}:a]atrim=duration={length},asetpts=PTS-STARTPTS,aresample={HZ},'
                     f'aformat=channel_layouts=stereo,adelay={round(at*HZ)}S:all=1,{audio_lock(samples)},'
                     f"aeval='val(ch)*pow(10,({gain})/20)':c=stereo[fx{i}]")
        labels.append(f'[fx{i}]');index+=1
    if has_music:
        graph.append(f'[{index}:a]{audio_lock(samples)},{bgm_gain(scene,timing)}[musicbase]')
        bed=f'[musicbase][scm]{sidechain()}'
        if scene.get('bgm_freeze_drop'):
            bed+=','+freeze_gain(float(scene['bgm_freeze_drop']['at_sec']))
        graph.append(bed+'[music]');labels.append('[music]');index+=1
    else:graph.append('[scm]anullsink')
    graph.append(''.join(labels)+f'amix=inputs={len(labels)}:normalize=0:duration=first,{audio_lock(samples)}[programraw]')
    if export_stems:graph.append('[programraw]asplit=2[program][programmix]')
    else:graph.append('[programraw]anull[programmix]')
    if has_ambience:
        graph.append(f'[{index}:a]{audio_lock(samples)},volume=-32dB[ambbase]')
        graph.append(f'[ambbase][sca]{sidechain("ambience")}[amb]')
        graph.append(f'[programmix][amb]amix=inputs=2:normalize=0:duration=first,{audio_lock(samples)}[mix]')
    else:
        graph.extend(['[sca]anullsink','[programmix]anull[mix]'])
    return ';'.join(graph)


def scene_audio(scene,timing,voice,effects,music,folder):
    inputs=['-f','lavfi','-i',f'anullsrc=r={HZ}:cl=stereo:d={timing.native_trim_sec}']
    if voice: inputs+=['-i',voice]
    for effect in effects: inputs+=['-i',effect['path']]
    if music: inputs+=['-stream_loop','-1','-i',music]
    inputs+=['-stream_loop','-1','-i',ambience_bed(folder.parent)]
    dest=folder/'native_mix.wav'
    graph=build_audio_graph(scene,timing,bool(voice),effects,bool(music),True,True)
    (folder/'audio_filtergraph.txt').write_text(graph,encoding='utf-8')
    ff(*inputs,'-filter_complex',graph,'-map','[mix]','-c:a','pcm_f32le',dest,
       '-map','[program]','-c:a','pcm_f32le',folder/'program_mix.wav',
       '-map','[keyout]','-c:a','pcm_f32le',folder/'dialogue_key.wav')
    return dest


def camera_filters(scene,timing,width=1080,height=1920):
    filters=[];n=timing.frames
    for cue in scene.get('camera_fx',[]):
        kind=cue['type'];start=round(cue.get('at_sec',0)/timing.speed*FPS)
        timed=scene.get('_v231',False)
        if timed:
            start=cue['frame']
        if kind=='whip_cut':
            if timed:
                filters.append(f"gblur=sigma={cue['intensity']*100}:sigmaV=0.1:enable='between(n,{start},{start+2})'")
            else:
                begin=max(0,timing.rendered_sec-.08)
                filters.append(f"gblur=sigma=12:sigmaV=0.1:enable='gte(t,{begin:.9f})'")
            continue
        if kind=='punch_in':
            if not timed:start=round(n*.62)
            amount=1+cue['intensity'] if timed else 1.15
            z=f'if(gte(on,{start}),{amount},1)';dx=dy='0'
        elif kind=='dramatic_zoom':
            p=f'clip((on-{start})/{max(1,n-1-start)},0,1)'
            amount=cue['intensity'] if timed else .12
            z=f'1+{amount}*({p})*({p})*(3-2*({p}))';dx=dy='0'
        else:
            count=max(1,round(.32*FPS));gate=f'between(on,{start},{start+count-1})'
            p=f'clip((on-{start})/{count},0,1)'
            amplitude=min(.04,cue['intensity']) if timed else .025
            z=f'1+{amplitude}*{gate}'
            dx=f'{320*amplitude:g}*{gate}*(1-({p}))*cos((on-{start})*2.7)'
            dy=f'{200*amplitude:g}*{gate}*(1-({p}))*sin((on-{start})*1.9)'
        # Supersample crop coordinates, then downsample; avoids integer-crop jitter.
        focus=f"*{cue['focus']}" if timed else '/2'
        filters.extend([f'scale={width*2}:{height*2}:flags=lanczos',
            f"zoompan=z='{z}':x='(iw-iw/zoom){focus}+{dx}':y='(ih-ih/zoom)/2+{dy}':d=1:s={width}x{height}:fps={FPS}"])
    return filters


def pace_scene(source,scene,timing,dest,fixture=False):
    vf=[f'setpts=(PTS-STARTPTS)/{timing.speed:.12f}',f'fps={FPS}',
        'scale=1080:1920:flags=lanczos','setsar=1',
        'eq=contrast=1.03:saturation=1.04:brightness=0.005','unsharp=5:5:0.25:5:5:0']
    vf+=camera_filters(scene,timing)
    vf+=['tpad=stop_mode=clone:stop=2',f'trim=end_frame={timing.frames}',f'settb=1/{FPS}','setpts=N','format=yuv420p']
    af=f'atempo={timing.speed:.12f},{audio_lock(timing.samples)},{join_fades(timing.rendered_sec)}'
    ff('-i',source,'-vf',','.join(vf),'-af',af,
       '-c:v','libx264','-preset','ultrafast' if fixture else 'medium','-crf',18,'-threads',2,
       '-pix_fmt','yuv420p','-c:a','pcm_s16le','-r',FPS,'-fps_mode','cfr','-video_track_timescale',30000,'-f','mov',dest)
    for before,after in (('program_mix.wav','program_paced.wav'),('dialogue_key.wav','dialogue_paced.wav')):
        path=Path(dest).parent/before
        if path.is_file():ff('-i',path,'-af',af,'-c:a','pcm_f32le',Path(dest).parent/after)
    return dest


def loudness(path,target=-14):
    result=ff('-i',path,'-vn','-af',f'loudnorm=I={target}:TP=-1.0:LRA=7:print_format=json','-f','null','-',report=True).stderr.decode()
    data=json.loads(result[result.rindex('{'):result.rindex('}')+1])
    require(all(math.isfinite(float(data[k])) for k in ('input_i','input_tp','input_lra','input_thresh','target_offset')),'Silent/nonfinite audio master')
    return data


def master_audio(source,dest):
    first=loudness(source)
    norm=(LOUDNORM+':linear=true:measured_I={input_i}:measured_TP={input_tp}:measured_LRA={input_lra}:'
          'measured_thresh={input_thresh}:offset={target_offset}').format(**first)
    from fractions import Fraction
    audio=next(s for s in probe(source)['streams'] if s['codec_type']=='audio')
    seconds=float(int(audio['duration_ts'])*Fraction(audio['time_base'])) if 'duration_ts' in audio else duration(source)
    samples=round(seconds*HZ)
    # Measure decoded AAC, then drive high-crest audio into the oversampled limiter.
    # Keep each correction bounded and render from the original source (never the
    # previous lossy encode). 0.80 leaves headroom for AAC inter-sample overshoot.
    gain=0.
    with tempfile.TemporaryDirectory(prefix='.master-',dir=Path(dest).parent) as scratch:
        for attempt in range(3):
            trial=Path(scratch)/f'trial_{attempt}{Path(dest).suffix}'
            graph=(norm+f',volume={gain:.3f}dB,aresample=192000,'
                   'alimiter=limit=0.80:level=false:latency=true,'+audio_lock(samples))
            ff('-i',source,'-vn','-af',graph,'-ar',HZ,'-ac',2,'-c:a','aac','-b:a','192k',trial)
            final=loudness(trial)
            level,peak=float(final['input_i']),float(final['input_tp'])
            if -15.5<=level<=-12.5 and peak<=-.8 or attempt==2:
                os.replace(trial,dest)
                break
            gain=max(-12.,min(12.,gain+max(-6.,min(6.,-14.-level))))
    if not (-15.5<=level<=-12.5 and peak<=-.8):
        print(f'WARN Master outside mobile loudness/true-peak gate: {level:.2f} LUFS, {peak:.2f} dBTP',flush=True)
    return final


def finish_scene(source,dest):
    audio=dest.with_suffix('.m4a');master_audio(source,audio)
    ff('-i',source,'-i',audio,'-map','0:v:0','-map','1:a:0','-c:v','copy','-c:a','copy','-video_track_timescale',30000,'-movflags','+faststart',dest)
    return dest


def apply_split_cuts(clips,scenes,timings,folder,fixture=False):
    offsets=[0]
    for left,right in zip(scenes,scenes[1:]): offsets.append(round((right.get('j_cut_sec',0)-left.get('l_cut_sec',0))*FPS))
    offsets.append(0)
    pictures=[]
    for i,(source,scene,t) in enumerate(zip(clips,scenes,timings)):
        start,end=offsets[i:i+2]
        require(not scene.get('speaker') or start==end==0,'Split cut would desynchronize speech')
        if not start and not end: pictures.append(source);continue
        count=t.frames+end-start
        vf=(f'trim=start_frame={max(0,start)}:end_frame={t.frames+min(0,end)},setpts=PTS-STARTPTS,'
            f'tpad=start_mode=clone:start={max(0,-start)}:stop_mode=clone:stop={max(0,end)},'
            f'settb=1/{FPS},setpts=N,trim=end_frame={count}')
        dest=folder/f'picture_cut_{i+1:03d}.mp4'
        ff('-i',source,'-an','-vf',vf,'-c:v','libx264','-crf',18,'-threads',2,'-preset','ultrafast' if fixture else 'medium','-r',FPS,dest)
        pictures.append(dest)
    return pictures


def concat_input(paths,listing):
    # The runner owns these local, generated basenames; no shell or manifest text here.
    listing.write_text(''.join("file '"+str(Path(p).resolve()).replace("'","'\\''")+"'\n" for p in paths))
    return ['-f','concat','-safe','0','-i',listing]


def cinema_filters(enabled=True):
    return (['noise=alls=3:allf=t','vignette=PI/6',
             'eq=contrast=1.015:saturation=1.025:brightness=0.012:gamma=1.015','unsharp=5:5:0.18:5:5:0'] if enabled else [])


def finish_reel(clips,scenes,timings,folder,logo=None,fixture=False,preview=False,cinema_finish=True,programs=None,voice_keys=None):
    pictures=apply_split_cuts(clips,scenes,timings,folder,fixture)
    joined=folder/'joined.mov'
    ff(*concat_input(pictures,folder/'picture_concat.txt'),*concat_input(programs or clips,folder/'audio_concat.txt'),
       '-map','0:v:0','-map','1:a:0','-c:v','copy','-c:a','pcm_s16le','-video_track_timescale',30000,joined)
    # One uninterrupted ambience stream across every hard picture cut and freeze-drop.
    total=sum(t.frames for t in timings)/FPS;samples=round(total*HZ)
    key_inputs=concat_input(voice_keys,folder/'key_concat.txt') if voice_keys else ['-f','lavfi','-i',f'anullsrc=r={HZ}:cl=stereo:d={total}']
    ambient_mix=folder/'continuous_mix.wav'
    graph=(f'[0:a]{audio_lock(samples)}[program];[1:a]{audio_lock(samples)}[key];'
           f'[2:a]{audio_lock(samples)},volume=-32dB,{join_fades(total)}[bed];'
           f'[bed][key]{sidechain("ambience")}[ducked];'
           f'[program][ducked]amix=inputs=2:normalize=0:duration=first,{audio_lock(samples)}[mix]')
    ff('-i',joined,*key_inputs,'-stream_loop','-1','-i',ambience_bed(folder),
       '-filter_complex',graph,'-map','[mix]','-c:a','pcm_f32le',ambient_mix)
    audio=folder/'master.m4a';measure=master_audio(ambient_mix,audio)
    final=folder/('audio-preview.mp4' if preview else 'final.mp4')
    inputs=['-i',joined,'-i',audio]
    texture=','.join([*cinema_filters(cinema_finish),'format=yuv420p'])
    if logo:
        inputs+=['-i',logo]
        graph=(f'[0:v]{texture}[picture];[2:v]scale=108:108:force_original_aspect_ratio=decrease,format=rgba,colorchannelmixer=aa=0.65[logo];'
               '[picture][logo]overlay=42:138:eof_action=repeat,format=yuv420p[v]')
    else:graph=f'[0:v]{texture}[v]'
    ff(*inputs,'-filter_complex',graph,'-map','[v]','-map','1:a:0','-c:v','libx264','-preset','ultrafast' if fixture else 'medium',
       '-crf',18,'-threads',2,'-pix_fmt','yuv420p','-r',FPS,'-fps_mode','cfr','-c:a','copy','-video_track_timescale',30000,'-movflags','+faststart',final)
    light=folder/('audio-preview-720.mp4' if preview else 'final_720.mp4')
    ff('-i',final,'-vf','scale=720:1280:flags=lanczos','-c:v','libx264','-crf',18,'-preset','ultrafast' if fixture else 'medium',
       '-threads',2,'-pix_fmt','yuv420p','-r',FPS,'-c:a','copy','-video_track_timescale',30000,'-movflags','+faststart',light)
    save_json(folder/'audio_qa.json',{'loudness':measure,'frames':sum(t.frames for t in timings),'fps':FPS})
    return final,light


def storyboard_card(scene,references,timing,folder):
    """Real pinned PNGs and background; preview cards are deliberately not generated action."""
    from PIL import Image,ImageOps,ImageDraw,ImageFont
    bg=next(r['path'] for r in references if r['role']=='background')
    with Image.open(bg) as im: canvas=ImageOps.fit(im.convert('RGB'),(720,1280))
    characters=[r for r in references if r['role']=='character']
    for index,ref in enumerate(characters):
        with Image.open(ref['path']) as im:
            actor=im.convert('RGBA');bounds=actor.getbbox();actor=actor.crop(bounds) if bounds else actor
            actor.thumbnail((int(650/len(characters)),740),Image.Resampling.LANCZOS)
            x=int((index+.5)*720/len(characters)-actor.width/2)
            canvas.paste(actor,(x,1080-actor.height),actor)
    draw=ImageDraw.Draw(canvas);draw.rectangle((0,0,720,220),fill=(12,14,19))
    font=ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',22)
    from textwrap import wrap
    lines=[f'Scene {scene["scene_id"]} | {scene["shot_type"]}',f'{timing.rendered_sec:.3f}s | {scene["emotion"]} | AUDIO PREVIEW']
    lines+=wrap(scene.get('dialogue') or scene['visual_prompt'],52)[:4]
    for i,line in enumerate(lines):draw.text((20,16+i*30),line,font=font,fill='white')
    path=folder/'storyboard.png';canvas.save(path)
    return path


def storyboard_video(card,timing,dest):
    ff('-loop','1','-i',card,'-t',timing.provider_duration,'-vf',f'fps={FPS},format=yuv420p',
       '-c:v','libx264','-crf',18,'-threads',2,'-preset','ultrafast',dest)
    return dest

"""Reel 12 local-only audio bed; no service or provider calls."""
import json
import math
import subprocess
from pathlib import Path

TOTAL = 58
GAIN_DB = -25


def ff(*args):
    subprocess.run(['ffmpeg', '-nostdin', '-y', '-hide_banner', '-loglevel', 'error', *map(str, args)], check=True, timeout=180)


def probe(path):
    return json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_format', '-show_streams', '-of', 'json', str(path)], timeout=30))


def measure(path):
    p = subprocess.run(['ffmpeg', '-nostdin', '-hide_banner', '-i', str(path), '-map', '0:a:0', '-vn', '-af', 'loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json', '-f', 'null', '-'], check=True, capture_output=True, text=True, timeout=120)
    return json.loads(p.stderr[p.stderr.rfind('{'):p.stderr.rfind('}')+1])


def music_bed(track, work):
    info = probe(track)
    duration = float(info['format']['duration'])
    if not math.isfinite(duration) or duration < 1 or not any(s['codec_type'] == 'audio' for s in info['streams']):
        raise ValueError('Invalid BGM asset')
    # Decode once to a sample-exact intermediate; original tempo and pitch.
    source = work/'source_bgm.wav'
    ff('-i', track, '-map', '0:a:0', '-vn', '-ar', '48000', '-ac', '2', '-c:a', 'pcm_f32le', source)
    duration = float(probe(source)['format']['duration'])
    n = max(1, math.ceil((TOTAL-.15)/(duration-.15)))
    if n > 70:
        raise ValueError('Excessive BGM loop count')
    inputs = ['-i', source]*n
    graph = []
    last = '0:a'
    for i in range(1, n):
        out = f'loop{i}'
        graph.append(f'[{last}][{i}:a]acrossfade=d=0.15:c1=tri:c2=tri[{out}]')
        last = out
    graph.append(f'[{last}]apad,atrim=duration={TOTAL},asetpts=PTS-STARTPTS,afade=t=in:st=0:d=0.12,afade=t=out:st=57.65:d=0.35,volume={GAIN_DB}dB[bed]')
    bed = work/'quiet_bgm.wav'
    ff(*inputs, '-filter_complex', ';'.join(graph), '-map', '[bed]', '-c:a', 'pcm_f32le', bed)
    return bed, n


def mix_audio(native, track, work, confirmed_hit=None, story=None):
    work = Path(work)
    bed, loops = music_bed(track, work)
    dip = ''
    if confirmed_hit is not None:
        h = float(confirmed_hit)
        if not 37 <= h < 45:
            raise ValueError('Impact outside clip 7')
        # Input is a verified actual media timestamp, not the planned beat.
        dip = f",volume='if(between(t,{h-.2:.3f},{h+.15:.3f}),0,if(between(t,{h+.15:.3f},{h+.30:.3f}),(t-{h+.15:.3f})/0.15,1))':eval=frame"
    planned=''
    if story is not None:
        intervals=[(s['start']+e['start'],s['start']+e['end']) for s in story['scenes'] for e in s['dialogue_turns']+s.get('vocal_intervals',[])]
        # Additional conservative timed duck on BGM only, smoothed around each interval.
        expr='1'
        for start,end in intervals:
            gain=f'if(between(t,{start-.1:.3f},{end+.1:.3f}),0.5+0.5*min(1,max(max({start:.3f}-t,t-{end:.3f}),0)/0.1),1)'
            expr=f'min({expr},{gain})'
        planned=f",volume='{expr}':eval=frame"
    graph = ('[0:a]aresample=48000,aformat=channel_layouts=stereo,apad,atrim=duration=58,asetpts=PTS-STARTPTS,asplit=2[fg][key];'
             '[1:a][key]sidechaincompress=threshold=0.015:ratio=8:attack=12:release=220:makeup=1'
             + planned + dip + '[duck];[duck]asplit=2[bedout][music];[fg][music]amix=inputs=2:duration=first:normalize=0[mix]')
    mixed = work/'mixed_audio.wav'
    ff('-i', native, '-i', bed, '-filter_complex', graph, '-map', '[mix]', '-c:a', 'pcm_f32le', mixed, '-map', '[bedout]', '-c:a', 'pcm_f32le', work/'ducked_bgm.wav')
    stats = measure(mixed)
    vals = {k: float(stats[v]) for k,v in {'measured_I':'input_i','measured_TP':'input_tp','measured_LRA':'input_lra','measured_thresh':'input_thresh','offset':'target_offset'}.items()}
    if not all(math.isfinite(v) for v in vals.values()):
        raise ValueError('Invalid first-pass loudness')
    norm = work/'normalized_audio.wav'
    ff('-i', mixed, '-af', 'loudnorm=I=-14:TP=-1.5:LRA=11:linear=true:'+':'.join(f'{k}={v}' for k,v in vals.items()), '-ar', '48000', '-ac', '2', '-c:a', 'pcm_f32le', norm)
    encoded = work/'normalized_audio.m4a'
    def encode(gain):
        ff('-i', norm, '-af', f'volume={gain:.3f}dB', '-c:a', 'aac', '-ar', '48000', '-ac', '2', '-b:a', '160k', encoded)
    encode(0)
    peak = float(measure(encoded)['input_tp'])
    if not math.isfinite(peak):
        raise ValueError('Invalid encoded peak')
    if peak > -1:
        encode(-1.5-peak)
    return encoded, loops


def check_final(path):
    stats = measure(path)
    i, tp = float(stats['input_i']), float(stats['input_tp'])
    info = probe(path)
    v = next(s for s in info['streams'] if s['codec_type']=='video')
    if (v['width'], v['height'], v['r_frame_rate'], int(v['nb_frames'])) != (720,1280,'24/1',1392):
        raise ValueError('Wrong final frame geometry')
    if abs(float(info['format']['duration'])-TOTAL)>.05 or not any(s['codec_type']=='audio' and abs(float(s['duration'])-TOTAL)<=.05 for s in info['streams']):
        raise ValueError('Wrong final duration')
    if not (math.isfinite(i) and -16.5<=i<=-12 and math.isfinite(tp) and tp<=-1):
        raise ValueError(f'Final audio QA failed: {i} LUFS, {tp} dBTP')
    return {'duration':TOTAL,'frames':1392,'lufs':i,'dbtp':tp}


def fixture(track, work):
    work = Path(work)
    native = work/'fixture_native.wav'
    ff('-f','lavfi','-i',r'aevalsrc=0.015*sin(2*PI*220*t)+if(between(t\,8\,36)\,0.12*sin(2*PI*440*t)\,0)+if(between(t\,43.2\,43.24)\,0.6*sin(2*PI*900*t)\,0):s=48000','-t',TOTAL,'-ac','2','-c:a','pcm_f32le',native)
    encoded, loops = mix_audio(native, track, work, confirmed_hit=43.2)
    final = work/'fixture_final.mp4'
    ff('-f','lavfi','-i','color=c=gray:s=720x1280:r=24','-i',encoded,'-map','0:v:0','-map','1:a:0','-t',TOTAL,'-c:v','libx264','-threads','2','-preset','ultrafast','-pix_fmt','yuv420p','-c:a','copy',final)
    report = check_final(final)
    report['music_loops'] = loops
    report['base_gain_db'] = GAIN_DB
    print('REEL_12_AUDIO_FIXTURE_OK: '+json.dumps(report), flush=True)
    return report

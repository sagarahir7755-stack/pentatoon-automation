"""Local native-dialogue editing. All picture and sound cuts share a 30 fps clock."""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from core import ffmpeg_master as cinema, qa_gate
from core.studio_common import FPS, HZ, ROOT, ff, number, probe, project_path, require, save_json


@dataclass(frozen=True)
class Cut:
    start: float
    frames: int
    speed: float
    speech_end: float

    @property
    def rendered_sec(self):
        return self.frames / FPS

    @property
    def samples(self):
        return self.frames * HZ // FPS


def _audio_asset(kind, name):
    prefix = f'assets/{kind}/'
    require(isinstance(name, str), 'Local audio filename required')
    name = name.removeprefix(prefix)
    require(re.fullmatch(r'[\w.-]+\.(?:wav|mp3|m4a|flac|ogg)', name, re.I), 'Unsafe local audio filename')
    return project_path(prefix + name)


def _music(manifest):
    if 'music_file' in manifest:
        return _audio_asset('music', manifest['music_file'])
    # Older checkouts store the same studio track in the protected bgm directory.
    default = 'assets/music/cartoon_comedy_1.mp3'
    return project_path(default if (ROOT / default).is_file() else 'bgm/cartoon_comedy_1.mp3')


def _effects(manifest, scene):
    events = scene.get('sfx_events', [])
    require(isinstance(events, list) and len(events) <= 8, 'Invalid SFX cue list')
    if manifest.get('hook_stinger_sfx') and scene.get('id', scene.get('scene_id')) == 1:
        hook = manifest['hook_stinger_sfx']
        events = [dict(hook, at_sec=0) if isinstance(hook, dict) else {'file': hook}, *events]
    for event in events:
        require(isinstance(event, dict), 'Local SFX cue required')
        path = _audio_asset('sfx', event.get('file'))
        at, length = event.get('at_sec', 0), event.get('duration_sec', .5)
        require((at == 'post_speech' and scene.get('speaker')) or number(at, 0, 15), 'Invalid SFX timestamp')
        require(number(length, .03, 5), 'Invalid SFX duration')
        yield path, at, length


def _tail(scene):
    shock = (scene.get('beat', scene.get('archetype')) in ('punchline', 'shock', 'twist')
             or scene.get('emotion') in ('shock', 'shocked'))
    default = .5 if shock else .3
    post = scene.get('post_speech_action') is True or any(
        e.get('at_sec') == 'post_speech' for e in scene.get('sfx_events', []))
    tail = scene.get('end_tail_sec', 1. if post else default)
    require(number(tail, default, 1. if post else default), 'Invalid post-speech tail')
    return tail


def _camera(scene, seconds=0):
    cues = scene.get('camera_fx', [])
    if isinstance(cues, str):
        cues = [cues]
    require(isinstance(cues, list) and len(cues) <= 4, 'Invalid camera cue list')
    cues = [{'type': cue} if isinstance(cue, str) else cue for cue in cues]
    for cue in cues:
        require(isinstance(cue, dict) and cue.get('type') in
                ('dramatic_zoom', 'punch_in', 'impact_shake', 'whip_cut')
                and number(cue.get('at_sec', 0), 0, 15), 'Invalid camera cue')
    # A late shake or whip alone cannot cover a long static setup.
    if seconds > 3.5 and not any(c['type'] == 'dramatic_zoom' and c.get('at_sec', 0) <= 3.5 for c in cues):
        cues = [{'type': 'dramatic_zoom'}, *cues]
    return cues


def _drop(scene, seconds, speed=1.):
    cue = scene.get('bgm_freeze_drop')
    if cue is None or cue is False:
        return None
    length = cue.get('duration_sec', .8) if isinstance(cue, dict) else cue
    require(number(length, .6, 1.2), 'BGM freeze must last 0.6–1.2 seconds')
    at = cue.get('at_sec') if isinstance(cue, dict) else None
    require(at is None or number(at, 0, 15), 'Invalid BGM freeze timestamp')
    latest = max(0, seconds - length)
    return min(latest, at / speed) if at is not None else latest, min(seconds, length)


def validate_master(manifest):
    """Resolve cues before any generation. No prompt-to-audio provider fallback."""
    assets = {_music(manifest)}
    if manifest.get('watermark'):
        project_path('assets/logo.png')
    for scene in manifest['scenes']:
        require(not scene.get('j_cut_sec') and not scene.get('l_cut_sec'), 'Native speech requires hard cuts')
        _camera(scene)
        if 'speed_multiplier' in scene:
            require(number(scene['speed_multiplier'], .5, 2.), 'Invalid clip speed_multiplier')
        _drop(scene, 8)
        assets.update(path for path, _, _ in _effects(manifest, scene))
        require(type(scene.get('post_speech_action', False)) is bool, 'Use a boolean post-speech flag')
        if scene.get('speaker'):
            _tail(scene)
    for path in assets:
        require(any(s['codec_type'] == 'audio' for s in probe(path)['streams']), 'Missing local audio stream')


def _boundaries(path, seconds):
    # Band-limit only the detector so low-frequency foley cannot mask an edge.
    detector = 'highpass=f=120,lowpass=f=6000,silencedetect=n=-38dB:d=0.10'
    log = ff('-i', path, '-vn', '-af', detector, '-f', 'null', '-', report=True).stderr.decode()
    return qa_gate.silence_edges(log, seconds)


def _cut(scene, path):
    streams = probe(path)['streams']
    video = next(s for s in streams if s['codec_type'] == 'video')
    audio = next(s for s in streams if s['codec_type'] == 'audio')
    duration = qa_gate.stream_seconds(video)
    require(duration > 0, 'Missing video duration')
    start, end, speech_end = 0., duration, 0.
    action = scene.get('action_type')
    speed = 1.15 if action in ('chase', 'running', 'run', 'chase_run') else 1.05
    if action == 'slapstick':
        speed = scene.get('speed', 1.15)
        require(number(speed, 1.15, 1.20), 'Invalid slapstick speed')
    if 'speed_multiplier' in scene:
        speed = scene['speed_multiplier']
    require(number(speed, .5, 2.), 'Invalid clip speed_multiplier')
    if scene.get('speaker'):
        first, last = _boundaries(path, qa_gate.stream_seconds(audio, duration))
        # A valid but quiet clip below detector threshold is safer untrimmed.
        if last > first:
            start, end = max(0., first - .25), min(duration, last + _tail(scene))
            speech_end = last - start
        else:
            speech_end = end
    elif action in ('chase', 'running', 'run', 'chase_run') and 'duration_sec' not in scene:
        end = min(end, 3.2 * speed)
    frames = math.ceil((end - start) / speed * FPS - 1e-8)
    require(frames > 0, 'Empty scene cut')
    return Cut(start, frames, speed, speech_end / speed)


def _pace(scene, path, cut, directory):
    """Polish native sound before measuring gain. Never stretch speech for pacing."""
    directory.mkdir()
    polished, output = directory / 'polished.wav', directory / 'paced.mov'
    span = f'start={cut.start:.9f}:duration={cut.rendered_sec * cut.speed:.9f}'
    chain = (f'atrim={span},asetpts=PTS-STARTPTS,aresample={HZ},aformat=channel_layouts=stereo,'
             'highpass=f=85,afftdn=nr=5:nf=-45,equalizer=f=2800:t=q:w=1:g=2.5,'
             'acompressor=threshold=0.18:ratio=2:attack=10:release=100,'
             f'atempo={cut.speed},{cinema.audio_lock(cut.samples)}')
    ff('-i', path, '-vn', '-af', chain, '-c:a', 'pcm_f32le', polished)
    measured = cinema.loudness(polished, target=-16)
    gain = min(12., -16. - float(measured['input_i']))
    af = (f'volume={gain:.4f}dB,aresample=192000,alimiter=limit=0.84:level=false:latency=true,'
          f'{cinema.audio_lock(cut.samples)},{cinema.join_fades(cut.rendered_sec)}')
    fx = cinema.camera_filters({'camera_fx': _camera(scene, cut.rendered_sec)}, cut)
    vf = [f'trim={span}', 'setpts=PTS-STARTPTS', f'setpts=PTS/{cut.speed}', f'fps={FPS}',
          'scale=1080:1920:flags=lanczos', 'setsar=1', 'colorbalance=rs=0.008:bs=-0.008:pl=1',
          *fx, 'tpad=stop_mode=clone:stop=2', f'trim=end_frame={cut.frames}',
          f'settb=1/{FPS}', 'setpts=N', 'format=yuv420p']
    ff('-i', path, '-i', polished, '-map', '0:v:0', '-map', '1:a:0',
       '-vf', ','.join(vf), '-af', af, '-c:v', 'libx264', '-preset', 'veryfast',
       '-crf', 18, '-threads', 2, '-r', FPS, '-fps_mode', 'cfr', '-video_track_timescale', 30000,
       '-c:a', 'pcm_s16le', output)
    return output


def _program(manifest, paced, cuts, work):
    """One uninterrupted music timeline. Freeze only music, never voice, ambience or cues."""
    samples = sum(c.samples for c in cuts)
    source = work / 'native.wav'
    ff(*cinema.concat_input(paced, work / 'native.txt'), '-vn', '-af', cinema.audio_lock(samples),
       '-c:a', 'pcm_f32le', source)
    inputs = ['-i', source, '-stream_loop', '-1', '-i', _music(manifest)]
    speech_ranges = []
    graph = ['[0:a]asplit[program][detector]',
             f'[1:a]{cinema.audio_lock(samples)},volume=-14dB[music]']
    duck = '[music][key]' + cinema.sidechain()
    labels = ['[program]', '[ducked]']
    offset = 0
    for scene, cut in zip(manifest['scenes'], cuts):
        if scene.get('speaker'):
            end = offset + min(cut.samples, round(cut.speech_end * HZ))
            speech_ranges.append(f'between(n,{offset},{end - 1})')
        drop = _drop(scene, cut.rendered_sec, cut.speed)
        if drop:
            start = offset + round(drop[0] * HZ)
            stop = start + round(drop[1] * HZ)
            # 15 ms ramps outside the declared full-mute interval.
            duck += (f",aeval='val(ch)*clip(max({start}-n,n-{stop})/{round(.015 * HZ)},0,1)':c=stereo")
        for path, at, length in _effects(manifest, scene):
            when = cut.speech_end if at == 'post_speech' else float(at) / cut.speed
            length = min(length, cut.rendered_sec - when)
            if length <= 0:
                print('WARN SFX cue outside active cut', flush=True)
                continue
            inputs += ['-i', path]
            i = len(labels)
            stamp = offset + round(when * HZ)
            graph.append(f'[{i}:a]atrim=duration={length},asetpts=PTS-STARTPTS,aresample={HZ},'
                         f'aformat=channel_layouts=stereo,volume=-12dB,{cinema.join_fades(length)},'
                         f'adelay={stamp}S:all=1[fx{i}]')
            labels.append(f'[fx{i}]')
        offset += cut.samples
    # Only speaking windows drive ducking. Silent action foley remains audible.
    gate = '+'.join(speech_ranges) or '0'
    graph.append(f"[detector]aeval='val(ch)*({gate})':c=stereo,asplit[key][dialogue]")
    graph.append(duck + ',' + cinema.join_fades(samples / HZ) + '[ducked]')
    graph.append(''.join(labels) + f'amix=inputs={len(labels)}:normalize=0:duration=first,'
                 + cinema.audio_lock(samples) + '[mix]')
    output, key = work / 'program.wav', work / 'dialogue.wav'
    ff(*inputs, '-filter_complex', ';'.join(graph), '-map', '[mix]', '-c:a', 'pcm_f32le', output,
       '-map', '[dialogue]', '-c:a', 'pcm_f32le', key)
    return output, key


def master_reel(manifest, clips, folder):
    """Return the two videos and a verified report, including exact trim decisions."""
    validate_master(manifest)
    scenes = [dict(s, scene_id=s.get('id', s.get('scene_id')),
                   archetype=s.get('beat', s.get('archetype'))) for s in manifest['scenes']]
    clips, folder = list(clips), Path(folder)
    require(scenes and len(clips) == len(scenes), 'Scene/clip count mismatch')
    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.omni-', dir=folder) as scratch:
        work = Path(scratch)
        cuts = [_cut(s, p) for s, p in zip(scenes, clips)]
        paced = [_pace(s, p, c, work / str(i))
                 for i, (s, p, c) in enumerate(zip(scenes, clips, cuts))]
        program, key = _program(manifest, paced, cuts, work)
        logo = project_path('assets/logo.png') if manifest.get('watermark') else None
        # v2.1 adds continuous -32 dB local ambience, then corrects the decoded
        # AAC master and renders the textured full and lightweight versions.
        final, light = cinema.finish_reel(paced, scenes, cuts, folder, logo=logo,
                                          programs=[program], voice_keys=[key])
        report = qa_gate.run_qa(scenes, paced, final, folder, light=light,
                                scene_lufs=-16, trailing_limit=.65)
        report['cinema_version'] = '2.2'
        for row, cut in zip(report['scenes'], cuts):
            row.update(trim_start_sec=cut.start, speech_end_sec=cut.speech_end, speed=cut.speed)
        save_json(folder / 'qa_report.json', report)
    return final, light, report

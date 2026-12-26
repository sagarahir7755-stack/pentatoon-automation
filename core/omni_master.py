"""Local native-dialogue editing. All picture and sound cuts share a 30 fps clock."""
from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from core import ffmpeg_master as cinema, omni_edit, qa_gate
from core.studio_common import FPS, HZ, ROOT, ff, number, probe, project_path, require, save_json

FREEZE_SECONDS = 1.2
BGM_MOODS = ('normal', 'tense', 'twist_silence', 'emotional_drop')


def _has_speech(scene):
    return bool(scene.get('speaker') or scene.get('dialogue_turns'))


def _directed(scene):
    return bool(scene.get('_directed') or scene.get('dialogue_turns') or scene.get('vocal_direction'))


@dataclass(frozen=True)
class Cut:
    start: float
    frames: int
    speed: float
    speech_end: float
    lead_frames: int = 0
    source_duration: float = 0.

    def source_to_render(self, stamp):
        return min(self.rendered_sec, max(0., (stamp - self.start) / self.speed + self.lead_frames / FPS))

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
        require((at == 'post_speech' and _has_speech(scene)) or number(at, 0, 15), 'Invalid SFX timestamp')
        require(number(length, .03, 5), 'Invalid SFX duration')
        yield path, event if scene.get('_v231') else at, length


def _tail(scene):
    if scene.get('_v231'):
        hold = scene['_timing']['hold_sec']
        require(number(hold, 0, 15), 'Invalid planned reaction hold')
        return hold
    shock = (scene.get('beat', scene.get('archetype')) in ('punchline', 'shock', 'twist')
             or scene.get('emotion') in ('shock', 'shocked'))
    default = .5 if shock else .3
    post = scene.get('post_speech_action') is True or any(
        e.get('at_sec') == 'post_speech' for e in scene.get('sfx_events', []))
    tail = scene.get('end_tail_sec', 1. if post else default)
    minimum = .5 if _directed(scene) else default
    require(number(tail, default, 1. if post else minimum), 'Invalid post-speech tail')
    return max(tail, minimum)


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
    if not scene.get('_v231') and seconds > 3.5 and not any(
            c['type'] == 'dramatic_zoom' and c.get('at_sec', 0) <= 3.5 for c in cues):
        cues = [{'type': 'dramatic_zoom'}, *cues]
    return cues


def _drop(scene, seconds, speed=1., *, cut=None):
    cue = scene.get('bgm_freeze_drop')
    mood = scene.get('bgm_mood', 'normal')
    require(mood in BGM_MOODS, 'Invalid BGM mood')
    window = None
    if cue is not None and cue is not False:
        if cue is True:
            cue = FREEZE_SECONDS
        length = cue.get('duration_sec', .8) if isinstance(cue, dict) else cue
        require(number(length, .6, FREEZE_SECONDS), 'BGM freeze must last 0.6–1.2 seconds')
        at = cue.get('at_sec') if isinstance(cue, dict) else None
        require(at is None or number(at, 0, 15), 'Invalid BGM freeze timestamp')
        latest = max(0, seconds - length)
        if scene.get('_v231') and cut and isinstance(cue, dict) and (at is not None or cue.get('trigger')):
            when = omni_edit.event_time(scene, cut, cue, 'bgm_freeze_drop')
            window = (when, min(length, seconds - when))
        else:
            window = (min(latest, at / speed) if at is not None else latest, min(seconds, length))
    return (0., seconds) if mood == 'twist_silence' else window


def _music_gain(start, stop, gain='0'):
    """Apply a sample-indexed gain, ramping over 15 ms outside the target window."""
    ramp = f'clip(max({start}-n,n-{stop})/{round(.015 * HZ)},0,1)'
    return f",aeval='val(ch)*(1-(1-({gain}))*(1-{ramp}))':c=stereo"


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
        require(scene.get('bgm_freeze_drop') is not True, 'Normalize boolean freeze through prepare first')
        _drop(scene, 8)
        assets.update(path for path, _, _ in _effects(manifest, scene))
        require(type(scene.get('post_speech_action', False)) is bool, 'Use a boolean post-speech flag')
        if _has_speech(scene):
            _tail(scene)
    for path in assets:
        require(any(s['codec_type'] == 'audio' for s in probe(path)['streams']), 'Missing local audio stream')


def _boundaries(path, seconds):
    # Quiet consonants can fall well below -38 dB. Filter only the detector.
    detector = 'highpass=f=85,lowpass=f=8000,silencedetect=n=-50dB:d=0.15'
    log = ff('-i', path, '-vn', '-af', detector, '-f', 'null', '-', report=True).stderr.decode()
    first, last = qa_gate.silence_edges(log, seconds)
    # QA tolerates a few tens of milliseconds near an edge. For a destructive
    # trim, even a brief onset or release outside a pause must be retained.
    events = re.findall(r'silence_(start|end):\s*([-+.0-9eE]+)', log)
    if events and float(events[0][1]) > .001:
        first = 0.
    if events and events[-1][0] == 'end' and float(events[-1][1]) < seconds - .001:
        last = seconds
    return first, last


def _cut(scene, path):
    streams = probe(path)['streams']
    video = next(s for s in streams if s['codec_type'] == 'video')
    audio = next(s for s in streams if s['codec_type'] == 'audio')
    duration = qa_gate.stream_seconds(video)
    require(duration > 0, 'Missing video duration')
    start, end, speech_end = 0., duration, 0.
    lead_frames = 0
    action = scene.get('action_type')
    speed = 1.15 if action in ('chase', 'running', 'run', 'chase_run') else 1.05
    if action == 'slapstick':
        speed = scene.get('speed', 1.15)
        require(number(speed, 1.15, 1.20), 'Invalid slapstick speed')
    if 'speed_multiplier' in scene:
        speed = scene['speed_multiplier']
    strict = scene.get('_v231')
    if strict:
        speed = scene['_timing']['speed']
        if '_alignment' not in scene:
            from core.omni_performance import analyze_clip
            scene['_alignment'] = analyze_clip(scene, path)
    require(number(speed, .5, 2.), 'Invalid clip speed_multiplier')
    if _has_speech(scene):
        audio_seconds = qa_gate.stream_seconds(audio, duration)
        first, last = _boundaries(path, audio_seconds)
        if not 0 <= first < last:
            # A valid but quiet clip below detector threshold is safer untrimmed.
            first, last = 0., max(duration, audio_seconds)
        turns = scene.get('dialogue_turns')
        head = .35 if _directed(scene) else .25
        if turns:
            head += turns[0].get('pause_before_sec', 0.)
        tail = _tail(scene)
        boundary = last
        if strict:
            alignment = scene['_alignment']
            # Never cut earlier than either the audible edges or recognized words.
            # Footsteps can outlast the line. In that case actual aligned speech
            # controls cue placement, while the full native sound stays intact.
            if number(alignment.get('speech_end_sec'), 0, audio_seconds):
                first = min(first, alignment.get('speech_start_sec', first))
                boundary = alignment['speech_end_sec']
                last = max(boundary, last)
                scene['_speech_evidence'] = 'aligned'
            elif last >= audio_seconds - .001:
                boundary = min(last, max(first, scene['_timing']['speech_end_sec']))
                scene['_speech_evidence'] = 'estimated_from_plan'
            else:
                scene['_speech_evidence'] = 'estimated_from_sound'
            tail *= speed  # The planned hold is in final playback seconds.
        start = 0. if strict and scene.get('continuity_from_prev') else max(0., first - head)
        # Keep the opening/closing syllables outside the 15 ms fades even
        # when the provider leaves no room at all. Pad picture and audio together.
        lead_frames = max(0, math.ceil(2 - (first - start) * FPS / speed))
        end = max(min(duration, boundary + tail), last + 2 * speed / FPS)
        speech_end = boundary - start
    elif not strict and action in ('chase', 'running', 'run', 'chase_run') and 'duration_sec' not in scene:
        end = min(end, 3.2 * speed)
    frames = math.ceil((end - start) / speed * FPS - 1e-8)
    require(frames > 0, 'Empty scene cut')
    return Cut(start, frames + lead_frames, speed, speech_end / speed + lead_frames / FPS, lead_frames, duration)


def _pace(scene, path, cut, directory):
    """Polish native sound before measuring gain. Never stretch speech for pacing."""
    directory.mkdir()
    polished, output = directory / 'polished.wav', directory / 'paced.mov'
    span = f'start={cut.start:.9f}:duration={(cut.frames - cut.lead_frames) / FPS * cut.speed:.9f}'
    delay = cut.lead_frames * HZ // FPS
    # Flush the denoiser and tempo filter with silence before locking to the
    # frame count. The paired video trim takes only the needed cloned frames.
    chain = (f'atrim={span},asetpts=PTS-STARTPTS,aresample={HZ},aformat=channel_layouts=stereo,'
             'apad=pad_dur=0.15,highpass=f=85,afftdn=nr=5:nf=-45,equalizer=f=2800:t=q:w=1:g=2.5,'
             'acompressor=threshold=0.18:ratio=2:attack=10:release=100,'
             f'atempo={cut.speed},adelay={delay}S:all=1,{cinema.audio_lock(cut.samples)}')
    ff('-i', path, '-vn', '-af', chain, '-c:a', 'pcm_f32le', polished)
    measured = cinema.loudness(polished, target=-16)
    gain = min(12., -16. - float(measured['input_i']))
    af = (f'volume={gain:.4f}dB,aresample=192000,alimiter=limit=0.84:level=false:latency=true,'
          f'{cinema.audio_lock(cut.samples)},{cinema.join_fades(cut.rendered_sec)}')
    if scene.get('_v231'):
        vf = omni_edit.picture_timeline(cut)
        cues = omni_edit.camera_cues(scene, cut)
        fx = cinema.camera_filters({'camera_fx': cues, '_v231': True}, cut)
    else:
        vf = [f'trim={span}', 'setpts=PTS-STARTPTS', f'setpts=PTS/{cut.speed}', f'fps={FPS}']
        fx = cinema.camera_filters({'camera_fx': _camera(scene, cut.rendered_sec)}, cut)
        fx.extend([f'tpad=stop_mode=clone:stop={cut.frames}:start_mode=clone:start={cut.lead_frames}',
                   f'trim=end_frame={cut.frames}'])
    vf.extend(['scale=1080:1920:flags=lanczos', 'setsar=1', 'colorbalance=rs=0.008:bs=-0.008:pl=1',
               *fx, f'settb=1/{FPS}', 'setpts=N', 'format=yuv420p'])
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
             f'[1:a]aresample={HZ},aformat=channel_layouts=stereo,asetpts=N/SR/TB,volume=-14dB[music]']
    duck = '[music][key]' + cinema.sidechain()
    labels = ['[program]', '[ducked]']
    offset = 0
    for scene, cut in zip(manifest['scenes'], cuts):
        if _has_speech(scene):
            end = offset + min(cut.samples, round(cut.speech_end * HZ))
            if scene.get('_speech_evidence') == 'estimated_from_plan':
                end = offset + cut.samples  # Keep ducking through an uncertain last word.
            speech_ranges.append(f'between(n,{offset},{end - 1})')
        mood = scene.get('bgm_mood', 'normal')
        if mood in ('tense', 'emotional_drop'):
            # Start 12 dB below the normal bed. Tension builds back to the
            # original level over the shot. Both still duck under every voice.
            low = 10 ** (-12 / 20)
            gain = f'{low:.8f}'
            if mood == 'tense':
                gain += f'+{1-low:.8f}*clip((n-{offset})/{cut.samples},0,1)'
            duck += _music_gain(offset, offset + cut.samples, gain)
        drop = _drop(scene, cut.rendered_sec, cut.speed, cut=cut)
        scene['_mute_window'] = drop
        if drop:
            start = offset + round(drop[0] * HZ)
            stop = start + round(drop[1] * HZ)
            duck += _music_gain(start, stop)
        for path, at, length in _effects(manifest, scene):
            if scene.get('_v231'):
                when = omni_edit.event_time(scene, cut, at, 'sfx')
                available = cut.rendered_sec - when
                if available < length:
                    scene.setdefault('_edit_warnings', []).append(
                        f'SFX requested {length:.3f}s, only {available:.3f}s retained')
            else:
                when = cut.speech_end if at == 'post_speech' else float(at) / cut.speed
                available = cut.rendered_sec - when
            length = min(length, available)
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
    graph.append(f"[detector]aeval='val(ch)*({gate})':c=stereo,asplit[control][dialogue]")
    # Keep the detector live until the music has drained. A split audio source
    # can signal EOF before the independent MP3 decoder finishes resampling.
    graph.append("[control]apad[key]")
    graph.append(duck + f',atrim=end_sample={samples},' + cinema.join_fades(samples / HZ) + '[ducked]')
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
        program, key = _program(dict(manifest, scenes=scenes), paced, cuts, work)
        logo = project_path('assets/logo.png') if manifest.get('watermark') else None
        # v2.1 adds continuous -32 dB local ambience, then corrects the decoded
        # AAC master and renders the textured full and lightweight versions.
        final, light = cinema.finish_reel(paced, scenes, cuts, folder, logo=logo,
                                          programs=[program], voice_keys=[key])
        report = qa_gate.run_qa(scenes, paced, final, folder, light=light,
                                scene_lufs=-16, trailing_limit=.65)
        upgraded = manifest.get('schema_version') == 'omni-2.3' or any(
            _directed(s) or 'bgm_mood' in s for s in scenes)
        report['cinema_version'] = '2.3' if upgraded else '2.2'
        if manifest.get('schema_version') == 'omni-2.3.1':
            from core.omni_performance import review_reel
            report['cinema_version'] = '2.3.1'
            report['performance'] = review_reel(scenes, clips, cuts, folder, paced=paced)
        for row, cut, scene in zip(report['scenes'], cuts, scenes):
            row.update(trim_start_sec=cut.start, speech_end_sec=cut.speech_end, speed=cut.speed,
                       lead_frames=cut.lead_frames, bgm_mood=scene.get('bgm_mood', 'normal'),
                       bgm_mute_window_sec=scene['_mute_window'])
            if scene.get('_v231'):
                row.update(events=scene.get('_edit_cues', []), edit_warnings=scene.get('_edit_warnings', []),
                           continuity_anchor=scene.get('_anchor'), speech_end_evidence=scene.get('_speech_evidence'))
                if _has_speech(scene):
                    target = _tail(scene)
                    retained = max(0., cut.source_to_render(cut.source_duration) - cut.speech_end)
                    row.update(hold_target_sec=target, hold_available_sec=retained)
                    if retained + .001 < target:
                        row['edit_warnings'].append(f'Reaction window short by {target-retained:.3f}s')
        save_json(folder / 'qa_report.json', report)
    return final, light, report

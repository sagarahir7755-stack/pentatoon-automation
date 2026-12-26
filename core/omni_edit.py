"""Omni 2.3.1 edit decisions shared by anchoring, rendering and review."""
from core.studio_common import FPS, ff, file_hash, number, require


def picture_timeline(cut):
    """Select the same frames before either editorial effects or PNG extraction."""
    source_duration = (cut.frames - cut.lead_frames) / FPS * cut.speed
    return [
        f'trim=start={cut.start:.9f}:duration={source_duration:.9f}',
        'settb=AVTB', 'setpts=PTS-STARTPTS', f'setpts=PTS/{cut.speed}',
        # A nonzero source timestamp must not round down to replace frame zero.
        f'fps={FPS}:round=up',
        f'tpad=stop_mode=clone:stop={cut.frames}:start_mode=clone:start={cut.lead_frames}',
        f'trim=end_frame={cut.frames}', f'settb=1/{FPS}', 'setpts=N'
    ]


def write_anchor(path, cut, anchor):
    frame = cut.frames - 1
    vf = [*picture_timeline(cut), f'trim=start_frame={frame}', 'setpts=PTS-STARTPTS']
    ff('-i', path, '-an', '-vf', ','.join(vf), '-frames:v', 1, anchor)
    return dict(outgoing_frame=frame, incoming_frame=0, sha256=file_hash(anchor),
                review='REVIEW_REQUIRED')


def event_time(scene, cut, cue, kind):
    """Map source-time cues once. The editor never treats guesses as word alignment."""
    from core.omni_events import resolve_event
    trigger = cue.get('trigger')
    stamp = cue.get('at_sec')
    speech = cut.start + (cut.speech_end - cut.lead_frames / FPS) * cut.speed
    if trigger or stamp == 'post_speech':
        trigger = trigger or 'speech_end'
        event = dict(cue, trigger=trigger)
        if stamp == 'post_speech':
            event.pop('at_sec')
        source, provenance = resolve_event(scene, event, speech_end=speech)
        if provenance == 'detected_audio_boundary':
            provenance = scene.get('_speech_evidence', 'estimated_from_sound')
    elif stamp is not None:
        source = stamp + cue.get('delay_sec', 0)
        provenance, trigger = 'explicit', 'explicit_timestamp'
    else:
        # Untimed cues are anchored in the retained shot, not the raw lead-in.
        rendered = 0.
        if kind == 'whip_cut':
            rendered = max(0., cut.rendered_sec - .08)
        elif kind == 'punch_in':
            rendered = cut.speech_end if cut.speech_end else cut.rendered_sec / 2
        source = cut.start + (rendered - cut.lead_frames / FPS) * cut.speed
        provenance, trigger = 'estimated', 'editor_default'
    raw = (source - cut.start) / cut.speed + cut.lead_frames / FPS
    at = cut.source_to_render(source)
    if kind not in ('sfx', 'bgm_freeze_drop'):
        at = min(cut.frames - 1, round(at * FPS)) / FPS
    scene.setdefault('_edit_cues', []).append(dict(
        kind=kind, trigger=trigger, source_sec=source, rendered_sec=at,
        provenance=provenance, clamped=raw < 0 or raw >= cut.rendered_sec))
    if raw < 0 or raw >= cut.rendered_sec:
        scene.setdefault('_edit_warnings', []).append(f'{kind} cue outside retained shot')
    return at


def camera_cues(scene, cut):
    """Bound cumulative zoom and skip overlapping impact shakes."""
    result = []
    for cue in scene.get('camera_fx', []):
        kind = cue['type']
        stamp = event_time(scene, cut, cue, kind)
        target = cue.get('target_character')
        side = scene['screen_positions'][target] if target else 'CENTER'
        focus = {'LEFT': .35, 'RIGHT': .65}.get(side, .5)
        default = {'punch_in': .15, 'impact_shake': .025}.get(kind, .12)
        result.append(dict(type=kind, frame=round(stamp * FPS), focus=focus,
                           intensity=cue.get('intensity', default)))
    zoom, previous_shake = 1., -FPS
    approved = []
    for cue in sorted(result, key=lambda x: x['frame']):
        require(number(cue['intensity'], .001, .2), 'Invalid effect strength')
        if cue['type'] in ('dramatic_zoom', 'punch_in'):
            # Preserve the two-shot and the prop whenever both matter.
            limit = 1.10 if scene.get('props') or len(scene.get('cast', [])) > 1 else 1.20
            cue['intensity'] = min(limit / zoom - 1, cue['intensity'])
            if cue['intensity'] < .001:
                scene.setdefault('_edit_warnings', []).append('Additional zoom suppressed at safe crop limit')
                continue
            zoom *= 1 + cue['intensity']
        if cue['type'] == 'impact_shake':
            if cue['frame'] - previous_shake < round(.32 * FPS):
                scene.setdefault('_edit_warnings', []).append('Overlapping impact shake suppressed')
                continue
            previous_shake = cue['frame']
        approved.append(cue)
    return approved

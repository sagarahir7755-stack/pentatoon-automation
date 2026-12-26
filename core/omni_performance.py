"""Optional, local evidence for Omni performance review. No provider or retry path."""
from __future__ import annotations

from difflib import SequenceMatcher
from functools import lru_cache
from importlib.util import find_spec
import json
import math
import os
from pathlib import Path

from core.camera_director import SAFE_ZONE
from core.omni_events import lines, resolve_event, tokens
from core.studio_common import FPS, ROOT, ff, number, read_json


def _resource(key, package, marker=None):
    """Only use an operator-supplied local file. Never pass a model name to a loader."""
    try:
        value = os.environ.get(key, '')
        if value and Path(value, marker or '').is_file() and find_spec(package):
            return str(Path(value).resolve())
    except (OSError, ValueError, ImportError):
        pass
    return None


def _speech_path():
    return _resource('PENTATOON_VOSK_MODEL', 'vosk', 'am/final.mdl')


def _face_path():
    return _resource('PENTATOON_FACE_LANDMARKER', 'mediapipe')


def capabilities():
    """Configuration only. Availability is confirmed on the first real decode."""
    return {'speech': 'CONFIGURED' if _speech_path() else 'NOT_AVAILABLE',
            'mouth_motion': 'CONFIGURED' if _face_path() else 'NOT_AVAILABLE'}


@lru_cache(maxsize=1)
def _vosk(path):
    from vosk import Model
    return Model(model_path=path)


def _recognize(path, model):
    from vosk import KaldiRecognizer
    recognizer = KaldiRecognizer(_vosk(model), 16000)
    recognizer.SetWords(True)
    pcm = ff('-protocol_whitelist', 'file,pipe', '-i', path, '-t', 16, '-vn',
             '-ac', 1, '-ar', 16000, '-f', 's16le', 'pipe:1').stdout
    words = []
    for start in range(0, len(pcm), 8000):
        if recognizer.AcceptWaveform(pcm[start:start+8000]):
            words.extend(json.loads(recognizer.Result()).get('result', []))
    words.extend(json.loads(recognizer.FinalResult()).get('result', []))
    return words


@lru_cache(maxsize=1)
def _pronunciations():
    mapping = read_json(ROOT / 'config/pronunciation_map.json')['replacements']
    return {key.casefold(): tokens(value) for key, value in mapping.items()}


def _expanded(words):
    """Preserve original word offsets across controlled aliases such as Pentabro."""
    expanded, offsets = [], []
    for index, word in enumerate(words):
        for part in _pronunciations().get(word, [word]):
            expanded.append(part)
            offsets.append(index)
    return expanded, offsets


def compare_speech(scene, detected):
    """Only exact, high-confidence matches expose timings to the editor."""
    dialogue = lines(scene)
    groups = [tokens(line['dialogue']) for line in dialogue]
    words = [word for group in groups for word in group]
    expected, source = _expanded(words)
    recognized = [tokens(row['word']) for row in detected]
    if any(len(parts) != 1 for parts in recognized):
        return {'status': 'LOW_CONFIDENCE', 'issues': ['ambiguous_recognition_token']}
    observed, indices = _expanded([parts[0] for parts in recognized])
    maximum = scene.get('seconds', scene.get('duration_sec', 15)) + .1
    valid = all(number(row.get('start'), 0, maximum) and number(row.get('end'), 0, maximum)
                and row['start'] < row['end'] and number(row.get('conf'), 0, 1)
                for row in detected)
    if not valid:
        return {'status': 'LOW_CONFIDENCE', 'issues': ['invalid_word_timing_or_confidence']}
    confidence = sum(w['conf'] for w in detected) / max(1, len(detected))
    report = {'confidence': round(confidence, 3), 'expected_words': len(words),
              'observed_words': len(detected), 'issues': []}
    issues = report['issues']
    if not expected and not observed:
        return dict(report, status='NOT_APPLICABLE')
    if not observed:
        return dict(report, status='REVIEW_REQUIRED', issues=['no_recognized_speech'])
    if not expected:
        return dict(report, status='WARN', issues=['unexpected_speech'])
    if any(a['end'] > b['start'] + .001 for a, b in zip(detected, detected[1:])):
        return dict(report, status='LOW_CONFIDENCE', issues=['overlapping_word_times'])
    if any(w['conf'] < .55 for w in detected) or confidence < .70:
        return dict(report, status='LOW_CONFIDENCE', issues=['uncertain_transcript'])
    if expected != observed:
        # Do not treat untranslated Roman Hindi as proof of missing Hindi audio.
        def is_latin(seq):
            return any('a' <= c <= 'z' for w in seq for c in w)
        if is_latin(expected) != is_latin(observed):
            return dict(report, status='REVIEW_REQUIRED', issues=['script_difference'])
        report['differences'] = []
        for op, i, j, a, b in SequenceMatcher(None, expected, observed, autojunk=False).get_opcodes():
            if op == 'equal':
                continue
            kind = {'delete': 'missing', 'insert': 'extra', 'replace': 'substitution'}[op]
            if op == 'insert' and any(expected[k:k+b-a] == observed[a:b] for k in range(len(expected))):
                kind = 'repeated'
            issues.append(kind)
            if j == len(expected) and op != 'insert':
                issues.append('check_final_word')
            report['differences'].append({'kind': kind, 'expected_word': source[i]+1 if i < len(source)
                                          else len(words)+1, 'near_sec': detected[indices[a]]['start']
                                          if a < len(indices) else detected[-1]['end']})
        if len(groups) == 2:
            first, second = (_expanded(g)[0] for g in groups)
            if observed == second + first:
                issues.append('turns_reversed')
            elif observed == first:
                issues.append('missing_reply')
        return dict(report, status='WARN')

    # Some model tokens span more than one scripted word. Never invent a split.
    spans = []
    for n, word in enumerate(words):
        first = indices[source.index(n)]
        last = indices[len(source)-1-source[::-1].index(n)]
        spans.append({'word': word, 'start': detected[first]['start'], 'end': detected[last]['end']})
    if any(a['end'] > b['start'] + .001 for a, b in zip(spans, spans[1:])):
        return dict(report, status='REVIEW_REQUIRED', issues=['ambiguous_word_mapping'])
    turns, start = [], 0
    for line, group in zip(dialogue, groups):
        begin, end = spans[start]['start'], spans[start + len(group)-1]['end']
        gap = begin - (turns[-1]['end_sec'] if turns else 0.)
        if gap + .12 < line.get('pause_before_sec', 0):
            issues.append('short_scripted_pause')
        turns.append({'speaker': line['speaker'], 'start_sec': begin, 'end_sec': end,
                      'pause_sec': round(gap, 3)})
        start += len(group)
    return dict(report, status='WARN' if issues else 'PASS', words=spans, turns=turns,
                speech_start_sec=spans[0]['start'], speech_end_sec=spans[-1]['end'])


# Use the ratio of inner lip distance to mouth width, not frame differences
# (which would also count head movement, blinks, camera shake and zoom).
SAMPLE_HZ = 12


def _track(path, model, count):
    import mediapipe as mp
    import numpy as np
    vision = mp.tasks.vision
    options = vision.FaceLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_path=model), num_faces=count+1,
        min_face_detection_confidence=.7, min_face_presence_confidence=.7,
        running_mode=vision.RunningMode.VIDEO)
    pixels = ff('-protocol_whitelist', 'file,pipe', '-i', path, '-t', 16, '-an', '-vf',
                f'fps={SAMPLE_HZ},scale=270:480', '-f', 'rawvideo', '-pix_fmt', 'rgb24', 'pipe:1').stdout
    frames = np.frombuffer(pixels, dtype=np.uint8).reshape(-1, 480, 270, 3)
    samples, extra, unsafe = [], 0, 0
    with vision.FaceLandmarker.create_from_options(options) as tracker:
        for index, frame in enumerate(frames):
            stamp = index / SAMPLE_HZ
            image = mp.Image(image_format=mp.ImageFormat.SRGB, data=frame.copy())
            result = tracker.detect_for_video(image, round(stamp*1000))
            faces = sorted(result.face_landmarks, key=lambda face: face[1].x)
            extra += len(faces) > count
            if len(faces) != count or any(b[1].x - a[1].x < .14 for a, b in zip(faces, faces[1:])):
                continue
            ratios = []
            for face in faces:
                def distance(a, b):
                    return math.hypot((face[a].x-face[b].x)*270, (face[a].y-face[b].y)*480)
                width = distance(61, 291)
                # Skip strongly turned heads, tiny mouths and edge-clipped lips.
                if width < 9 or abs(face[1].x - (face[61].x + face[291].x)/2)*270 > width*.48:
                    break
                if any(not (0 < face[i].x < 1 and 0 < face[i].y < 1) for i in (61, 291, 13, 14)):
                    break
                ratios.append(distance(13, 14) / width)
            if len(ratios) == count:
                unsafe += any(not (SAFE_ZONE['face_top'] <= f[1].y <= SAFE_ZONE['face_bottom']
                                   and f[1].x <= SAFE_ZONE['ui_right']) for f in faces)
                samples.append((stamp, ratios))
    return samples, len(frames), extra, unsafe


def compare_motion(scene, speech, tracks):
    samples, total, extra, unsafe = tracks
    coverage = len(samples) / max(1, total)
    report = {'coverage': round(coverage, 3), 'extra_face_frames': extra,
              'outside_face_band_frames': unsafe, 'issues': [], 'turns': [],
              'method': 'Lip aperture by left-to-right slot. Identity and phonemes unverified.'}
    issues = report['issues']
    if extra >= 3:
        issues.append('possible_extra_face')
    if unsafe >= 3:
        issues.append('check_framing')
    if coverage < .75:
        return dict(report, status='LOW_CONFIDENCE')
    turns = speech.get('turns') or scene.get('_timing', {}).get('turns', [])
    report['windows'] = 'recognized_words' if speech.get('turns') else 'estimated'
    if not turns:
        if lines(scene):
            return dict(report, status='REVIEW_REQUIRED')
        return dict(report, status='WARN' if issues else 'NOT_APPLICABLE')
    for turn, line in zip(turns, lines(scene)):
        speaker = line['speaker']
        start, end = turn['start_sec'], turn['end_sec']
        segment = [(t, gaps) for t, gaps in samples if start <= t <= end]
        if len(segment) < max(4, (end-start)*SAMPLE_HZ*.7):
            return dict(report, status='LOW_CONFIDENCE')
        active = {}
        for i, key in enumerate(scene['cast']):
            active[key] = [t for (p, a), (t, b) in zip(segment, segment[1:])
                           if t-p < 1.5/SAMPLE_HZ and abs(a[i]-b[i]) >= .055]
        report['turns'].append({'expected': speaker,
                                'active_intervals': {k: len(v) for k, v in active.items()}})
        voice = active[speaker]
        if len(voice) < 2:
            issues.append('little_speaking_motion')
        elif speech.get('turns') and voice[0] - start > .35:
            issues.append('possible_late_lips')
        for key, motion in active.items():
            if key != speaker and len(motion) >= 3:
                issues.append('possible_wrong_speaker' if len(voice) < 2 else 'listener_motion')
                if len(set(motion).intersection(voice)) >= 3:
                    issues.append('possible_simultaneous_speaking')
    return dict(report, status='WARN' if issues else 'REVIEW_REQUIRED')


def analyze_clip(scene, path):
    """Return raw seconds only on reliable recognition. Optional failures stay local."""
    report = {'status': 'NOT_AVAILABLE'}
    model = _speech_path()
    if model:
        try:
            report = compare_speech(scene, _recognize(path, model))
        except Exception:
            report = {'status': 'NOT_AVAILABLE', 'issues': ['local_recognition_failed']}
    report['mouth_motion'] = {'status': 'NOT_AVAILABLE'}
    face_model = _face_path()
    if face_model:
        try:
            tracks = _track(path, face_model, len(scene['cast']))
            report['mouth_motion'] = compare_motion(scene, report, tracks)
        except Exception:
            report['mouth_motion'] = {'status': 'NOT_AVAILABLE', 'issues': ['local_tracking_failed']}
    return report


def _review_marks(scene, cut):
    """Frame indices in the retained 30 fps output, including both sides of a cut."""
    evidence = scene.get('_alignment', {})
    marks = {0: ['in'], cut.frames-1: ['out']}

    def add(seconds, label):
        index = min(cut.frames-1, max(0, round(seconds*FPS)))
        marks.setdefault(index, []).append(label)

    turns = evidence.get('turns') or scene.get('_timing', {}).get('turns', [])
    source = 'ASR' if evidence.get('turns') else 'plan'
    for index, turn in enumerate(turns, 1):
        add(cut.source_to_render(turn['start_sec']), f'T{index} start ({source})')
        add(cut.source_to_render(turn['end_sec']), f'T{index} end ({source})')
    if turns:
        add(cut.speech_end + .24, 'check reaction')
    for event, stamp in scene.get('event_times', {}).items():
        add(cut.source_to_render(stamp), event + ' (authored)')
    for cue in scene.get('reaction_cues', []):
        stamp, origin = resolve_event(scene, cue)
        add(cut.source_to_render(stamp), f'reaction ({origin})')
    for cue in scene.get('_edit_cues', []):
        add(cue['rendered_sec'], cue['trigger'] + ' ' + cue['provenance'])
    return dict(sorted(marks.items()))


def _sheet(scene, path, cut, folder, paced):
    """Decode only review frames. Use the paced clip when available for real crops."""
    from PIL import Image, ImageDraw, ImageFont
    from core.omni_edit import picture_timeline
    from core.qa_gate import safe_zone_guides
    marks = _review_marks(scene, cut)
    select = '+'.join(f'eq(n,{index})' for index in marks)
    w, h, bar = 270, 480, 44
    filters = [] if paced else picture_timeline(cut)
    filters += [f"select='{select}'", f'scale={w}:{h}']
    raw = ff('-protocol_whitelist', 'file,pipe', '-i', path, '-vf', ','.join(filters),
             '-an', '-vsync', 0, '-pix_fmt', 'rgb24', '-f', 'rawvideo', 'pipe:1').stdout
    stride = w*h*3
    if len(raw) != stride*len(marks):
        raise ValueError('Missing review frame')
    canvas = Image.new('RGB', (w*min(4, len(marks)), (h+bar)*math.ceil(len(marks)/4)), (15, 17, 23))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf', 14)
    for n, (index, labels) in enumerate(marks.items()):
        x, y = w*(n % 4), (h+bar)*(n//4)
        frame = Image.frombytes('RGB', (w, h), raw[n*stride:(n+1)*stride])
        canvas.paste(safe_zone_guides(frame), (x, y+bar))
        draw.text((x+6, y+4), f"S{scene['scene_id']}   F{index}   {index/FPS:.3f}s", font=font)
        draw.text((x+6, y+24), ' / '.join(labels)[:30], font=font, fill='#f7d98c')
    name = f"review_scene_{scene['scene_id']:03d}.jpg"
    canvas.save(Path(folder) / name, quality=94, subsampling=0)
    return {'file': name, 'timeline': 'paced' if paced else 'retained_source',
            'frames': [{'frame': i, 'labels': labels} for i, labels in marks.items()]}


def review_reel(scenes, clips, cuts, folder, paced=None):
    """Advisory only. No technical pass, publication, or retry decision is made here."""
    rows = []
    for i, (scene, path, cut) in enumerate(zip(scenes, clips, cuts, strict=True)):
        evidence = scene.get('_alignment', {'status': 'NOT_AVAILABLE'})
        row = {'scene_id': scene['scene_id'], 'speech': {k: v for k, v in evidence.items()
                                                          if k != 'mouth_motion'},
               'mouth_motion': evidence.get('mouth_motion', {'status': 'NOT_AVAILABLE'})}
        try:
            row['sheet'] = _sheet(scene, paced[i] if paced else path, cut, folder, bool(paced))
        except Exception:
            row['sheet'] = {'status': 'NOT_AVAILABLE', 'issue': 'review_frame_extraction_failed'}
        rows.append(row)
    return {'status': 'REVIEW_REQUIRED', 'scenes': rows,
            'manual_checks': [
                'Compare outgoing and incoming poses, character identities, cast count, eyelines and motion.',
                'Verify prop placement, ownership, duplicates, hand contact, reactions and joke timing.',
                'Check for unwanted smiles during panic, lost actions and framing outside safe zones.',
                'Confirm voices, pronunciation, overlap, listener lips and synchronization by listening. '
                'A matching transcript alone cannot verify speaker identity or phoneme alignment.']}

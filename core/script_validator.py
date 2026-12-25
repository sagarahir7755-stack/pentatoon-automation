"""Strict v2 story, language, cue, prop and spatial preflight. No network."""
from __future__ import annotations
from copy import deepcopy
import re
from core.studio_common import ROOT, require, number, read_json
from core.camera_director import validate_camera
from core.motion_rules import validate_motion
from core.prompt_compiler import DEFAULT_LIGHTING
from core.lipsync_engine import face_hygiene

GRAMMAR = read_json(ROOT / 'config/story_grammar.json')
PROPS = read_json(ROOT / 'config/prop_library.json')
PRONUNCIATION = read_json(ROOT / 'config/pronunciation_map.json')['replacements']


def reel_limits(manifest):
    """Explicit opt-in only; shared by script estimates and measured audio timing."""
    require(type(manifest.get('extended_reel', False)) is bool, 'extended_reel must be boolean')
    profile = GRAMMAR['extended_reel'] if manifest.get('extended_reel') else GRAMMAR
    return profile['scene_count'], profile['target_seconds']


def active_prop_motion(scene):
    motion = scene.get('active_motion')
    if motion is None:
        return False
    require(scene.get('_extended_reel') is True and isinstance(motion, dict)
            and motion.get('type') == 'continuous_prop_reveal'
            and scene.get('archetype') == 'twist' and scene.get('action_type') == 'reaction'
            and motion.get('actor') == scene.get('speaker')
            and motion.get('prop') in scene.get('props', [])
            and isinstance(motion.get('action'), str) and len(motion['action'].split()) >= 15,
            'Active reaction needs a continuous, visible locked-prop reveal')
    assert_visual_only(motion['action'], scene)
    return True


def assert_visual_only(prompt, scene):
    """Reject quoted speech and copied dialogue fragments before any video request."""
    require(not re.search(r'"[^"\n]+"|[“][^”\n]+[”]|(?<!\w)\x27[^\x27\n]+\x27(?!\w)', prompt),
            'Quoted speech/text is prohibited in visual prompts')
    require(not re.search(r'(?i)\b(?:says?|speaks?|shouts?|yells?|asks?|replies?|dialogue|tts_text)\s*[:=]', prompt),
            'Spoken dialogue is prohibited in visual prompts')
    def words(value):return re.sub(r'[^\w\s]', ' ', value.casefold()).split()
    target=' '+' '.join(words(prompt))+' '
    for field in ('dialogue','tts_text'):
        tokens=words(scene.get(field,''))
        if not tokens:continue
        size=min(3,len(tokens))
        require(not any(' '+' '.join(tokens[i:i+size])+' ' in target for i in range(len(tokens)-size+1)),
                'Dialogue text leaked into visual prompt')


def validate_retention(scene, seconds, warnings=None):
    """Check estimated preflight timing and measured timing again before video spend."""
    if scene['action_type'] not in ('dialogue','reaction'):return
    dynamic=any(c['type'] in ('punch_in','dramatic_zoom') for c in scene.get('camera_fx',[])) or active_prop_motion(scene)
    require(seconds <= 3.5 or dynamic, 'Static speaking/reaction clip exceeds 3.5s; add punch_in, dramatic_zoom or active motion')
    if seconds >= 3.2 and not dynamic and warnings is not None:
        warnings.append(f'Scene {scene["scene_id"]}: approaches 3.5s; recommend punch_in for visual retention')


def phonetic_text(text):
    for source, target in sorted(PRONUNCIATION.items(), key=lambda x: -len(x[0])):
        text = re.sub(r'(?<!\w)' + re.escape(source) + r'(?!\w)', target, text, flags=re.I)
    return text


def lint_prompt(scene, prop_locks):
    prompt = scene.get('visual_prompt', '')
    require(isinstance(prompt, str) and 25 <= len(prompt.split()) <= 250, 'visual_prompt requires 25–250 words')
    assert_visual_only(prompt+' '+scene.get('visual_beat',{}).get('action',''),scene)
    # Lint author input, not the compiler's trusted negative exclusion clauses.
    text = ' '.join([prompt, scene.get('dialogue', ''), scene.get('tts_text', ''),
                     scene.get('visual_beat', {}).get('action', ''),
                     scene.get('active_motion', {}).get('action', ''),
                     scene.get('blocking_transition', {}).get('action', '')])
    for term in GRAMMAR['banned_terms']:
        require(not re.search(r'(?i)(?<!\w)' + re.escape(term) + r'(?!\w)', text), 'Prohibited scene term: ' + term)
    require(not re.search(r'(?i)gandu|@(?:Image|Video|Audio)\d|https?://|real.person|celebrity|wrestler', text), 'Unsafe identity or reference override')
    require(not re.search(r'(?i)(?:look|stare|wink|speak)\w* (?:directly )?(?:at|into|to) (?:the )?(?:camera|lens|viewer)', prompt), 'Fourth-wall direction prohibited')
    selected = set(scene.get('props', []))
    locks = {**prop_locks, **scene.get('prop_locks', {})}
    require(selected <= locks.keys(), 'Unknown scene prop lock')
    for key, rule in PROPS.items():
        if any(re.search(r'(?i)(?<!\w)' + re.escape(alias) + r'(?!\w)', text) for alias in rule['aliases']):
            require(key in locks, 'Unlocked recurring food/prop: ' + key)
            selected.add(key)
    for key in selected:
        require(key in PROPS or scene.get('_omni_inline_props') is True, 'Add a reviewed geometry definition to config/prop_library.json: ' + key)
        require(isinstance(locks[key], str) and 8 <= len(locks[key]) <= 600, 'Prop needs count/state/ownership lock')
        require(not re.search(r'(?i)gandu|@image|https?://', locks[key]), 'Unsafe prop lock')
    scene['resolved_props'] = {key: {'geometry': PROPS[key]['geometry'] if key in PROPS else locks[key], 'state': locks[key]} for key in sorted(selected)}


def validate_script(manifest, names):
    m = deepcopy(manifest)
    require(m.get('schema_version') == 2, 'Studio requires schema_version: 2')
    require(re.fullmatch(r'[A-Za-z0-9_-]{1,80}', m.get('reel_id', '')), 'Invalid reel_id')
    scenes = m.get('scenes')
    (min_scenes, max_scenes), (min_seconds, max_seconds) = reel_limits(m)
    require(isinstance(scenes, list) and min_scenes <= len(scenes) <= max_scenes,
            f'Reel needs {min_scenes}–{max_scenes} scenes')
    require(number(m.get('target_duration_sec'), min_seconds, max_seconds),
            f'Reel target must be {min_seconds}–{max_seconds} seconds')
    require(m.get('mid_action_hook') is True, 'Scene 1 requires mid_action_hook')
    require(isinstance(m.get('prop_locks', {}), dict), 'prop_locks must be an object')
    require(type(m.get('watermark', True)) is bool, 'watermark must be boolean')
    m.setdefault('lighting_lock',DEFAULT_LIGHTING)
    require(isinstance(m['lighting_lock'],str) and 20 <= len(m['lighting_lock']) <= 600, 'Invalid reel lighting_lock')
    require(type(m.get('cinema_finish',True)) is bool, 'cinema_finish must be boolean')
    if 'cinema_texture' in m:
        require(type(m['cinema_texture']) is bool, 'cinema_texture must be boolean')
        require('cinema_finish' not in m or m['cinema_finish'] == m['cinema_texture'], 'Conflicting cinema texture settings')
        m['cinema_finish'] = m['cinema_texture']
    require(not m.get('captions',False), 'Burned captions are disabled; use platform captions outside the face band')
    hook=m.get('hook_stinger_sfx')
    require(hook is None or isinstance(hook,dict), 'hook_stinger_sfx must be an explicit SFX object')
    warnings, axis, previous = [], {}, None
    seen_ids = set()
    for i, s in enumerate(scenes):
        s['_extended_reel'] = m.get('extended_reel', False)
        sid = s.get('scene_id')
        require(type(sid) is int and sid == i+1 and sid not in seen_ids, 'Sequential scene_id required')
        seen_ids.add(sid)
        kind = s.get('archetype', s.get('kind'))
        require(kind in GRAMMAR['archetypes'], 'Unknown scene archetype')
        s['archetype'] = kind
        default = GRAMMAR['archetypes'][kind]
        s.setdefault('target_duration_sec', default['target_duration_sec'])
        s.setdefault('shot_type', default['shot_type'])
        s.setdefault('action_type', kind if kind in ('reaction','chase','slapstick') else 'dialogue')
        s.setdefault('emotion', 'normal')
        require(s.get('lighting_lock',m['lighting_lock']) == m['lighting_lock'], 'Per-scene lighting cannot override the reel lock')
        s['lighting_lock']=m['lighting_lock']
        assert_visual_only(s['lighting_lock'],s)
        s.setdefault('lipsync_mode', 'v3' if s.get('speaker') else 'off')
        s.setdefault('continuity_from_prev', s.get('chain_from_prev_last_frame', False))
        require(isinstance(s.get('characters'),list) and all(isinstance(x,str) for x in s['characters']),'characters must be a filename/slug list')
        s['cast'] = [x.removesuffix('.png') for x in s['characters']]
        if 'cast_order' in s:
            require(s['cast_order'] == s['cast'], 'cast_order must match reference order')
        require(1 <= len(s['cast']) <= 4 and len(s['cast']) == len(set(s['cast'])), 'Use 1–4 distinct characters')
        require(set(s['cast']) <= names.keys(), 'Unknown character')
        s['public_names'] = {key: names[key] for key in s['cast']}
        require(s.get('allow_fourth_wall') is False, 'allow_fourth_wall must be false')
        crop = s.get('background_crop_mode')
        s['background_crop_mode'] = {'A':'crop_a','B':'crop_b'}.get(crop, crop)
        require(s['background_crop_mode'] == ('crop_a' if i % 2 == 0 else 'crop_b'), 'Strict crop_a / crop_b alternation required')
        require(isinstance(s.get('screen_positions'), dict), 'Explicit screen_positions required')
        require(s.get('speaker') is None or isinstance(s['speaker'], str) and s['speaker'] in s['cast'], 'Exactly one visible speaker or null')
        require(not s.get('offscreen_voice'), 'Use a separate single-speaker v2 cut for offscreen narration; v1 narration remains supported by legacy CLI')
        require(s['lipsync_mode'] in ('v3','v2_pro','off'), 'Unknown lipsync_mode')
        if not s.get('speaker'):
            require(not s.get('dialogue') and not s.get('tts_text') and s['lipsync_mode'] == 'off', 'Silent scene cannot contain speech or lip-sync')
            minimum=2.0 if s['action_type'] in ('chase','run') else 2.2
            require(number(s['target_duration_sec'], minimum, 4.0), 'Silent scene target outside allowed action duration')
        else:
            require(isinstance(s.get('dialogue'), str) and s['dialogue'].strip(), 'Speaking scene needs dialogue')
            line = s.get('tts_text', '')
            require(isinstance(line, str) and bool(re.search(r'[\u0900-\u097f]', line)), 'Mandatory Devanagari tts_text missing')
            s['tts_text'] = phonetic_text(line)
            require(not re.search(r'[A-Za-z]', s['tts_text']), 'Unmapped Latin words in Devanagari tts_text')
            count = len(s['tts_text'].split())
            require(count <= GRAMMAR['maximum_words'], 'Bloated monologue: split above 18 words')
            if not 6 <= count <= 14:
                warnings.append(f'Scene {sid}: recommended 6–14 words, found {count}')
            regional = sum(len(re.findall(r'(?<!\w)' + re.escape(x) + r'(?!\w)', s['tts_text'], re.I)) for x in GRAMMAR['regional_words'])
            require(regional <= 2, 'Use at most two regional flavor words per line')
            if not regional:
                warnings.append(f'Scene {sid}: review Hindi-base line for 1–2 regional flavor words')
            require(number(s['target_duration_sec'], 2.2, 8), 'Speaking estimate out of range')
        if 'end_tail_sec' in s:
            require(number(s['end_tail_sec'], .1, 2), 'Invalid end_tail_sec')
        require(type(s['continuity_from_prev']) is bool and (i > 0 or not s['continuity_from_prev']), 'Invalid continuity bridge')
        if s['continuity_from_prev']:
            require(s.get('location_id', s.get('background')) == previous.get('location_id', previous.get('background')), 'Continuity bridge needs same location')
            require(s['cast'] == previous['cast'], 'Reset continuity when visible cast changes')
        for field in ('j_cut_sec', 'l_cut_sec'):
            require(number(s.get(field, 0), 0, .45), 'J/L cut must be 0–0.45 seconds')
        if s.get('speaker'):
            require(s.get('j_cut_sec',0) == s.get('l_cut_sec',0) == 0, 'Lip-sync/speaking picture boundaries cannot shift')
        if 'active_motion' in s:
            active_prop_motion(s)
        fx = s.get('camera_fx', [])
        if isinstance(fx, dict): fx = [fx]
        if s.get('transition'):
            require(s['transition'] == 'whip_cut', 'Unknown transition')
            fx = [*fx, {'type': 'whip_cut'}]
        require(isinstance(fx, list), 'camera_fx must be object/list')
        for cue in fx:
            require(isinstance(cue, dict) and cue.get('type') in ('dramatic_zoom','punch_in','impact_shake','whip_cut'), 'Unknown camera FX')
            require(number(cue.get('at_sec',0), 0, 15), 'Invalid FX time')
            if cue['type'] == 'impact_shake':
                require((s['action_type'] == 'slapstick' or active_prop_motion(s))
                        and s.get('visual_beat',{}).get('at_sec') == cue.get('at_sec'), 'Shake must match the declared contact')
        s['camera_fx'] = fx
        validate_retention(s,s['target_duration_sec'],warnings)
        face_hygiene(s)
        events = list(s.get('sfx_events', []))
        if i == 0 and hook:
            require('at_sec' not in hook or hook['at_sec'] == 0, 'Hook stinger must start at 0.0s')
            events.append({**hook,'at_sec':0.0,'hook_stinger':True})
        if s.get('sfx_prompt'):
            events.insert(0, {'at_sec':s.get('sfx_timing','post_dialogue'), 'sfx_prompt':s['sfx_prompt'], 'duration_sec':.5})
        drop = s.get('bgm_freeze_drop')
        if drop:
            require(kind == 'twist' and isinstance(drop,dict) and drop.get('sfx_prompt'), 'Freeze-drop needs twist plus explicit scratch/whoosh')
            require(number(drop.get('at_sec'),0,15), 'Freeze-drop requires a numeric timestamp')
            matching = next((cue for cue in events if cue.get('at_sec') == drop['at_sec']
                             and cue.get('sfx_prompt') == drop['sfx_prompt']), None)
            if matching is not None:
                matching['freeze_drop'] = True
            else:
                events.append({'at_sec':drop['at_sec'],'sfx_prompt':drop['sfx_prompt'],'duration_sec':.5,'freeze_drop':True})
        physical_reaction = (s['_extended_reel'] and s['action_type'] == 'slapstick'
                             and s.get('slapstick_mode') == 'solo_prop' and s.get('visual_beat'))
        require(kind != 'reaction' or not events or physical_reaction, 'No phantom SFX on quiet reaction shots')
        for cue in events:
            require(isinstance(cue,dict) and isinstance(cue.get('sfx_prompt'),str) and 5 <= len(cue['sfx_prompt']) <= 450, 'Invalid SFX prompt')
            require(cue.get('at_sec') == 'post_dialogue' and s.get('speaker') or number(cue.get('at_sec'),0,15), 'Invalid SFX timestamp')
            require(number(cue.get('duration_sec',.5),.5,3), 'SFX length must be 0.5–3 seconds')
            if kind == 'reaction' and physical_reaction:
                require(cue.get('at_sec') == s['visual_beat']['at_sec'], 'Prop reaction SFX must match visible contact')
        s['resolved_sfx'] = events
        validate_camera(s, previous, axis)
        validate_motion(s, previous)
        if s['action_type']=='slapstick':
            require(number(s.get('visual_beat',{}).get('at_sec'),.1,s['target_duration_sec']-.2),'Slapstick needs declared in-range contact timestamp')
        lint_prompt(s, m.get('prop_locks', {}))
        previous = s
    require(scenes[0]['archetype'] == 'hook' and scenes[0].get('mid_action_hook') is True and scenes[0].get('speaker'), 'First scene needs visual+verbal mid-action hook')
    require(number(scenes[0].get('hook_at_sec',0),0,2), 'Hook must land in 0–2 seconds')
    require(any(s.get('story_beat') == 'escalation' for s in scenes[1:-1]), 'Missing escalation beat')
    require(any(s['archetype'] == 'twist' for s in scenes[1:-1]), 'Missing comedic twist')
    chase_tag = (m.get('extended_reel') and scenes[-1]['archetype'] == 'chase'
                 and scenes[-1]['action_type'] == 'chase' and scenes[-1].get('speaker') is None
                 and scenes[-2]['archetype'] == 'punchline' and scenes[-2].get('speaker'))
    require((scenes[-1]['archetype'] == 'punchline' or chase_tag) and scenes[-1].get('loop_to_scene') == 1,
            'End with sharp payoff and loop_to_scene: 1')
    require(min_seconds <= sum(s['target_duration_sec'] for s in scenes) <= max_seconds,
            f'Scene target totals must be {min_seconds}–{max_seconds} seconds')
    for left, right in zip(scenes,scenes[1:]):
        require(not (left.get('l_cut_sec',0) and right.get('j_cut_sec',0)), 'One split-cut instruction per boundary')
        if left.get('speaker') or right.get('speaker'):
            require(not left.get('l_cut_sec',0) and not right.get('j_cut_sec',0), 'J/L cut cannot cross visible speech')
        if left.get('l_cut_sec',0) or right.get('j_cut_sec',0):
            require(left['action_type'] in ('reaction','slapstick') and right['action_type'] in ('reaction','slapstick'), 'Split cuts only on silent reaction/slapstick boundaries')
    require(not scenes[0].get('j_cut_sec',0) and not scenes[-1].get('l_cut_sec',0), 'No split cut outside reel')
    return m, warnings

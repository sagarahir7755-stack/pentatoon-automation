"""Camera vocabulary and screen-axis validation."""
from core.studio_common import require

SHOTS = {
    'establishing_wide': 'Establishing wide: full living environment and grounded full-body characters, clear boot contact shadows.',
    'medium_two_shot': 'Crisp medium two-shot: waist-up comedic interplay with readable hands; widen to show grounded boots during physical contact.',
    'over_the_shoulder': 'Over-the-shoulder depth: speaker face sharp, silent listener shoulder in foreground and listener mouth hidden.',
    'tight_closeup_reaction': 'Tight chest-up reaction: expressive eyes, brows and subtle sweat, soft background bokeh, no distorted face.',
    'low_angle_hero': 'Modest low-angle hero frame: proud comic posture, normal adult proportions, retain full costume and reference scale.',
    'side_profile_track': 'Pure 90-degree side-profile lateral tracking, camera travels alongside subjects, never crosses their action axis.'
}

LENSES = {
    'establishing_wide': '35mm cinema lens, deep crisp village environment focus',
    'medium_two_shot': '50mm cinema lens, balanced cinematic depth of field',
    'over_the_shoulder': '50mm cinema lens, balanced cinematic depth of field',
    'tight_closeup_reaction': '85mm cinema portrait lens, creamy shallow depth-of-field bokeh separating characters cleanly from background',
    'low_angle_hero': '85mm cinema portrait lens, creamy shallow depth-of-field bokeh separating characters cleanly from background',
    'side_profile_track': '35mm lateral tracking lens, crisp subject focus with smooth horizontal background motion blur',
}
SAFE_ZONE = {'face_top': .22, 'face_bottom': .55, 'ui_bottom': .78, 'ui_right': .85,
             'prop_left': .12, 'prop_right': .80, 'prop_top': .35, 'prop_bottom': .76}
SAFE_FRAMING = (
    'Vertical 9:16 mobile safe-zone composition: all faces and eyes stay inside the upper-middle '
    '22%–55% vertical band and left of the right 15% UI rail, even during camera moves. '
    'Keep key comedy props inside the central safe zone, x=12%–80%, y=35%–76%. '
    'Faces and key props must clear the bottom 22% caption UI and right 15% Like/Share buttons. '
    'Leave the top-left corner clear for the optional small studio logo; do not generate a logo.'
)


def validate_camera(scene, previous=None, axis=None):
    require(scene['shot_type'] in SHOTS, 'Unknown shot_type')
    sides = scene['screen_positions']
    cast = scene['cast']
    require(set(sides) == set(cast) and len(set(sides.values())) == len(cast), 'Screen slots must bind each visible character once')
    allowed = {'LEFT', 'CENTER', 'RIGHT', 'FAR_LEFT', 'MID_LEFT', 'MID_RIGHT', 'FAR_RIGHT'}
    require(set(sides.values()) <= allowed, 'Unknown screen position')
    if 'cast_order' in scene:
        ranks = {'FAR_LEFT': 0, 'LEFT': 1, 'MID_LEFT': 2, 'CENTER': 3, 'MID_RIGHT': 4, 'RIGHT': 5, 'FAR_RIGHT': 6}
        require(scene['cast_order'] == sorted(cast, key=lambda k: ranks[sides[k]]), 'Cast must be bound Left to Right')
    if axis is not None:
        transition = scene.get('blocking_transition')
        if transition:
            changed = {k: axis[k] for k in cast if k in axis and axis[k] != sides[k]}
            require(scene.get('_extended_reel') is True and previous and not scene.get('continuity_from_prev')
                    and (set(cast) != set(previous['cast']) or previous.get('transition') == 'whip_cut')
                    and isinstance(transition, dict) and changed
                    and transition.get('from_positions') == changed
                    and transition.get('to_positions') == {k: sides[k] for k in changed}
                    and transition.get('camera_side') == 'same_side'
                    and isinstance(transition.get('action'), str) and len(transition['action'].split()) >= 15,
                    'Reblocking requires explicit prior/new slots and same-side staging across a cut')
            from core.script_validator import assert_visual_only
            assert_visual_only(transition['action'], scene)
            axis.update(transition['to_positions'])
        for key, side in sides.items():
            if scene.get('_extended_reel') is True and len(cast) == 1 and side == 'CENTER':
                continue  # A single-person crop has no left/right partner axis.
            require(axis.setdefault(key, side) == side, '180-degree screen-axis reversal: ' + key)
    if previous and not (scene.get('_v231') and scene.get('continuity_from_prev')):
        require(scene['background_crop_mode'] != previous['background_crop_mode'], 'Alternate crop_a / crop_b')
    require(scene['background_crop_mode'] in ('crop_a', 'crop_b'), 'Invalid background crop')
    if len(cast) > 2:
        chase = (scene.get('_extended_reel') is True and len(cast) == 3
                 and scene['action_type'] == 'chase' and not scene.get('speaker')
                 and scene['shot_type'] == 'side_profile_track'
                 and scene.get('chase_mode') == 'two_pursuers')
        require(scene['action_type'] in ('dialogue', 'reaction') or chase, 'GROUP_3_4 is dialogue/reaction only outside explicit three-character chase')
    return SHOTS[scene['shot_type']]


def camera_direction(scene):
    slots = '; '.join(f'{scene["public_names"][k]} stays {v}' for k,v in scene['screen_positions'].items())
    text = SHOTS[scene['shot_type']] + ' ' + LENSES[scene['shot_type']] + '. ' + SAFE_FRAMING
    text += ' Keep the 180-degree axis. ' + slots + '. '
    if scene.get('blocking_transition'):
        text += 'EXPLICIT BLOCKING CHANGE BEFORE THIS CUT, camera remains on the same side: ' + scene['blocking_transition']['action'] + '. No identity swap or teleport inside the shot. '
    if scene.get('_v231') and scene.get('continuity_from_prev'):
        text += 'Match the retained composition first. Preserve the camera side throughout. '
    else:
        text += ('Crop A: wider road framing. ' if scene['background_crop_mode'] == 'crop_a' else 'Crop B: tighter tree-side framing. ')
    if len(scene['cast']) > 2:
        text += 'GROUP_3_4: staggered 9:16, no overlap, max-1 active speaker; equal adult crown-to-boot scale on the same dirt baseline. '
    if scene.get('speaker'):
        text += 'Only the designated speaker will receive lip-sync in post. Every silent listener keeps mouth firmly closed and reacts physically. '
    return text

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


def validate_camera(scene, previous=None, axis=None):
    require(scene['shot_type'] in SHOTS, 'Unknown shot_type')
    sides = scene['screen_positions']
    cast = scene['cast']
    require(set(sides) == set(cast) and len(set(sides.values())) == len(cast), 'Screen slots must bind each visible character once')
    allowed = {'LEFT', 'CENTER', 'RIGHT', 'FAR_LEFT', 'MID_LEFT', 'MID_RIGHT', 'FAR_RIGHT'}
    require(set(sides.values()) <= allowed, 'Unknown screen position')
    if axis is not None:
        for key, side in sides.items():
            require(axis.setdefault(key, side) == side, '180-degree screen-axis reversal: ' + key)
    if previous:
        require(scene['background_crop_mode'] != previous['background_crop_mode'], 'Alternate crop_a / crop_b')
    require(scene['background_crop_mode'] in ('crop_a', 'crop_b'), 'Invalid background crop')
    if len(cast) > 2:
        require(scene['action_type'] in ('dialogue', 'reaction'), 'GROUP_3_4 is dialogue/reaction only')
    return SHOTS[scene['shot_type']]


def camera_direction(scene):
    slots = '; '.join(f'{scene["public_names"][k]} stays {v}' for k,v in scene['screen_positions'].items())
    text = SHOTS[scene['shot_type']] + ' Keep the 180-degree axis. ' + slots + '. '
    text += ('Crop A: wider road framing. ' if scene['background_crop_mode'] == 'crop_a' else 'Crop B: tighter tree-side framing. ')
    if len(scene['cast']) > 2:
        text += 'GROUP_3_4: staggered 9:16, no overlap, max-1 active speaker; equal adult crown-to-boot scale on the same dirt baseline. '
    if scene.get('speaker'):
        text += 'Only the designated speaker moves lips. Every silent listener keeps mouth firmly closed and reacts physically. '
    return text

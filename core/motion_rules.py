"""Action-specific acting, travel and cartoon physics."""
from core.studio_common import require

ACTIONS = {'walk', 'run', 'chase', 'slapstick', 'dialogue', 'reaction'}


def speed_for(scene):
    action = scene['action_type']
    if action in ('run', 'chase'):
        return 1.20
    if not scene.get('speaker') and action == 'slapstick':
        return float(scene.get('speed', 1.15))
    return 1.05


def validate_motion(scene, previous=None):
    action = scene['action_type']
    require(action in ACTIONS, 'Unknown action_type')
    if action in ('run', 'chase'):
        require(scene['shot_type'] == 'side_profile_track', 'Running requires side_profile_track')
        require(not previous or previous['action_type'] not in ('run', 'chase'), 'Consecutive chase/run clips prohibited')
        require(not scene.get('speaker'), 'Chase/run must be silent')
        require(2.0 <= scene.get('target_duration_sec', 3.0) <= 3.2, 'Use short 2.0–3.2s chase/run bursts')
        if action == 'chase':
            group = scene.get('_extended_reel') is True and scene.get('chase_mode') == 'two_pursuers'
            if group:
                require(len(scene['cast']) == 3 and scene.get('runner') in scene['cast']
                        and isinstance(scene.get('pursuers'), list) and len(set(scene['pursuers'])) == 2
                        and set(scene['pursuers']) == set(scene['cast']) - {scene['runner']},
                        'Three-character chase needs exactly two distinct pursuers and one runner')
                edge = 'RIGHT' if scene.get('travel_direction') == 'left_to_right' else 'LEFT'
                require(scene['screen_positions'][scene['runner']] == edge, 'Runner must lead the lateral chase')
            else:
                require(len(scene['cast']) == 2 and scene.get('runner') in scene['cast'], 'Chase needs two characters and a runner')
    if action in ('walk', 'run', 'chase'):
        require(scene.get('travel_direction') in ('left_to_right', 'right_to_left', 'toward', 'away'), 'Travel direction required')
        if action in ('run', 'chase'):
            require(scene['travel_direction'] in ('left_to_right', 'right_to_left'), 'Run must travel laterally')
    if action == 'slapstick':
        solo = scene.get('_extended_reel') is True and scene.get('slapstick_mode') == 'solo_prop'
        if solo:
            require(len(scene['cast']) == 1 and scene.get('actor') == scene['cast'][0]
                    and scene['shot_type'] == 'establishing_wide'
                    and scene.get('contact_prop') in scene.get('props', [])
                    and scene.get('visual_beat'), 'Solo prop gag needs one actor and a visible locked-prop contact')
        else:
            require(len(scene['cast']) == 2 and scene.get('actor') in scene['cast'], 'Slapstick needs crisp two-shot and explicit actor')
    if 'speed' in scene:
        expected = speed_for(scene)
        require(scene['speed'] == expected and (1.15 <= expected <= 1.20 if action == 'slapstick' and not scene.get('speaker') else True), 'Invalid lockstep speed')


def motion_direction(scene):
    action = scene['action_type']
    if action == 'walk':
        return ('From 0.0s cross-frame ' + scene['travel_direction'] + ' travel or declared depth travel, visible displacement, real background parallax, swinging arms, alternating grounded footsteps with tiny dust puffs. ZERO static treadmill walks, sliding or teleporting.')
    if action in ('chase', 'run'):
        runner = scene['public_names'].get(scene.get('runner'), 'runner')
        return (f'At 0.0s already at full speed mid-stride, {runner} travels {scene["travel_direction"]}. '
                'Pure 90-degree side-profile lateral tracking, heavy horizontal background motion blur, sharp faces, real displacement and grounded push-off. '
                'Prefer crisp waist-up / three-quarter dynamic tracking in short 2.0–3.2s kinetic bursts; '
                'consistent anatomy, natural weight distribution, grounded footsteps, dynamic cloth swing, no tangled or crossing legs. '
                'Furious scowling pursuer and terrified panicked runner, ZERO smiling, zero warm-up frames, no static running. Tiny footfall dust; natural cloth and hair motion.')
    if action == 'slapstick':
        if scene.get('slapstick_mode') == 'solo_prop':
            return ('One-character prop gag: keep the actor, glued shoes and ground contact readable in the same wide frame. '
                    'One playful effort and immediate recoil; firmly grounded props, no extra person or limbs, no teleporting.')
        return ('Crisp two-shot: one playful staged cartoon contact, clear weight transfer and immediate readable recoil, grounded recovery. '
                'Expressive squash-and-stretch facial reaction while identity stays fixed. No air-clapping, extra contacts or disembodied limbs. Keep both actors and contact point visible.')
    if scene.get('active_motion'):
        return 'CONTINUOUS ACTIVE PROP REVEAL throughout speech and the protected tail: ' + scene['active_motion']['action']
    return 'Natural hand gestures, expressive eyes and eyebrows, continuous subtle breathing, blinks and head micro-motion; no rigid mannequin pose or frozen smile after dialogue.'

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
            require(len(scene['cast']) == 2 and scene.get('runner') in scene['cast'], 'Chase needs two characters and a runner')
    if action in ('walk', 'run', 'chase'):
        require(scene.get('travel_direction') in ('left_to_right', 'right_to_left', 'toward', 'away'), 'Travel direction required')
        if action in ('run', 'chase'):
            require(scene['travel_direction'] in ('left_to_right', 'right_to_left'), 'Run must travel laterally')
    if action == 'slapstick':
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
        return ('Crisp two-shot: one playful staged cartoon contact, clear weight transfer and immediate readable recoil, grounded recovery. '
                'Expressive squash-and-stretch facial reaction while identity stays fixed. No air-clapping, extra contacts or disembodied limbs. Keep both actors and contact point visible.')
    return 'Natural hand gestures, expressive eyes and eyebrows, continuous subtle breathing, blinks and head micro-motion; no rigid mannequin pose or frozen smile after dialogue.'

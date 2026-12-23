"""Deterministic ordered reference binding; shared by cache, plan and actual POST."""
from core.studio_common import require
from core.camera_director import camera_direction
from core.motion_rules import motion_direction

WORLD_LOCK = (
    'Unified semi-stylized Pixar-inspired cinematic 3D with normal adult head-to-body proportions; '
    '1:1 consistent adult scale between shots, preserve natural relative heights, never shrink heads or bodies. '
    'Preserve exact faces, skin, tattoos, complete costumes, masks, patterns and accessories; no morphing or role swaps. '
    'Living gently swaying trees and foliage, warm light and natural shadows, never frozen painted wallpaper. '
    'Boots and feet firmly planted on one flat dirt plane with contact shadows and tiny footfall dust. '
    'allow_fourth_wall: false. Look at the scene partner or declared off-screen target, never the lens. '
    'No floating stickers, sparks, stars, smoke clouds, invented text or logos. '
    'Continuous natural breathing, blinking and expressive motion; zero creepy frozen smiles after speech.'
)


def compile_seedance_prompt(scene, image_urls, references, timing=None):
    require(1 <= len(image_urls) == len(references) <= 9, 'Reference slot count mismatch')
    require([r['url'] for r in references] == list(image_urls), 'Reference descriptors must match EXACT image_urls payload order')
    bound = []
    slots = []
    for i, ref in enumerate(references, 1):
        role = ref['role']
        if role == 'background':
            label = 'background environment, no additional cast'
        elif role == 'continuity':
            label = 'previous clean continuity frame: pose/prop/lighting guide only, never extra characters'
        else:
            require(role == 'character' and ref['slug'] in scene['cast'], 'Invalid character reference')
            key = ref['slug']; bound.append(key)
            label = f'{scene["screen_positions"][key]} character {scene["public_names"][key]}; locked identity: {ref["identity"]}'
        slots.append(f'Reference {i} = @Image{i} = {label}.')
    require(bound == scene['cast'] and sum(r['role']=='background' for r in references) == 1, 'Missing, reordered or duplicate character/background references')
    parts = ['REFERENCE SLOT BINDING (exact submitted image_urls order):', *slots,
             f'EXACTLY {len(bound)} 3D cartoon characters in frame; ZERO extra people, ZERO bystanders, ZERO police/guards/crowds, ZERO extra disembodied hands.',
             WORLD_LOCK, camera_direction(scene), motion_direction(scene), scene['visual_prompt']]
    for prop, lock in scene.get('resolved_props',{}).items():
        parts.append(f'PROP GEOMETRY LOCK {prop}: {lock["geometry"]}. INVENTORY/OWNERSHIP: {lock["state"]}. Only explicitly scripted state changes allowed.')
    if scene.get('visual_beat'):
        beat=scene['visual_beat']
        parts.append(f'At exactly {beat["at_sec"]:.3f}s: {beat["action"]}. Match the contact and immediate reaction to this timestamp.')
    if scene.get('mid_action_hook'):
        parts.append('Frame one is already mid-action. Instant visual plus verbal hook within 0–2 seconds, zero standing exposition.')
    if scene.get('speaker'):
        name = scene['public_names'][scene['speaker']]
        parts.append(f'{name} alone speaks exactly once: {scene["dialogue"]}. All listeners mouths closed. A matched 0.15s natural opening breath, then immediate clear first syllable; no ad-libs.')
        if scene['lipsync_mode'] != 'off' and len(bound) > 1:
            parts.append('Isolate the speaker face; angle listener faces away with mouths hidden. Keep mouth unobstructed and keep gestures below the chin.')
        if timing:
            parts.append(f'Finish the line by {timing.speech_end_sec:.3f}s and continue active silent expression until the edit at {timing.native_trim_sec:.3f}s.')
    else:
        parts.append('Silent beat: mouths closed, no generated speech or sound.')
    prompt = ' '.join(parts)
    require('gandu' not in prompt.casefold(), 'Restricted internal name leaked into prompt')
    return prompt

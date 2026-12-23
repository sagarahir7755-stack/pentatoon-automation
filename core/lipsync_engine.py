"""Audio-locked timing and post-lipsync hard trim, before editorial pacing."""
from dataclasses import dataclass
import math
from core.studio_common import FPS, HZ, require, number, ff, probe
from core.motion_rules import speed_for

SYNCS = {'v3':'fal-ai/sync-lipsync/v3','v2_pro':'fal-ai/sync-lipsync/v2/pro'}
OPENING_LEAD = .15


def face_hygiene(scene):
    """Shared prompt and request gate: never send a profile-only talking face."""
    if not scene.get('speaker') or scene.get('lipsync_mode', 'v3') == 'off':
        return ''
    require(scene.get('shot_type') != 'side_profile_track', 'Lip-sync speaker cannot use pure 90-degree side profile')
    require(scene['speaker'] in scene['cast'], 'Lip-sync speaker must be visible')
    name = scene.get('public_names', {}).get(scene['speaker'], 'Designated speaker')
    return (f'PRE-LIPSYNC FACE HYGIENE: {name} face clearly visible at a clean 3/4 front angle, '
            'NEVER pure 90-degree side profile; mouth NEVER blocked by hands, props, hair or another face. '
            'Natural relaxed expressive posture, subtle brow/eye/chest breathing motion, neutral relaxed lips '
            'ready for later lip-sync; no exaggerated open-cavern mouth or generated talking articulation. '
            'ALL non-speaking characters keep mouths firmly closed and faces angled away, reacting with eyes, brows and body only. '
            'Keep hand gestures below the chin and isolate the designated face for the lip-sync pass.')

@dataclass(frozen=True)
class ClipTiming:
    active_speech_sec: float
    speech_end_sec: float
    end_tail_sec: float
    native_trim_sec: float
    provider_duration: int
    speed: float
    frames: int

    @property
    def final_clip_sec(self):
        """Exact native audio-locked hard trim, before 1.05/1.20x pacing."""
        return self.native_trim_sec

    @property
    def rendered_sec(self):
        return self.frames / FPS

    @property
    def samples(self):
        return self.frames * HZ // FPS


def end_tail(scene):
    if scene.get('singing'):
        return max(1.5, float(scene.get('end_tail_sec',1.5)))
    post_sfx = any(c.get('at_sec') == 'post_dialogue' for c in scene.get('resolved_sfx',[]))
    default = 1.15 if post_sfx else .50 if scene.get('archetype') in ('twist','punchline') or scene.get('emotion') == 'shocked' else .30
    return float(scene.get('end_tail_sec', default))


def clip_timing(scene, active_speech_sec=0.):
    require(number(active_speech_sec,0,14), 'Invalid measured speech')
    if scene.get('speaker'):
        require(active_speech_sec > 0, 'Speaking scene has empty audio')
        tail = end_tail(scene)
        speech_end = OPENING_LEAD + active_speech_sec
        trim = speech_end + tail
        needed = max(OPENING_LEAD + active_speech_sec + .85, trim)
    else:
        speech_end, tail = 0., 0.
        trim = float(scene.get('target_duration_sec',3.0))
        minimum = 2.0 if scene['action_type'] in ('chase','run') else 2.2
        require(minimum <= trim <= 4., 'Silent scene target outside allowed action duration')
        needed = trim
    provider = max(4, math.ceil(needed - 1e-9))
    require(provider <= 15, 'Split speech before Seedance: exceeds 15 seconds')
    speed = speed_for(scene)
    return ClipTiming(active_speech_sec,speech_end,tail,trim,provider,speed,math.ceil(trim/speed*FPS-1e-9))


def lipsync_payload(scene, video_url, audio_url):
    mode = scene.get('lipsync_mode','v3')
    require(mode in (*SYNCS,'off'), 'Unsupported lip-sync mode')
    if mode == 'off' or not scene.get('speaker'):
        return None
    face_hygiene(scene)
    body = {'video_url':video_url,'audio_url':audio_url,'sync_mode':'silence','enable_safety_checker':True}
    if mode == 'v3' and len(scene['cast']) > 1:
        # Script requires one isolated speaking face; v2 Pro has no options field.
        body['options'] = {'active_speaker_detection':{'auto_detect':True,'v3':True}}
    return body


def pad_lipsync_audio(speech, target, timing):
    ff('-i',speech,'-af',f'adelay=150:all=1,apad,atrim=duration={timing.provider_duration},asetpts=N/SR/TB',
       '-ar',HZ,'-ac',1,'-c:a','pcm_s16le',target)
    return target


def hard_trim(source, replacement_audio, dest, timing):
    """MUST replace provider sound and trim both streams from the same clock."""
    meta = probe(source)
    video = next(s for s in meta['streams'] if s['codec_type']=='video')
    require(float(video.get('duration',meta['format']['duration'])) + 1/FPS >= timing.native_trim_sec,
            'Provider video shorter than protected speech/tail')
    graph = (f'[0:v]trim=duration={timing.native_trim_sec:.9f},setpts=PTS-STARTPTS[v];'
             f'[1:a]atrim=duration={timing.native_trim_sec:.9f},asetpts=N/SR/TB[a]')
    ff('-i',source,'-i',replacement_audio,'-filter_complex',graph,'-map','[v]','-map','[a]',
       '-t',timing.native_trim_sec,'-c:v','libx264','-preset','veryfast','-crf',18,
       '-pix_fmt','yuv420p','-c:a','pcm_s16le','-threads',2,dest)
    return dest

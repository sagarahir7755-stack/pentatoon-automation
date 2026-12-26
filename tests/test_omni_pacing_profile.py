"""Offline editing coverage for the opt-in viral_engaging profile."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from core import omni_master as edit
from core.omni_recovery import OmniCache
from core.studio_common import FPS, HZ, ff, file_hash


def speech(**kwargs):
    scene = dict(scene_id=1, _v231=True, _viral_engaging=True, _alignment={},
                 _directed=True, seconds=7, prompt='native', references=[],
                 speaker='romanbhau', dialogue='सच?', speed_multiplier=1.1,
                 _timing=dict(speed=1.1, hold_sec=.35, speech_end_sec=5.8,
                              turns=[dict(words=1, start_sec=.15, end_sec=5.8)]))
    return dict(scene, **kwargs)


class ProfileCuts(unittest.TestCase):
    def planned(self, scene, edges=(1., 2.)):
        streams = [dict(codec_type=k, duration='7') for k in ('video', 'audio')]
        with patch.object(edit, 'probe', return_value=dict(streams=streams)), \
                patch.object(edit, '_boundaries', return_value=edges):
            return edit._cut(scene, None)

    def test_reactions_linked_starts_and_late_audio_are_preserved(self):
        scene = speech(continuity_from_prev=True, _alignment=dict(speech_end_sec=3.))
        scene['_timing']['hold_sec'] = 1.1
        cut = self.planned(scene)
        self.assertEqual(cut.start, 0.)
        self.assertGreaterEqual(cut.rendered_sec - cut.speech_end, 1.1)
        later = self.planned(scene, (1., 6.8))
        self.assertGreaterEqual(later.rendered_sec, 6.8 / 1.1 + 2/FPS)
        self.assertEqual(scene['_dead_air_guard']['status'], 'WARN')
        self.assertEqual(self.planned(speech(_v231=False, continuity_from_prev=True)).start, 0.)

    def test_cue_extents_and_continuous_sound_are_never_cut_to_the_plan(self):
        for extra, until in [
            (dict(camera_fx=[dict(type='impact_shake', at_sec=4.)]), 4./1.1 + .32),
            (dict(sfx_events=[dict(at_sec=4., duration_sec=.6)]), 4./1.1 + .6),
            (dict(bgm_freeze_drop=dict(trigger='speech_end', duration_sec=1.2)), 2./1.1 + 1.2),
            (dict(event_times={'action_peak': 5.}), 5./1.1 + .35),
            (dict(_hook_stinger_sec=3.), 3.),
            (dict(sfx_events=[dict(duration_sec=2.5)]), 2.5),
        ]:
            with self.subTest(extra=extra):
                cut = self.planned(speech(**extra), (0., 2.))
                self.assertGreaterEqual(cut.rendered_sec - cut.lead_frames / FPS, until - .001)
        uncertain = speech()
        cut = self.planned(uncertain, (0., 7.))
        self.assertGreaterEqual(cut.rendered_sec, 7./1.1 + 2/FPS)
        self.assertEqual(uncertain['_dead_air_guard']['status'], 'WARN')
        self.assertEqual(uncertain['_speech_evidence'], 'estimated_from_plan')
        silent = speech(speaker=None)
        self.assertGreaterEqual(self.planned(silent).rendered_sec, 7./1.1)
        self.assertEqual(silent['_dead_air_guard']['status'], 'N/A')

    def test_verified_silence_trim_protects_soft_ending_and_internal_pause(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'quiet.mov'
            # A late -58 dBFS syllable is quieter than the legacy threshold.
            ff('-f', 'lavfi', '-i', 'testsrc2=s=90x160:r=30:d=8', '-f', 'lavfi',
               '-i', f'sine=f=620:r={HZ}:d=8', '-af',
               "aeval='val(0)*(between(t,.7,1.2)+.01*between(t,3.7,4.1))'",
               '-c:v', 'libx264', '-threads', 2, '-c:a', 'pcm_s16le', path)
            scene = speech(seconds=8)
            cut = edit._cut(scene, path)
            self.assertAlmostEqual(cut.start, .7 - .15*1.1, delta=.01)
            self.assertAlmostEqual(cut.speech_end, (4.1-cut.start)/1.1, delta=.01)
            self.assertAlmostEqual(cut.rendered_sec - cut.speech_end, .35, delta=1/FPS)
            guard = scene['_dead_air_guard']
            self.assertGreater(guard['trim_tail_sec'], 3.)
            self.assertEqual(guard['status'], 'WARN')
            self.assertEqual(len(guard['internal_pauses_sec']), 1)

    def test_legacy_opt_in_anchors_use_the_exact_retained_frame(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = speech(_v231=False)
            second = speech(_v231=False, scene_id=2, continuity_from_prev=True)
            cache = OmniCache(Path(tmp), {})
            shots = [first, second]
            self.assertEqual(cache.plan(shots, {1, 2}, 'offline', '720p'), {1, 2})
            path = cache.raw(1)
            ff('-f', 'lavfi', '-i', 'testsrc2=s=90x160:r=30:d=7', '-f', 'lavfi',
               '-i', f'sine=f=400:r={HZ}:d=1', '-af', 'adelay=500:all=1,apad=whole_dur=7',
               '-c:v', 'libx264', '-threads', 2, '-c:a', 'aac', path)
            cache.mark(path, cache.data['scenes']['1']['generation_hash'], 'done')
            self.assertEqual(cache.plan(shots, {1, 2}, 'offline', '720p'), {2})
            cut = edit._cut(first, path)
            self.assertLess(cut.rendered_sec, 2.)
            self.assertEqual(second['_anchor']['outgoing_frame'], cut.frames - 1)
            self.assertEqual(second['_anchor']['sha256'], file_hash(path.with_name('last.png')))

    def test_stable_adjacent_tension_and_shaped_music_drop(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            quiet = work / 'quiet.wav'
            ff('-f', 'lavfi', '-i', f'anullsrc=r={HZ}:cl=stereo:d=2', quiet)
            scenes = [{'bgm_mood': 'tense'}, {'bgm_mood': 'tense'},
                      {'bgm_mood': 'emotional_drop'}, {'bgm_mood': 'normal'},
                      {'bgm_freeze_drop': {'at_sec': .5, 'duration_sec': .8}}]

            def mix(items):
                path, _ = edit._program(dict(scenes=items, pacing_profile='viral_engaging'),
                                        [quiet]*5, [edit.Cut(0, 2*FPS, 1, 0)]*5, work)
                return np.frombuffer(ff('-i', path, '-ac', 1, '-f', 'f32le', 'pipe:1').stdout,
                                     dtype=np.float32)

            normal, shaped = mix([{}]*5), mix(scenes)

            def ratio(start, end):
                window = slice(round(start*HZ), round(end*HZ))
                return np.linalg.norm(shaped[window]) / np.linalg.norm(normal[window])

            self.assertAlmostEqual(ratio(1.99, 2.01), .625, delta=.01)
            self.assertAlmostEqual(ratio(4.1, 5.9), 10**(-12/20), places=5)
            self.assertAlmostEqual(ratio(6.01, 6.05), .625, delta=.16)
            self.assertAlmostEqual(ratio(6.1, 7.9), 1., places=5)
            self.assertEqual(ratio(8.5, 9.3), 0.)
            self.assertAlmostEqual(ratio(9.4, 9.9), 1., places=5)

"""Credential-free tests for cut correspondence, action timing and reaction holds."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import ffmpeg_master, omni_edit, omni_master as edit
from core.omni_recovery import OmniCache
from core.studio_common import FPS, HZ, StudioError, ff, file_hash, probe


def speaking(**overrides):
    scene = dict(scene_id=1, _v231=True, _directed=True, _alignment={}, seconds=3,
                 references=[], prompt='native', speaker='romanbhau', dialogue='Kya hua',
                 cast=['romanbhau'], screen_positions={'romanbhau': 'CENTER'},
                 shot_type='medium_two_shot', archetype='punchline',
                 _timing=dict(hold_sec=.9, speed=1., speech_end_sec=1.1,
                              turns=[dict(words=2, start_sec=.1, end_sec=1.1)]))
    return dict(scene, **overrides)


class EditClockTests(unittest.TestCase):
    def test_word_trigger_clocks_and_camera_target(self):
        cue = dict(type='punch_in', trigger='dialogue_word', phrase='hua',
                   target_character='romanbhau', delay_sec=.1)
        scene = speaking(camera_fx=[cue])
        cut = edit.Cut(.5, 90, 1.2, 1., 2)
        scene['_alignment'] = {'words': [dict(end=.5), dict(end=1.2)]}
        result = omni_edit.camera_cues(scene, cut)
        self.assertEqual(result[0]['frame'], 22)
        self.assertEqual(scene['_edit_cues'][0]['provenance'], 'measured_word_end')
        graph = ','.join(ffmpeg_master.camera_filters(dict(camera_fx=result, _v231=True), cut))
        self.assertIn('gte(on,22)', graph)
        self.assertNotIn('gte(on,56)', graph)
        scene['_alignment'] = {}
        self.assertEqual(omni_edit.camera_cues(scene, cut)[0]['frame'], 20)
        self.assertEqual(scene['_edit_cues'][-1]['provenance'], 'estimated_word_end')

    def test_stable_camera_prevents_automatic_zoom_and_clamps_edges(self):
        self.assertEqual(edit._camera(speaking(camera_fx=[], stable_camera=True), 8), [])
        scene = speaking(camera_fx=[{'type': 'impact_shake', 'at_sec': .3},
                                    {'type': 'impact_shake', 'at_sec': .4},
                                    {'type': 'whip_cut', 'at_sec': 2.9}])
        cues = omni_edit.camera_cues(scene, edit.Cut(.6, 60, 1, 1))
        self.assertEqual([x['frame'] for x in cues], [0, 59])
        self.assertIn('Overlapping impact shake suppressed', scene['_edit_warnings'])
        self.assertIn('whip_cut cue outside retained shot', scene['_edit_warnings'])

    def test_actual_speech_end_preserves_later_footsteps_and_drives_music(self):
        streams = [dict(codec_type=t, duration='3') for t in ('audio', 'video')]
        scene = speaking(_alignment={'speech_start_sec': .5, 'speech_end_sec': 1.4},
                         bgm_freeze_drop={'trigger': 'speech_end', 'duration_sec': .7})
        scene['_timing']['speed'] = 1.1
        with patch.object(edit, 'probe', return_value=dict(streams=streams)), \
                patch.object(edit, '_boundaries', return_value=(.5, 2.7)):
            cut = edit._cut(scene, None)
        self.assertAlmostEqual(cut.speech_end, 1.25 / 1.1)
        self.assertGreaterEqual(cut.rendered_sec, (2.7 - .15) / 1.1)
        self.assertAlmostEqual(edit._drop(scene, cut.rendered_sec, cut=cut)[0], cut.speech_end)
        self.assertAlmostEqual(omni_edit.event_time(scene, cut, {'at_sec': 1.7}, 'sfx'), 1.55 / 1.1)

    def test_insufficient_real_hold_is_not_padded_to_hide_shortage(self):
        streams = [dict(codec_type=t, duration='3') for t in ('audio', 'video')]
        scene = speaking(_alignment={'speech_start_sec': .5, 'speech_end_sec': 2.99})
        with patch.object(edit, 'probe', return_value=dict(streams=streams)), \
                patch.object(edit, '_boundaries', return_value=(.5, 3.)):
            cut = edit._cut(scene, None)
        self.assertAlmostEqual(cut.source_to_render(3.) - cut.speech_end, .01)
        self.assertLess(cut.rendered_sec - cut.speech_end, .12)


class RetainedFrameTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_anchor_is_last_retained_clean_frame_and_hash_tracks_cut(self):
        from PIL import Image
        first = speaking()
        second = speaking(scene_id=2, continuity_from_prev=True)
        shots = [first, second]
        cache = OmniCache(self.root, {})
        self.assertEqual(cache.plan(shots, {1, 2}, 'offline', '720p'), {1, 2})
        path = cache.raw(1)
        # A red scene turns blue at 2.2s, beyond the intended retained interval.
        ff('-f', 'lavfi', '-i', 'color=red:s=90x160:r=30:d=3', '-f', 'lavfi', '-i',
           f'sine=f=400:r={HZ}:d=0.5', '-af', 'adelay=600:all=1,apad=whole_dur=3',
           '-vf', "drawbox=color=blue:t=fill:enable='gte(t,2.2)'",
           '-c:v', 'libx264', '-threads', 2, '-c:a', 'aac', path)
        cache.mark(path, cache.data['scenes']['1']['generation_hash'], 'done')
        self.assertEqual(cache.plan(shots, {1, 2}, 'offline', '720p'), {2})
        refs, key = cache.inputs(second, 'offline', '720p', path)
        self.assertEqual(file_hash(refs[-1]), second['_anchor']['sha256'])
        self.assertEqual(second['_anchor']['outgoing_frame'], edit._cut(first, path).frames - 1)
        self.assertGreater(edit._cut(first, path).start, .1)
        self.assertEqual(edit._cut(second, path).start, 0.)
        with Image.open(refs[-1]) as image:
            self.assertGreater(image.getpixel((1, 1))[0], 200)
        first['camera_fx'] = [{'type': 'punch_in', 'at_sec': 1.}]
        self.assertEqual(cache.inputs(second, 'offline', '720p', path)[1], key)
        first['_timing']['hold_sec'] = 1.2
        self.assertNotEqual(cache.inputs(second, 'offline', '720p', path)[1], key)
        with Image.open(refs[-1]) as image:
            self.assertGreater(image.getpixel((1, 1))[2], 200)

    def test_regeneration_requires_explicit_linked_successor(self):
        shots = [speaking(), speaking(scene_id=2, continuity_from_prev=True)]
        cache = OmniCache(self.root, {}, regenerate={1})
        cache.mark(cache.raw(2), 'previous', 'failed')
        with self.assertRaisesRegex(StudioError, 'linked successor'):
            cache.plan(shots, {1, 2}, 'offline', '720p')

    def test_ring_survives_after_line_in_real_audio_mix(self):
        import numpy as np
        quiet, ring = self.root / 'quiet.wav', self.root / 'ring.wav'
        ff('-f', 'lavfi', '-i', f'anullsrc=r={HZ}:cl=stereo:d=2', quiet)
        ff('-f', 'lavfi', '-i', f'sine=f=750:r={HZ}:d=0.8', ring)
        scene = speaking(sfx_events=[{'file': 'ring.wav', 'at_sec': 'post_speech', 'duration_sec': .8}])
        cut = edit.Cut(.3, 2*FPS, 1.1, 1., 2)
        with patch.object(edit, '_audio_asset', return_value=ring), patch.object(edit, '_music', return_value=quiet):
            mix, _ = edit._program({'scenes': [scene]}, [quiet], [cut], self.root)
        samples = np.frombuffer(ff('-i', mix, '-ac', 1, '-f', 'f32le', 'pipe:1').stdout, dtype=np.float32)
        self.assertEqual(np.max(abs(samples[:HZ])), 0.)
        self.assertGreater(np.max(abs(samples[int(1.75*HZ):])), .001)
        self.assertEqual(np.max(abs(samples[int(1.81*HZ):])), 0.)

    def test_real_paced_cut_and_word_zoom_have_correct_frame_count(self):
        source = self.root / 'source.mov'
        ff('-f', 'lavfi', '-i', 'testsrc2=s=90x160:r=30:d=2', '-f', 'lavfi', '-i',
           f'sine=f=450:r={HZ}:d=0.7', '-af', 'adelay=150:all=1,apad=whole_dur=2',
           '-c:v', 'libx264', '-threads', 2, '-c:a', 'pcm_s16le', source)
        scene = speaking(camera_fx=[dict(type='punch_in', trigger='dialogue_word', phrase='hua')])
        cut = edit._cut(scene, source)
        paced = edit._pace(scene, source, cut, self.root / 'paced')
        self.assertGreaterEqual(cut.rendered_sec - cut.speech_end, .9 - .001)
        row = edit.qa_gate.inspect_clip(paced, target_lufs=-16, trailing_limit=.9+2/FPS)
        self.assertTrue(row['pass'])
        self.assertGreater(row['trailing_silence_sec'], .7)
        video = next(s for s in probe(paced)['streams'] if s['codec_type'] == 'video')
        self.assertEqual(int(video['nb_frames']), cut.frames)


class MusicDrainTests(unittest.TestCase):
    def test_music_survives_all_the_way_to_final_fade(self):
        """Exercise the split detector and independent 44.1 kHz decoder at EOF."""
        import numpy as np
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            quiet = work / 'quiet.wav'
            ff('-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo:d=3', quiet)
            manifest = {'scenes': [{}, {'speaker': 'romanbhau',
                                       'bgm_freeze_drop': {'at_sec': 1.1, 'duration_sec': .7}}]}
            cuts = [edit.Cut(0, 90, 1, 0), edit.Cut(0, 90, 1, 1.3)]
            for attempt in range(3):
                with self.subTest(attempt=attempt):
                    output, _ = edit._program(manifest, [quiet, quiet], cuts, work)
                    data = np.frombuffer(ff('-i', output, '-ac', 1, '-f', 'f32le', 'pipe:1').stdout,
                                         dtype=np.float32)
                    self.assertEqual(len(data), 6 * HZ)
                    self.assertEqual(np.max(np.abs(data[196800:230400])), 0)
                    self.assertGreater(np.max(np.abs(data[-960:-720])), .0001)

"""Offline speech-edge and sample-level music regressions for Omni."""
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from core import omni_master as edit
from core.omni_prompt import prepare
from core.studio_common import FPS, HZ, ROOT, StudioError, ff, probe, read_json


TURNS = [{'speaker': 'romanbhau', 'dialogue': 'सच?', 'pause_before_sec': .4},
         {'speaker': 'kodibhai', 'dialogue': 'हाँ!', 'pause_before_sec': .6}]


class SpeechAndMoodTests(unittest.TestCase):
    def test_turn_padding_includes_opening_pause_and_final_reply(self):
        meta = {'streams': [{'codec_type': k, 'duration': '9'} for k in ('audio', 'video')]}
        with patch.object(edit, 'probe', return_value=meta), \
                patch.object(edit, '_boundaries', return_value=(1., 7.4)):
            for scene, start in [({'dialogue_turns': TURNS}, .25),
                                 ({'speaker': 'kodibhai', 'vocal_direction': 'Tearful'}, .65)]:
                cut = edit._cut(scene, Path('offline'))
                self.assertAlmostEqual(cut.start, start)
                self.assertAlmostEqual(cut.speech_end, (7.4 - start) / 1.05)
                self.assertGreaterEqual(cut.rendered_sec * 1.05 + start, 7.9)
        with self.assertRaises(StudioError):
            edit.validate_master({'scenes': [{'dialogue_turns': TURNS, 'end_tail_sec': .05}]})

    def test_freeze_is_resolved_before_mastering_and_invalid_moods_fail(self):
        manifest = read_json(ROOT / 'reels/omni_smoke.json')
        manifest['scenes'][0]['bgm_freeze_drop'] = True
        prepared = prepare(manifest)
        edit.validate_master(prepared)
        self.assertEqual(edit._drop(prepared['scenes'][0], 4.), (2.8, 1.2))
        self.assertEqual(edit._drop({'bgm_freeze_drop': True}, 4.), (2.8, 1.2))
        self.assertEqual(edit._drop({'bgm_mood': 'twist_silence'}, 4.), (0., 4.))
        for bad in ('unknown', None, 1, ['normal']):
            with self.subTest(mood=bad), self.assertRaises(StudioError):
                edit.validate_master({'scenes': [{'bgm_mood': bad}]})


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'Requires FFmpeg')
class NativeAudioTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))

    @staticmethod
    def samples(path):
        return np.frombuffer(ff('-i', path, '-vn', '-ac', 1, '-f', 'f32le', 'pipe:1').stdout,
                             dtype=np.float32)

    def test_soft_edges_survive_a_louder_middle_and_internal_pause(self):
        # -46 dBFS edge markers would be lost at the previous -38 dB threshold.
        path = self.work / 'edges.wav'
        ff('-f', 'lavfi', '-i', f'sine=f=620:r={HZ}:d=4', '-af',
           "aeval='val(0)*(between(t,1.25,2.1)+.04*(between(t,.5,.8)+between(t,2.75,3.3)))'", path)
        first, last = edit._boundaries(path, 4.)
        self.assertAlmostEqual(first, .5, delta=.01)
        self.assertAlmostEqual(last, 3.3, delta=.01)

    def test_audio_running_past_last_video_frame_has_a_fade_guard(self):
        path = self.work / 'end.mov'
        ff('-f', 'lavfi', '-i', f'testsrc2=s=180x320:r={FPS}:d=1', '-f', 'lavfi', '-i',
           f'sine=f=620:r={HZ}:d=1.04', '-c:v', 'libx264', '-threads', 2, '-c:a', 'pcm_s16le', path)
        scene = {'dialogue_turns': TURNS}
        cut = edit._cut(scene, path)
        self.assertEqual(cut.lead_frames, 2)
        self.assertAlmostEqual(cut.speech_end, 1.04 / cut.speed + 2 / FPS, delta=.001)
        self.assertGreaterEqual(cut.rendered_sec - cut.speech_end, .065)
        paced = edit._pace(scene, path, cut, self.work / 'paced')
        samples = self.samples(paced)
        self.assertEqual(len(samples), cut.samples)
        video = next(s for s in probe(paced)['streams'] if s['codec_type'] == 'video')
        self.assertEqual(int(video['nb_frames']), cut.frames)
        self.assertLess(np.max(np.abs(samples[:round(.025 * HZ)])), .001)
        self.assertGreater(np.max(np.abs(samples[round(1.03 * HZ):round(1.05 * HZ)])), .01)

    def test_per_scene_music_levels_mute_and_native_dialogue_survival(self):
        quiet, voice = self.work / 'quiet.wav', self.work / 'voice.wav'
        ff('-f', 'lavfi', '-i', f'anullsrc=r={HZ}:cl=stereo:d=2', quiet)
        ff('-f', 'lavfi', '-i', f'sine=f=620:r={HZ}:d=2', '-ac', 2, voice)
        cut = edit.Cut(0., 2 * FPS, 1., 2.)
        scenes = [{'bgm_freeze_drop': True}, {'bgm_mood': 'tense'}, {'bgm_mood': 'emotional_drop'},
                  {'bgm_mood': 'twist_silence'}, {'bgm_mood': 'normal'},
                  {'bgm_mood': 'twist_silence', 'dialogue_turns': TURNS}]
        paths = [quiet] * 5 + [voice]
        cuts = [cut] * len(paths)
        reference, _ = edit._program({'scenes': [{}] * len(paths)}, paths, cuts, self.work)
        normal = self.samples(reference)
        output, key = edit._program({'scenes': scenes}, paths, cuts, self.work)
        actual = self.samples(output)
        self.assertEqual(len(actual), 12 * HZ)

        def ratio(start, end):
            window = slice(round(start * HZ), round(end * HZ))
            return np.linalg.norm(actual[window]) / np.linalg.norm(normal[window])

        self.assertAlmostEqual(ratio(.1, .7), 1., places=5)
        self.assertEqual(ratio(.8, 2.), 0.)
        self.assertLess(ratio(2.1, 2.3), .4)
        self.assertGreater(ratio(3.7, 3.9), .8)
        self.assertAlmostEqual(ratio(4.1, 5.9), 10 ** (-12 / 20), places=5)
        self.assertEqual(ratio(6., 8.), 0.)
        self.assertAlmostEqual(ratio(8.1, 9.9), 1., places=5)
        for audio in (actual, self.samples(key)):
            np.testing.assert_allclose(audio[10 * HZ:], self.samples(voice), atol=1e-5)

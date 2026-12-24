"""Offline Omni editing regressions. Fixtures use the studio's own local track."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import shutil
import tempfile
import math
import unittest
from unittest.mock import patch

from core import omni_master as edit
from core.studio_common import ROOT, StudioError, ff, probe


TRACK = ROOT / 'bgm/cartoon_comedy_1.mp3'
SCENE = {'id': 1, 'beat': 'hook', 'speaker': 'romanbhau', 'shot_type': 'medium_two_shot'}


class EditingTests(unittest.TestCase):
    def test_vad_preserves_internal_pauses_and_handles_closed_eof(self):
        log = ('silence_start: 0.0 silence_end: 0.50 silence_start: 1.1 silence_end: 1.5 '
               'silence_start: 3.6 silence_end: 4.01')
        self.assertEqual(edit.qa_gate.silence_edges(log, 4), (.5, 3.6))
        self.assertEqual(edit.qa_gate.silence_edges('silence_start: 3.4', 4), (0, 3.4))
        self.assertEqual(edit.qa_gate.silence_edges('silence_start: 1 silence_end: 2', 4), (0, 4))

    def test_trim_and_action_timing(self):
        meta = {'streams': [{'codec_type': kind, 'duration': '5'} for kind in ('video', 'audio')]}
        with patch.object(edit, 'probe', return_value=meta), patch.object(edit, '_boundaries', return_value=(.5, 3.05)):
            for fields, tail in [({}, .30), ({'beat': 'punchline'}, .50), ({'emotion': 'shocked'}, .50),
                                 ({'post_speech_action': True, 'end_tail_sec': 1.}, 1.)]:
                cut = edit._cut({**SCENE, **fields}, Path('offline'))
                self.assertAlmostEqual(cut.start, .25)
                self.assertAlmostEqual(cut.rendered_sec, math.ceil((2.8 + tail) / 1.05 * 30 - 1e-8) / 30)
                self.assertEqual(cut.speed, 1.05)
                self.assertAlmostEqual(cut.speech_end, 2.8 / 1.05)
                self.assertEqual(cut.samples, cut.frames * 1600)
            chase = edit._cut({'action_type': 'chase'}, Path('offline'))
            self.assertEqual((chase.speed, chase.rendered_sec), (1.15, 3.2))
        for fields in [{'end_tail_sec': .8}, {'post_speech_action': True, 'end_tail_sec': 1.01}]:
            with self.assertRaises(StudioError):
                edit.validate_master({'scenes': [{**SCENE, **fields}]})

    def test_speed_filters_and_native_audio_mastering_preserved(self):
        meta = {'streams': [{'codec_type': kind, 'duration': '5'} for kind in ('video', 'audio')]}
        with patch.object(edit, 'probe', return_value=meta), patch.object(edit, '_boundaries', return_value=(.5, 3.05)):
            for action, expected in [(None, 1.05), ('running', 1.15), ('chase', 1.15),
                                     ('run', 1.15), ('chase_run', 1.15)]:
                scene = dict(SCENE, action_type=action)
                with self.subTest(action=action):
                    cut = edit._cut(scene, Path('offline'))
                    self.assertEqual(cut.speed, expected)
                    self.assertAlmostEqual(cut.speech_end, 2.8 / expected)
                    with tempfile.TemporaryDirectory() as tmp, \
                         patch.object(edit, 'ff') as mocked_ff, \
                         patch.object(edit.cinema, 'loudness', return_value={'input_i': '-16'}):
                        edit._pace(scene, Path('offline'), cut, Path(tmp) / 'paced')
                        audio = mocked_ff.call_args_list[0].args
                        rendered = mocked_ff.call_args_list[-1].args
                        vf = rendered[rendered.index('-vf') + 1]
                        self.assertIn(f'setpts=PTS/{expected}', vf)
                        self.assertIn(f'atempo={expected}', audio[audio.index('-af') + 1])
                        for stage in ('highpass=f=85', 'afftdn=nr=5', 'equalizer=f=2800',
                                      'acompressor=threshold=0.18', 'alimiter=limit=0.84'):
                            self.assertIn(stage, ' '.join(map(str, audio + rendered)))
                        for stage in ('scale=1080:1920:flags=lanczos', 'format=yuv420p',
                                      'fps=30', 'tpad=stop_mode=clone'):
                            self.assertIn(stage, vf)
        with patch.object(edit, 'probe', return_value=meta), patch.object(edit, '_boundaries', return_value=(.5, 3.05)):
            self.assertEqual(edit._cut({**SCENE, 'speed_multiplier': 1.15}, Path('offline')).speed, 1.15)
        for invalid in (.3, 2.1, 'fast', None, True):
            with self.subTest(invalid=invalid), self.assertRaises(StudioError):
                edit.validate_master({'scenes': [{**SCENE, 'speed_multiplier': invalid}]})

    def test_speed_adjusted_bgm_drop(self):
        self.assertAlmostEqual(edit._drop({'bgm_freeze_drop': {'at_sec': 2, 'duration_sec': .8}}, 4., 1.15)[0], 2 / 1.15)

    def test_no_static_retention_gap_or_invalid_drop(self):
        self.assertEqual(edit._camera(SCENE, 3.5), [])
        self.assertEqual(edit._camera({'camera_fx': 'whip_cut'}, 3.6)[0]['type'], 'dramatic_zoom')
        self.assertEqual(edit._drop({'bgm_freeze_drop': .8}, 3.8), (3., .8))
        for duration in [.59, 1.21, float('nan'), True]:
            with self.assertRaises(StudioError):
                edit.validate_master({'scenes': [{'bgm_freeze_drop': duration}]})

    def test_external_or_missing_sfx_fails_before_spend(self):
        for name in ['../bgm/cartoon_comedy_1.mp3', 'https://invalid', 'absent.wav']:
            with self.assertRaises(StudioError):
                edit.validate_master({'scenes': [{'sfx_events': [{'file': name}]}]})
        with self.assertRaises(StudioError):
            edit.validate_master({'music_file': '/tmp/track.mp3', 'scenes': [SCENE]})

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'Requires FFmpeg')
    def test_music_drop_is_sample_accurate_cues_survive_and_music_returns(self):
        import numpy as np
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            muted, cue = work / 'muted.wav', work / 'cue.wav'
            ff('-i', TRACK, '-af', 'volume=0', '-t', 3, '-ar', 48000, '-ac', 2, muted)
            ff('-ss', 4, '-i', TRACK, '-t', .3, cue)
            cuts = [edit.Cut(0, 90, 1, 0), edit.Cut(0, 90, 1, 1.3)]
            manifest = {'scenes': [{}, dict(SCENE, bgm_freeze_drop={'at_sec': 1.1, 'duration_sec': .7})]}

            def level(start, end):
                return np.max(np.abs(samples[round(start * 48000):round(end * 48000)]))

            def mix():
                output, _ = edit._program(manifest, [muted, muted], cuts, work)
                return np.frombuffer(ff('-i', output, '-ac', 1, '-f', 'f32le', 'pipe:1').stdout,
                                     dtype=np.float32)

            samples = mix()
            self.assertEqual(len(samples), 6 * 48000)
            self.assertGreater(level(3.4, 4.02), .001)
            self.assertEqual(level(4.10, 4.80), 0.)
            self.assertGreater(level(4.9, 5.8), .001)
            manifest['scenes'][1]['sfx_events'] = [
                {'file': 'cue.wav', 'at_sec': 'post_speech', 'duration_sec': .3}]
            with patch.object(edit, '_audio_asset', return_value=cue):
                samples = mix()
            self.assertGreater(level(4.32, 4.59), .001)
            self.assertEqual(level(4.61, 4.79), 0.)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'Requires FFmpeg')
    def test_local_master_and_advisory_loudness(self):
        """Exercise actual codecs, trim, FX, mix, QA, contact sheet and cover."""
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source = folder / 'source.mp4'
            ff('-f', 'lavfi', '-i', 'testsrc2=s=360x640:r=30:d=2', '-ss', 4, '-i', TRACK, '-t', 2,
               '-af', 'atrim=duration=1,adelay=500:all=1,apad=pad_dur=0.5',
               '-c:v', 'libx264', '-preset', 'ultrafast', '-threads', 2, '-c:a', 'aac', source)
            manifest = {'scenes': [dict(SCENE, camera_fx=['dramatic_zoom'], bgm_freeze_drop=.65)]}
            with patch.object(edit.cinema, 'ambience_bed', return_value=TRACK):
                final, light, report = edit.master_reel(manifest, [source], folder)
            self.assertTrue(report['pass'])
            self.assertEqual(report['cinema_version'], '2.2')
            self.assertAlmostEqual(report['scenes'][0]['LUFS'], -16, delta=.6)
            self.assertTrue(report['scenes'][0]['checks']['integrated_loudness'])
            self.assertGreater(report['scenes'][0]['trailing_silence_sec'], .2)
            self.assertLess(report['master']['duration_sec'], 1.75)
            self.assertLessEqual(report['master']['av_sync_delta_sec'], .08)
            self.assertLessEqual(report['master']['trailing_silence_sec'], .65)
            self.assertTrue(all(p.is_file() for p in (final, light, folder / 'qa_report.json',
                                                     folder / 'qa_contact_sheet.jpg')))
            with Image.open(folder / 'cover_frame.jpg') as cover:
                self.assertEqual(cover.size, (1080, 1920))
            audio = next(s for s in probe(final)['streams'] if s['codec_type'] == 'audio')
            self.assertEqual((audio['codec_name'], int(audio['sample_rate'])), ('aac', 48000))
            with patch.object(edit.qa_gate, 'loudness', return_value={'input_i': '-15.18', 'input_tp': '-0.90'}), \
                    redirect_stdout(StringIO()) as output:
                result = edit.qa_gate.inspect_clip(light, expected_dimensions=(720, 1280))
            self.assertTrue(result['pass'])
            self.assertIn('WARN', output.getvalue())
            self.assertIn('-15.18 LUFS, -0.90 dBTP', output.getvalue())


if __name__ == '__main__':
    unittest.main()

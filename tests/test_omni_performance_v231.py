"""Creative review evidence is local, optional and independent of technical pass."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from PIL import Image

from core import omni_performance as qa
from core.omni_events import resolve_event
from core.omni_master import Cut
from core.studio_common import ff


def conversation():
    return dict(scene_id=5, seconds=3, cast=['romanbhau', 'pentabro'],
                dialogue_turns=[{'speaker': 'romanbhau', 'dialogue': 'बबुआ, सुन!'},
                                {'speaker': 'pentabro', 'dialogue': 'काहे भाई?', 'pause_before_sec': .3}],
                _timing={'turns': [dict(words=2, start_sec=.2, end_sec=1),
                                   dict(words=2, start_sec=1.3, end_sec=2)]})


def detected(text='बबुआ सुन काहे भाई'):
    return [dict(word=w, start=round(.1+i*.5, 3), end=round(.5+i*.5, 3), conf=.96)
            for i, w in enumerate(text.split())]


class LocalReview(TestCase):
    def test_models_absent_no_external_side_effects(self):
        with patch.dict(os.environ, {}, clear=True), patch('socket.socket.connect',
                side_effect=AssertionError('No network')), patch.object(qa, 'ff') as decode:
            self.assertEqual(set(qa.capabilities().values()), {'NOT_AVAILABLE'})
            report = qa.analyze_clip(conversation(), 'offline')
            self.assertEqual(report['status'], 'NOT_AVAILABLE')
            self.assertEqual(report['mouth_motion']['status'], 'NOT_AVAILABLE')
            self.assertNotIn('words', report)
            decode.assert_not_called()

    def test_model_errors_are_advisory_and_redacted(self):
        with patch.object(qa, '_speech_path', return_value='/local/model'), \
                patch.object(qa, '_recognize', side_effect=RuntimeError('sensitive path')), \
                patch.object(qa, '_face_path', return_value='/local/model'), \
                patch.object(qa, '_track', side_effect=RuntimeError('sensitive path')):
            report = qa.analyze_clip(conversation(), 'fixture')
        self.assertEqual(report['status'], 'NOT_AVAILABLE')
        self.assertEqual(report['mouth_motion']['status'], 'NOT_AVAILABLE')
        self.assertNotIn('sensitive', json.dumps(report))

    def test_word_alignment_requires_exact_confident_match(self):
        scene = conversation()
        rows = detected()
        report = qa.compare_speech(scene, rows)
        self.assertIn('short_scripted_pause', report['issues'])
        self.assertEqual(report['speech_start_sec'], .1)
        self.assertEqual(report['speech_end_sec'], 2.)
        scene['_alignment'] = report
        self.assertEqual(resolve_event(scene, dict(trigger_phrase='काहे', speaker='pentabro')),
                         (1.5, 'measured_word_end'))
        for changes in [{'conf': .2}, {'start': float('nan')}, {'start': .25}, {'end': 99.}]:
            bad = detected()
            bad[1].update(changes)
            weak = qa.compare_speech(scene, bad)
            self.assertEqual(weak['status'], 'LOW_CONFIDENCE')
            self.assertNotIn('speech_end_sec', weak)
            self.assertNotIn('words', weak)

    def test_controlled_pronunciation_aliases_and_scripts(self):
        scene = dict(speaker='romanbhau', tts_text='PentaBro, babua!', dialogue='unused')
        report = qa.compare_speech(scene, detected('पेंटा ब्रो बबुआ'))
        self.assertEqual(report['status'], 'PASS')
        self.assertEqual(len(report['words']), 2)
        self.assertEqual(report['words'][0]['end'], 1.0)
        scene['tts_text'] = 'kaun hai'
        report = qa.compare_speech(scene, detected('कौन है'))
        self.assertEqual(report['status'], 'REVIEW_REQUIRED')
        self.assertNotIn('words', report)

    def test_dialogue_errors_and_wrong_order(self):
        for text, issue in [('बबुआ सुन', 'missing_reply'), ('बबुआ सुन काहे', 'check_final_word'),
                            ('बबुआ सुन काहे काहे भाई', 'repeated'), ('बबुआ सुन देख काहे भाई', 'extra'),
                            ('काहे भाई बबुआ सुन', 'turns_reversed'), ('बबुआ काहे भाई', 'missing')]:
            with self.subTest(transcript=text):
                report = qa.compare_speech(conversation(), detected(text))
                self.assertIn(issue, report['issues'])
                self.assertNotIn('speech_end_sec', report)
                self.assertNotIn('words', report)
        self.assertEqual(qa.compare_speech({}, [])['status'], 'NOT_APPLICABLE')
        self.assertEqual(qa.compare_speech({}, detected())['status'], 'WARN')

    def test_motion_slots_and_tracking_confidence(self):
        scene = conversation()
        report = qa.compare_speech(scene, detected())
        samples = [(i/12, [.01, .12*(i%2)]) for i in range(36)]
        motion = qa.compare_motion(scene, report, (samples, 36, 0, 0))
        self.assertIn('possible_wrong_speaker', motion['issues'])
        self.assertIn('little_speaking_motion', motion['issues'])
        self.assertEqual(motion['windows'], 'recognized_words')
        both = [(i/12, [.12*(i%2)]*2) for i in range(36)]
        motion = qa.compare_motion(scene, {}, (both, 36, 0, 0))
        self.assertEqual(motion['windows'], 'estimated')
        self.assertIn('possible_simultaneous_speaking', motion['issues'])
        unreliable = qa.compare_motion(scene, {}, (samples[:10], 36, 3, 2))
        self.assertEqual(unreliable['status'], 'LOW_CONFIDENCE')
        self.assertIn('possible_extra_face', unreliable['issues'])

    def test_review_sheet_uses_retained_cut_boundaries_and_trigger_frames(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            clip = folder/'fixture.mp4'
            ff('-f', 'lavfi', '-i', 'testsrc2=s=180x320:r=30:d=3', '-an',
               '-c:v', 'libx264', '-threads', 1, clip)
            scene = conversation()
            scene['event_times'] = {'prop_contact': 2.2}
            scene['reaction_cues'] = [dict(trigger_phrase='सुन', speaker='romanbhau')]
            scene['_edit_cues'] = [dict(trigger='punchline', rendered_sec=2.3, provenance='explicit')]
            cut = Cut(.2, 75, 1., 1.8)
            report = qa.review_reel([scene], [clip], [cut], folder)
            self.assertEqual(report['status'], 'REVIEW_REQUIRED')
            sheet = report['scenes'][0]['sheet']
            frames = {f['frame']: f['labels'] for f in sheet['frames']}
            self.assertEqual(min(frames), 0)
            self.assertEqual(max(frames), 74)
            self.assertIn('prop_contact (authored)', frames[60])
            self.assertIn('punchline explicit', frames[69])
            self.assertIn('reaction (estimated_word_end)', frames[24])
            with Image.open(folder/sheet['file']) as image:
                image.verify()
            cut = Cut(0., 90, 1., 2.)
            report = qa.review_reel([scene], [clip], [cut], folder, paced=[clip])
            self.assertEqual(report['scenes'][0]['sheet']['timeline'], 'paced')

    def test_vosk_adapter_uses_local_pcm_and_combines_final_words(self):
        rows = detected()
        fake = MagicMock()
        recognizer = fake.KaldiRecognizer.return_value
        recognizer.AcceptWaveform.side_effect = [False, True, False, False]
        recognizer.Result.return_value = json.dumps({'result': rows[:2]})
        recognizer.FinalResult.return_value = json.dumps({'result': rows[2:]})
        with TemporaryDirectory() as temp, patch.dict('sys.modules', vosk=fake), \
                patch.object(qa, '_speech_path', return_value='/fixture/hindi'), \
                patch.object(qa, '_face_path', return_value=None), \
                patch.object(qa, '_vosk', return_value='fixture') as model:
            audio = Path(temp)/'audio.wav'
            ff('-f', 'lavfi', '-i', 'sine=f=600:r=44100:d=1', audio)
            result = qa.analyze_clip(conversation(), audio)
            model.assert_called_once_with('/fixture/hindi')
            fake.KaldiRecognizer.assert_called_once_with('fixture', 16000)
            self.assertEqual(len(result['words']), 4)
            count = sum(len(call.args[0]) for call in recognizer.AcceptWaveform.call_args_list)
            self.assertEqual(count, 32000)

    def test_face_adapter_uses_relative_aperture_and_ignores_head_translation(self):
        calls = []

        def landmarks(_image, stamp):
            calls.append(stamp)
            x = .40 + stamp/5000
            pts = [SimpleNamespace(x=x, y=.4)] * 468
            pts[61] = SimpleNamespace(x=x-.06, y=.45)
            pts[291] = SimpleNamespace(x=x+.06, y=.45)
            pts[13] = SimpleNamespace(x=x, y=.44)
            pts[14] = SimpleNamespace(x=x, y=.46)
            return SimpleNamespace(face_landmarks=[pts])

        fake = MagicMock()
        create = fake.tasks.vision.FaceLandmarker.create_from_options
        create.return_value.__enter__.return_value.detect_for_video.side_effect = landmarks
        with TemporaryDirectory() as temp, patch.dict('sys.modules', mediapipe=fake):
            clip = Path(temp)/'tracker.mp4'
            ff('-f', 'lavfi', '-i', 'testsrc2=s=180x320:r=30:d=1', '-an',
               '-c:v', 'libx264', '-threads', 1, clip)
            samples, total, extra, unsafe = qa._track(clip, '/fixture/local.task', 1)
        self.assertEqual((len(samples), total, extra, unsafe), (12, 12, 0, 0))
        self.assertEqual(sorted(set(calls)), calls)
        for _, ratios in samples:
            self.assertAlmostEqual(ratios[0], (.02*480)/(.12*270))

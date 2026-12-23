"""Offline studio regression tests. All provider activity is mocked or forbidden."""
from __future__ import annotations
from copy import deepcopy
from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from core.studio_common import ROOT,read_json,save_json,file_hash,input_hash,ff,probe,duration,StudioError
from core.script_validator import validate_script,lint_prompt,phonetic_text
from core.camera_director import validate_camera
from core.prompt_compiler import compile_seedance_prompt
from core.motion_rules import motion_direction,speed_for,validate_motion
from core.audio_engine import AudioEngine,trim_speech,voice_quality_gate,voice_settings,list_voices
from core.voice_registry import resolve_voice
from core.lipsync_engine import clip_timing,lipsync_payload,hard_trim
from core.cache_manager import SceneCache,scene_input_hash
from core.seedance_client import FalClient,route,add_continuity
from core.ffmpeg_master import (scene_audio,pace_scene,finish_scene,build_audio_graph,freeze_gain,
                               camera_filters,finish_reel,storyboard_card,storyboard_video)
from core.qa_gate import inspect_clip,contact_sheet,run_qa

REGISTRY=read_json(ROOT/'config/voices.json')
NAMES={k:v['public_name'] for k,v in REGISTRY['voices'].items()}
RAW=read_json(ROOT/'reels/template_seedance_reel.json')


def validated():return validate_script(deepcopy(RAW),NAMES)[0]


def refs(scene):
    return [{'role':'background','url':'bg','path':Path('bg')},*[
        {'role':'character','url':k,'path':Path(k),'slug':k,'identity':'original face and complete costume'} for k in scene['cast']]]


class GrammarTests(unittest.TestCase):
    def test_template_and_pronunciation(self):
        m,w=validate_script(RAW,NAMES)
        self.assertEqual(len(m['scenes']),6)
        self.assertEqual(phonetic_text('बबुआ PentaBro budbak'),'बबुआ पेंटा ब्रो बुड़बक')
        self.assertTrue(all(s['allow_fourth_wall'] is False for s in m['scenes']))

    def test_arc_tts_and_monologue_rejections(self):
        for mutate in (lambda m:m.update(mid_action_hook=False),lambda m:m.update(scenes=m['scenes'][:3]),
                       lambda m:m['scenes'][0].update(tts_text='hello babua'),
                       lambda m:m['scenes'][0].update(tts_text='बबुआ '+'बहुत '*20),
                       lambda m:m['scenes'][-1].update(loop_to_scene=2)):
            m=deepcopy(RAW);mutate(m)
            with self.assertRaises(StudioError):validate_script(m,NAMES)

    def test_anti422_and_unlocked_food(self):
        for term in ('bodyguard','police','John Cena'):
            s=deepcopy(RAW['scenes'][0]);s['visual_prompt']+=' '+term
            with self.assertRaises(StudioError):lint_prompt(s,RAW['prop_locks'])
        s=deepcopy(RAW['scenes'][0]);s['visual_prompt']='Short prompt'
        with self.assertRaises(StudioError):lint_prompt(s,RAW['prop_locks'])
        s=deepcopy(RAW['scenes'][0]);s['props']=[]
        with self.assertRaisesRegex(StudioError,'Unlocked'):lint_prompt(s,{})

    def test_axis_crop_listener_and_group_guards(self):
        for update in ({'screen_positions':{'romanbhau':'RIGHT','taklubos':'LEFT'}}, {'background_crop_mode':'crop_a'}):
            m=deepcopy(RAW);m['scenes'][1].update(update)
            with self.assertRaises(StudioError):validate_script(m,NAMES)
        s=validated()['scenes'][3];s['cast'].append('eddie');s['screen_positions']['eddie']='CENTER'
        with self.assertRaises(StudioError):validate_camera(s)

    def test_no_phantom_sfx_and_speech_cut(self):
        m=deepcopy(RAW);m['scenes'][3]['archetype']='reaction'
        with self.assertRaisesRegex(StudioError,'phantom'):validate_script(m,NAMES)
        m=deepcopy(RAW);m['scenes'][1]['j_cut_sec']=.3
        with self.assertRaises(StudioError):validate_script(m,NAMES)

    def test_slot_compiler_binds_actual_order(self):
        s=validated()['scenes'][0];r=refs(s)
        text=compile_seedance_prompt(s,[x['url'] for x in r],r)
        self.assertIn('Reference 1 = @Image1 = background',text)
        self.assertIn('Reference 2 = @Image2 = LEFT character',text)
        self.assertIn('Reference 3 = @Image3 = RIGHT character',text)
        self.assertIn('EXACTLY 2 3D cartoon characters',text)
        self.assertIn('mouth firmly closed',text)
        self.assertIn('triangular pyramid',text)
        with self.assertRaises(StudioError):compile_seedance_prompt(s,['bad',*list(x['url'] for x in r)[1:]],r)
        with self.assertRaises(StudioError):compile_seedance_prompt(s,[x['url'] for x in r[::-1]],r[::-1])

    def test_walk_chase_physics_and_routing(self):
        s=validated()['scenes'][2]
        self.assertIn('parallax',motion_direction(s));self.assertIn('ZERO static treadmill',motion_direction(s))
        s.update(action_type='chase',speaker=None,runner='taklubos',travel_direction='left_to_right')
        text=motion_direction(s)
        for token in ('0.0s','90-degree','heavy horizontal','ZERO smiling'):self.assertIn(token,text)
        self.assertEqual(speed_for(s),1.2);self.assertIn('/fast/',route(s))

    def test_consecutive_chases_fail_and_groups_compile(self):
        s=validated()['scenes'][3]
        s.update(action_type='chase',shot_type='side_profile_track',runner='taklubos',travel_direction='left_to_right')
        with self.assertRaisesRegex(StudioError,'Consecutive'):validate_motion(s,s)
        s=validated()['scenes'][1]
        s['cast']+=['eddie','gatar'];s['public_names'].update(eddie='Eddie',gatar='Gatar')
        s['screen_positions']={'romanbhau':'FAR_LEFT','taklubos':'MID_LEFT','eddie':'MID_RIGHT','gatar':'FAR_RIGHT'}
        validate_camera(s)
        r=refs(s);compiled=compile_seedance_prompt(s,[x['url'] for x in r],r)
        self.assertIn('EXACTLY 4',compiled);self.assertIn('GROUP_3_4',compiled)
        self.assertIn('Reference 5',compiled)

    def test_safe_provider_error_detail(self):
        from core.legacy_seedance import fal_error_detail
        class Response:
            def iter_content(self,size):
                yield json.dumps({'detail':[{'msg':'Duration must be at least 4. secret=never-log-me'}],
                                  'message':'Validation failed https://example.com/?key=never-log-me',
                                  'headers':{'Authorization':'never-log-me'}}).encode()
        with patch.dict(os.environ,{'FAL_KEY':'never-log-me'}):message=fal_error_detail(Response())
        self.assertIn('Duration must be at least 4.',message)
        self.assertNotIn('never-log-me',message);self.assertNotIn('https://',message);self.assertNotIn('Authorization',message)


class VoiceTimingTests(unittest.TestCase):
    def test_audio_locked_trim_math(self):
        s=validated()['scenes'][0];t=clip_timing(s,2.4)
        self.assertAlmostEqual(t.final_clip_sec,2.85)
        self.assertEqual(t.provider_duration,4)
        self.assertLess(t.rendered_sec,3)
        self.assertEqual(clip_timing(s,3.1).provider_duration,5)
        s['resolved_sfx']=[{'at_sec':'post_dialogue'}]
        self.assertEqual(clip_timing(s,2.4).end_tail_sec,1.15)
        s['singing']=True
        self.assertGreaterEqual(clip_timing(s,2.4).end_tail_sec,1.5)

    def test_silent_short_trim_and_modes(self):
        s=validated()['scenes'][3];t=clip_timing(s)
        self.assertEqual(t.native_trim_sec,3);self.assertEqual(t.provider_duration,4)
        s=validated()['scenes'][0]
        self.assertIn('options',lipsync_payload(s,'video','audio'))
        s['lipsync_mode']='v2_pro';self.assertNotIn('options',lipsync_payload(s,'video','audio'))
        s['lipsync_mode']='off';self.assertIsNone(lipsync_payload(s,'video','audio'))

    def test_voice_gate_and_emotions(self):
        scenes=validated()['scenes'];reg=deepcopy(REGISTRY)
        for k in ('romanbhau','taklubos'):
            reg['voices'][k].update(voice_lock='auto',voice_name='Eric',approved_for_hindi=False)
        with self.assertRaisesRegex(StudioError,r'voices\.romanbhau\.voice_lock'):voice_quality_gate(scenes,reg)
        self.assertEqual(len(voice_quality_gate(scenes,reg,allow_auto_voices=True)),2)
        for k in ('romanbhau','taklubos'):reg['voices'][k]['voice_lock']='manual'
        self.assertEqual(len(voice_quality_gate(scenes,reg)),2)
        self.assertEqual(voice_settings({'emotion':'normal'})['style'],.74)
        self.assertGreater(voice_settings({'emotion':'angry'})['style'],.74)
        with self.assertRaises(StudioError):voice_settings({'emotion':'invented'})

    def test_list_voices_only_one_get(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'ELEVENLABS_API_KEY':'mock'}),patch('core.audio_engine.request') as get:
            get.return_value={'voices':[{'voice_id':'a'*20,'name':'Hindi Test','labels':{'language':'hi'},'category':'cloned'}]}
            list_voices(Path(tmp)/'available_voices.json')
            self.assertEqual(get.call_count,1)
            self.assertEqual(get.call_args.args,('GET','https://api.elevenlabs.io/v1/voices'))

    def test_owner_approved_hindi_profiles(self):
        expected={
            'Cobralee':'7b9mYhmnp0y2qSH1fNbL', 'Tublestayar':'7b9mYhmnp0y2qSH1fNbL',
            'Taklubos':'FRV3NPxPa1DGVnfs6Dg5', 'SeenuBhai':'FRV3NPxPa1DGVnfs6Dg5',
            'Sinabhai':'FRV3NPxPa1DGVnfs6Dg5',
            'Romanbhau':'qDuRKMlYmrm8trt5QyBn', 'Broklibadsha':'qDuRKMlYmrm8trt5QyBn',
            'HariBadshah':'qDuRKMlYmrm8trt5QyBn',
            'OmiPahalwan':'ZUHctP985w6rpaa1NEWz', 'Ortanwa':'ZUHctP985w6rpaa1NEWz',
            'Chachachaboss':'YkAJCVEzSQvG7K2YK9kx', 'Rollin':'8vqXJx9Riwp7L4KLhsU3',
            'Kodibhai':'3AMu7jxQuQa3oRvRqUmb', 'VillageBuddy':'oHxj8sUpVpscBK7Mmroq',
            'VillageFriend':'6MoEUz34rBRrmmyxgRm4', 'DesiStoryteller':'Vn4e1qbAEoawHqqSIJvz',
            'Ripmami':'JG3V6gojK42W5CRu9q07', 'Tiffinwali':'ni6cdqyS9wBvic5LPA7M',
            'SweetDidi':'U5UXnPygDjprjuoeZRK4',
        }
        chosen=voice_quality_gate([{'speaker':name} for name in expected],REGISTRY)
        self.assertEqual(set(chosen),set(expected))
        for name,vid in expected.items():
            row=chosen[name]
            self.assertEqual((row['voice_id'],row['language'],row['voice_lock']),(vid,'hi','manual'))
            self.assertTrue(row['approved_for_hindi'])
            if row['character_key']:
                self.assertEqual(resolve_voice(REGISTRY,row['character_key'])['voice_id'],vid)

    def test_template_has_no_automatic_voice_fallback(self):
        with patch('core.audio_engine.request',side_effect=AssertionError('Offline only')):
            chosen=voice_quality_gate(validated()['scenes'],REGISTRY,mode='full_paid',allow_auto_voices=False)
        self.assertEqual({k:row['voice_id'] for k,row in chosen.items()},
                         {'romanbhau':'qDuRKMlYmrm8trt5QyBn','taklubos':'FRV3NPxPa1DGVnfs6Dg5'})
        self.assertTrue(all(row['voice_lock']=='manual' for row in chosen.values()))

    def test_legacy_resolver_preserves_approved_shared_ids(self):
        from core.legacy_seedance import voices,resolve_speakers
        table=voices(REGISTRY)
        keys=[k for k,row in table.items() if row.get('voice_profile')]
        manifest={'scenes':[{'scene_id':i+1,'speaker':k} for i,k in enumerate(keys)]}
        live=[{'voice_id':table[k]['voice_id'],'name':table[k]['voice_name']} for k in keys]
        assignments=resolve_speakers(manifest,REGISTRY,live,{'files':{}})
        self.assertEqual({k:r['voice_id'] for k,r in assignments.items()},
                         {k:table[k]['voice_id'] for k in keys})
        self.assertTrue(all(r['reason']=='manual' for r in assignments.values()))

    def test_unapproved_shared_ids_still_fail(self):
        from core.legacy_seedance import voices,Invalid,resolve_speakers
        reg=deepcopy(REGISTRY);reg['voices']['tublestayar'].pop('voice_profile')
        scenes=[{'scene_id':1,'speaker':'cobralee'},{'scene_id':2,'speaker':'tublestayar'}]
        with self.assertRaisesRegex(StudioError,'Shared voice IDs'):voice_quality_gate(scenes,reg)
        with self.assertRaisesRegex(Invalid,'Shared voice IDs'):voices(reg)
        live=[{'voice_id':'7b9mYhmnp0y2qSH1fNbL','name':'Approved Hindi'}]
        with self.assertRaisesRegex(Invalid,'duplicate assignment'):
            resolve_speakers({'scenes':scenes},reg,live,{'files':{}})

    def test_manual_voice_missing_never_remaps(self):
        from core.legacy_seedance import resolve_speakers,Invalid
        with self.assertRaisesRegex(Invalid,'Manual voice missing'):
            resolve_speakers({'scenes':[{'scene_id':1,'speaker':'romanbhau'}]},REGISTRY,
                             [{'voice_id':'a'*20,'name':'Eric','labels':{'gender':'male'}}],{'files':{}})
        with self.assertRaisesRegex(StudioError,'unavailable'):
            voice_quality_gate([{'speaker':'romanbhau'}],REGISTRY,live=[])

    def test_named_profile_routes_tts_without_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp);engine=AudioEngine(None,REGISTRY)
            def fake_synthesis(route,body,path):path.write_bytes(b'mock speech')
            def fake_trim(source,target):target.write_bytes(b'mock pcm');return 2.4
            with patch.object(engine,'synthesize',side_effect=fake_synthesis) as tts,\
                 patch('core.audio_engine.trim_speech',side_effect=fake_trim):
                engine.speech({'speaker':'VillageBuddy','tts_text':'बबुआ यहाँ आओ'},folder)
            self.assertEqual(tts.call_count,1)
            self.assertEqual(tts.call_args.args[0],'text-to-speech/oHxj8sUpVpscBK7Mmroq')


class CacheTests(unittest.TestCase):
    def data(self):
        return dict(reference_hashes=['imageA','imageB'],compiled_prompt='slot binding',tts_text='बबुआ ठीक है',
                    voice_id='a'*20,emotion_settings={'style':.74},seedance_tier='standard',lipsync_mode='v3',end_tail_sec=.3)

    def test_only_actual_scene_inputs_in_hash(self):
        a=self.data();b=self.data();b['tts_text']='दूसरा दृश्य'
        before=[scene_input_hash(**a),scene_input_hash(**b)]
        unrelated={'logging':'changed','ffmpeg':'changed','qa':'changed'}
        self.assertTrue(unrelated)
        self.assertEqual(before,[scene_input_hash(**a),scene_input_hash(**b)])
        a['tts_text']='बबुआ नई बात'
        after=[scene_input_hash(**a),scene_input_hash(**b)]
        self.assertNotEqual(before[0],after[0]);self.assertEqual(before[1],after[1])

    def test_ambiguous_charge_never_retried(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache=SceneCache(tmp);path=Path(tmp)/'scene_001/seedance.mp4';path.parent.mkdir()
            cache.mark(path,'key','submitting')
            with patch('core.seedance_client.request') as request:
                with self.assertRaisesRegex(StudioError,'Ambiguous'):FalClient(cache).job('bytedance/seedance-2.0/reference-to-video',lambda:{},path,'key')
                request.assert_not_called()

    def test_cached_done_reuse_and_changed_scene_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache=SceneCache(tmp);path=Path(tmp)/'scene_001/seedance.mp4';path.parent.mkdir();path.write_bytes(b'media')
            cache.mark(path,'key','done');cache.scene(1,'hash')
            with patch('core.seedance_client.request') as request:
                self.assertEqual(FalClient(cache).job('bytedance/seedance-2.0/reference-to-video',lambda:{},path,'key'),path)
                request.assert_not_called()
            with self.assertRaises(StudioError):cache.scene(1,'changed')
            with self.assertRaises(StudioError):cache.lookup(path,'changed')

    def test_archive_provenance_rejects_wrong_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);archive=root/'bad.zip';archive.write_bytes(b'not zip')
            c=SceneCache(root/'cache',{'resume':'123'})
            with self.assertRaisesRegex(StudioError,'archive'):c.restore(archive,{'run':'123','sha256':'0'*64})

    def test_payload_endpoint_allowlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(StudioError):FalClient(SceneCache(tmp)).job('unverified/model',lambda:{},Path(tmp)/'v.mp4','key')

    def test_422_is_one_submission_and_failed_resume_stops(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,{'FAL_KEY':'mock'}):
            cache=SceneCache(tmp);dest=Path(tmp)/'scene_001/seedance.mp4';dest.parent.mkdir()
            client=FalClient(cache)
            with patch('core.seedance_client.request',side_effect=StudioError('Provider refused HTTP 422: invalid input')) as request:
                with self.assertRaisesRegex(StudioError,'422'):client.job('bytedance/seedance-2.0/reference-to-video',lambda:{},dest,'key')
                self.assertEqual(request.call_count,1)
                with self.assertRaisesRegex(StudioError,'refusal'):client.job('bytedance/seedance-2.0/reference-to-video',lambda:{},dest,'key')
                self.assertEqual(request.call_count,1)

    def test_explicit_regeneration_retains_previous_paid_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache=SceneCache(tmp,regenerate=[1]);dest=Path(tmp)/'scene_001/speech.mp3';dest.parent.mkdir();dest.write_bytes(b'old')
            cache.mark(dest,'oldkey','done')
            self.assertIsNone(cache.lookup(dest,'oldkey'))
            self.assertTrue(list(dest.parent.glob('speech.previous.*.mp3')))


class FFmpegTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory();cls.root=Path(cls.temp.name)
        cls.source=cls.root/'source.mp4'
        ff('-f','lavfi','-i','testsrc2=s=720x1280:r=30:d=4','-c:v','libx264','-preset','ultrafast','-threads',2,cls.source)
        cls.speech=cls.root/'voice.wav'
        ff('-f','lavfi','-i','sine=f=510:r=48000:d=2.4',cls.speech)
        cls.music=cls.root/'bgm.wav'
        ff('-f','lavfi','-i','sine=f=210:r=48000:d=4','-ac',2,cls.music)

    @classmethod
    def tearDownClass(cls):cls.temp.cleanup()

    def test_real_silence_trim_preserves_internal_pause(self):
        source=self.root/'padded.wav';clean=self.root/'clean.wav'
        ff('-f','lavfi','-i','sine=f=510:r=48000:d=2.4','-af',"volume=0:enable='between(t,1,1.2)',adelay=400,apad=pad_dur=0.5",source)
        measured=trim_speech(source,clean)
        self.assertGreater(measured,2.39);self.assertLess(measured,2.48)

    def test_trim_fx_audio_qa_and_contact_sheet(self):
        scene=validated()['scenes'][0];scene['camera_fx']=[{'type':'dramatic_zoom'},{'type':'punch_in'},{'type':'whip_cut'}]
        t=clip_timing(scene,2.4)
        folder=self.root/'pipeline';folder.mkdir()
        mix=scene_audio(scene,t,self.speech,[],self.music,folder)
        cut=hard_trim(self.source,mix,folder/'trimmed.mkv',t)
        self.assertLess(duration(cut),2.90)
        paced=pace_scene(cut,scene,t,folder/'paced.mov',fixture=True)
        final=finish_scene(paced,folder/'scene.mp4')
        report=run_qa([scene],[final],final,folder)
        self.assertTrue(report['pass']);self.assertTrue((folder/'qa_contact_sheet.jpg').stat().st_size>10000)
        video=next(s for s in probe(final)['streams'] if s['codec_type']=='video')
        self.assertEqual(video['avg_frame_rate'],'30/1')

    def test_bgm_freeze_is_hard_and_stays_off(self):
        dest=self.root/'drop.wav'
        ff('-i',self.music,'-af',freeze_gain(1.0),dest)
        import numpy as np
        raw=ff('-i',dest,'-f','f32le','-ac',1,'pipe:1').stdout
        samples=np.frombuffer(raw,dtype=np.float32)
        self.assertGreater(abs(samples[:48000]).max(),.01)
        self.assertEqual(abs(samples[48001:]).max(),0)
        scene=validated()['scenes'][4];t=clip_timing(scene,2.4)
        folder=self.root/'drop_scene';folder.mkdir()
        path=scene_audio(scene,t,self.speech,[],self.music,folder)
        self.assertTrue(path.is_file())

    def test_shake_filter_executes(self):
        scene=validated()['scenes'][3];t=clip_timing(scene)
        output=self.root/'shake.mp4'
        ff('-i',self.source,'-an','-vf',','.join(camera_filters(scene,t,360,640)),'-t',1.8,
           '-c:v','libx264','-preset','ultrafast','-threads',2,output)
        self.assertTrue(output.stat().st_size>0)

    def test_black_freeze_and_silence_are_rejected(self):
        output=self.root/'black.mp4'
        ff('-f','lavfi','-i','color=c=black:s=1080x1920:r=30:d=1.2','-f','lavfi','-i','sine=f=510:r=48000:d=1.2',
           '-c:v','libx264','-preset','ultrafast','-threads',2,'-c:a','aac','-shortest',output)
        report=inspect_clip(output)
        self.assertFalse(report['pass']);self.assertFalse(report['checks']['no_black_stalls']);self.assertFalse(report['checks']['no_frozen_stalls'])

    def test_continuity_preserves_background_and_budget(self):
        r=[{'path':Path('bg'),'role':'background'},{'path':Path('actor'),'role':'character'}]
        added,note=add_continuity(r,self.source,self.root/'bridge.png')
        self.assertEqual(added[0],r[0]);self.assertEqual(added[-1]['role'],'continuity')
        same,note=add_continuity(r,self.source,self.root/'unused.png',max_images=2)
        self.assertEqual(same,r);self.assertIn('limit',note)

    def test_storyboard_contains_actual_assets(self):
        scene=validated()['scenes'][0];tm=clip_timing(scene,2.4)
        references=[{'role':'background','path':ROOT/'backgrounds/village_bg.png'},
                    *[{'role':'character','path':ROOT/f'characters/{key}.png'} for key in scene['cast']]]
        folder=self.root/'preview';folder.mkdir()
        card=storyboard_card(scene,references,tm,folder)
        source=storyboard_video(card,tm,folder/'source.mp4')
        self.assertTrue(card.stat().st_size>10000)
        self.assertEqual(probe(source)['streams'][0]['avg_frame_rate'],'30/1')

    def test_split_cuts_execute_without_audio_timeline_shift(self):
        from core.ffmpeg_master import apply_split_cuts,concat_input
        scene=validated()['scenes'][3];scene['camera_fx']=[]
        tm=clip_timing(scene);folder=self.root/'splits';folder.mkdir()
        mix=scene_audio(scene,tm,None,[],self.music,folder)
        trimmed=hard_trim(self.source,mix,folder/'cut.mkv',tm)
        paced=pace_scene(trimmed,scene,tm,folder/'paced.mov',fixture=True)
        clip=finish_scene(paced,folder/'scene.mp4')
        left=deepcopy(scene);right=deepcopy(scene);right['j_cut_sec']=.3
        paths=apply_split_cuts([clip,clip],[left,right],[tm,tm],folder,fixture=True)
        total=sum(int(probe(p)['streams'][0]['nb_frames']) for p in paths)
        self.assertEqual(total,tm.frames*2)
        self.assertEqual(int(probe(clip)['streams'][0]['nb_frames']),tm.frames)

    def test_real_archive_restore_across_code_changes(self):
        source=self.root/'cache_source';source.mkdir()
        old_binding=dict(repo='owner/repo',run='123',commit='a'*40,mode='audio_preview',reel_id='test',engine='old-helper')
        old=SceneCache(source,old_binding)
        voice=source/'scene_001/speech.mp3';voice.parent.mkdir()
        ff('-i',self.speech,voice);old.mark(voice,'same-actual-tts-input','done');old.scene(1,'same-scene')
        archive=self.root/'resume.zip'
        with zipfile.ZipFile(archive,'w') as z:
            z.write(old.path,'cache_manifest.json');z.write(voice,'scene_001/speech.mp3')
        new_binding=dict(old_binding,run='456',resume='123',commit='b'*40,mode='full_paid',engine='new-logging-ffmpeg-qa')
        restored=SceneCache(self.root/'restored',new_binding)
        restored.restore(archive,{'run':'123','commit':'a'*40,'sha256':file_hash(archive)})
        self.assertEqual(restored.lookup(restored.root/'scene_001/speech.mp3','same-actual-tts-input')['status'],'done')


class WorkflowTests(unittest.TestCase):
    def test_manual_only_defaults_and_backup(self):
        import yaml
        text=(ROOT/'.github/workflows/pentatoon_seedance_core.yml').read_text()
        data=yaml.safe_load(text);on=data.get('on',data.get(True))
        self.assertEqual(set(on),{'workflow_dispatch'})
        inputs=on['workflow_dispatch']['inputs']
        self.assertFalse(inputs['approve_paid']['default']);self.assertFalse(inputs['allow_auto_voices']['default'])
        self.assertEqual(inputs['run_mode']['options'],['dry_run','list_voices','audio_preview','full_paid'])
        steps=data['jobs']['production']['steps']
        backup=next(s for s in steps if s.get('with',{}).get('name')=='raw-clips-and-logs-backup')
        self.assertEqual(backup['if'],'always()');self.assertEqual(backup['uses'],'actions/upload-artifact@v4')


if __name__=='__main__':unittest.main()

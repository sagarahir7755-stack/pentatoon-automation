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
from core.script_validator import validate_script,lint_prompt,phonetic_text,validate_retention,assert_visual_only
from core.camera_director import validate_camera,LENSES,SAFE_ZONE
from core.prompt_compiler import compile_seedance_prompt,character_dna,DNA_FALLBACK,DEFAULT_LIGHTING
from core.motion_rules import motion_direction,speed_for,validate_motion
from core.audio_engine import AudioEngine,trim_speech,normalize_dialogue,voice_quality_gate,voice_settings,list_voices,EMOTIONS
from core.voice_registry import resolve_voice
from core.lipsync_engine import clip_timing,lipsync_payload,hard_trim,face_hygiene
from core.cache_manager import SceneCache,scene_input_hash,SFXCache
from core.seedance_client import FalClient,route,add_continuity
from core.ffmpeg_master import (scene_audio,pace_scene,finish_scene,build_audio_graph,freeze_gain,
                               camera_filters,finish_reel,storyboard_card,storyboard_video,ambience_bed,
                               cinema_filters,join_fades,loudness,master_audio)
from core.qa_gate import inspect_clip,contact_sheet,run_qa,safe_zone_guides,freeze_spans

REGISTRY=read_json(ROOT/'config/voices.json')
DNA=read_json(ROOT/'config/character_dna.json')['characters']
NAMES={k:v['public_name'] for k,v in DNA.items()}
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


def extended_fixture():
    """Exercise all 15 historical beats with an in-memory cast of available PNGs."""
    story=read_json(ROOT/'reels/superglue_shahi_kursi.json')
    # The original story and its production pins remain immutable. Only this test
    # fixture is recast. All five test roles have distinct locked Hindi voices.
    story['asset_pins']={k:v for k,v in story['asset_pins'].items() if k.startswith(('backgrounds/','bgm/'))}
    text=json.dumps(story,ensure_ascii=False)
    for old,key in (('broklibadsha_old','gandurollins'),('ortanwa','taklubos'),('tublestayar','cobralee')):
        text=text.replace(old.capitalize(),NAMES[key]).replace(old,key)
    story=json.loads(text.replace('ट्यूबलेसटायर','कोबराली').replace('ब्रोकली','रोलिन'))
    for scene in story['scenes']:
        for key in scene['cast_order']:
            story['asset_pins'][DNA[key]['reference_path']]=DNA[key]['reference_sha256']
    return story


class ExtendedReelTests(unittest.TestCase):
    def reel(self):
        return extended_fixture()

    def test_extended_flag_preserves_short_defaults_and_caps(self):
        from core.script_validator import reel_limits
        self.assertEqual(reel_limits(RAW), ([4, 8], [18, 35]))
        self.assertEqual(reel_limits({'extended_reel': True}), ([4, 16], [18, 75]))
        reel=self.reel()
        result,_=validate_script(reel,NAMES)
        self.assertEqual(len(result['scenes']),15)
        for flag in (False, 'true', 1, None):
            m=deepcopy(reel);m['extended_reel']=flag
            with self.subTest(flag=flag),self.assertRaises(StudioError):validate_script(m,NAMES)
        for mutate in (lambda m:m.update(target_duration_sec=75.01),
                       lambda m:m.update(scenes=m['scenes']+[m['scenes'][0]]*2),
                       lambda m:[s.update(target_duration_sec=8) for s in m['scenes'] if s['speaker']]):
            m=deepcopy(reel);mutate(m)
            with self.assertRaises(StudioError):validate_script(m,NAMES)

    def test_extended_accepts_sixteen_scenes_and_checks_measured_limit(self):
        from core.studio_runner import assemble
        m=deepcopy(RAW);m['extended_reel']=True
        m['scenes']=[deepcopy(s) for s in RAW['scenes'][:4]+[RAW['scenes'][1]]*10+RAW['scenes'][-2:]]
        for i,s in enumerate(m['scenes'],1):
            s.update(scene_id=i,background_crop_mode='crop_a' if i%2 else 'crop_b')
        m['target_duration_sec']=sum(s['target_duration_sec'] for s in m['scenes'])
        result,_=validate_script(m,NAMES)
        self.assertEqual(len(result['scenes']),16)
        # Abort before music/video if measured speech overruns the extended cap.
        with tempfile.TemporaryDirectory() as tmp,patch('core.studio_runner.AudioEngine') as engine,patch('core.studio_runner.FalClient'):
            engine.return_value.speech.return_value=(None,6.0)
            engine.return_value.effects.return_value=[]
            with self.assertRaisesRegex(StudioError,'Measured reel outside 18–75'):
                assemble(validate_script(self.reel(),NAMES)[0],REGISTRY,Path(tmp),SceneCache(Path(tmp)),preview=True)
            engine.return_value.music.assert_not_called()

    def test_extended_keeps_cinema_and_language_guards(self):
        for mutate in (lambda m:m['scenes'][0].update(allow_fourth_wall=True),
                       lambda m:m['scenes'][0].update(visual_prompt='Too short'),
                       lambda m:m['scenes'][0].update(tts_text='unmapped latin speech'),
                       lambda m:m['scenes'][0].update(camera_fx=[]),
                       lambda m:m['scenes'][0].update(shot_type='side_profile_track'),
                       lambda m:m['scenes'][0].update(lighting_lock='changed lighting'),
                       lambda m:m['scenes'][0].update(visual_prompt='A quoted spoken line "hello there" '+m['scenes'][0]['visual_prompt'])):
            m=self.reel();mutate(m)
            with self.assertRaises(StudioError):validate_script(m,NAMES)

    def test_extended_chase_tag_requires_preceding_payoff(self):
        m=self.reel();m['scenes'][-2]['archetype']='dialogue'
        with self.assertRaisesRegex(StudioError,'payoff'):validate_script(m,NAMES)
        m=self.reel();m['scenes'][-1]['loop_to_scene']=2
        with self.assertRaisesRegex(StudioError,'loop_to_scene'):validate_script(m,NAMES)

    def test_three_character_chase_stays_bounded(self):
        m,_=validate_script(self.reel(),NAMES);scene=m['scenes'][-1]
        for update in ({'pursuers':['romanbhau']},{'runner':'romanbhau'},
                       {'speaker':'romanbhau'},{'target_duration_sec':3.3},
                       {'shot_type':'medium_two_shot'},{'_extended_reel':False}):
            s=deepcopy(scene);s.update(update)
            with self.assertRaises(StudioError):validate_motion(s)
        self.assertEqual(speed_for(scene),1.20)
        self.assertIn('ZERO smiling',motion_direction(scene))

    def test_solo_prop_slapstick_and_active_reveal_are_explicit(self):
        for sid,field in ((9,'active_motion'),(13,'slapstick_mode'),(13,'contact_prop')):
            m=self.reel();m['scenes'][sid-1].pop(field)
            with self.assertRaises(StudioError):validate_script(m,NAMES)
        m,_=validate_script(self.reel(),NAMES)
        self.assertIn('One-character prop gag',motion_direction(m['scenes'][12]))
        self.assertIn('CONTINUOUS ACTIVE PROP',motion_direction(m['scenes'][8]))

    def test_reblocking_requires_prior_slots_and_same_camera_side(self):
        for mutate in (lambda s:s.pop('blocking_transition'),
                       lambda s:s['blocking_transition'].update(camera_side='opposite'),
                       lambda s:s['blocking_transition'].update(from_positions={}),
                       lambda s:s.update(continuity_from_prev=True)):
            m=self.reel();mutate(m['scenes'][7])
            with self.assertRaises(StudioError):validate_script(m,NAMES)

    def test_five_distinct_locked_hindi_ids_and_aliases(self):
        expected={'romanbhau':('Romanbhau','qDuRKMlYmrm8trt5QyBn'),
                  'gandurollins':('Rollin','8vqXJx9Riwp7L4KLhsU3'),
                  'solocholo':('Solocholo','3AMU7jXQuQa3oRvRqUmb'),
                  'taklubos':('Taklubos','fRV3NpXPa1DGVnFs6Dg5'),
                  'cobralee':('Cobralee','7b9mYhmnp0y2qSH1FnBL')}
        chosen=voice_quality_gate(self.reel()['scenes'],REGISTRY,allow_auto_voices=False)
        self.assertEqual(set(chosen),set(expected))
        self.assertEqual(len({r['voice_id'] for r in chosen.values()}),5)
        for key,(alias,vid) in expected.items():
            for selector in (key,alias):
                row=resolve_voice(REGISTRY,selector)
                self.assertEqual((row['voice_id'],row['language'],row['voice_lock']),(vid,'hi','manual'))
                self.assertTrue(row['approved_for_hindi'])

    def test_live_catalog_validates_all_reel_speakers_with_exact_case(self):
        # IDs below are the exact case-sensitive values observed in the account's
        # read-only /v1/voices response; no provider request occurs in this test.
        account_ids={
            '7b9mYhmnp0y2qSH1FnBL','fRV3NpXPa1DGVnFs6Dg5',
            'qDuRKMlYmrm8trt5QyBn','zUHCtP98Sw6rpaa1NEwZ',
            'YkAJCvEzSQvG7K2YK9kx','8vqXJx9Riwp7L4KLhsU3',
            '3AMU7jXQuQa3oRvRqUmb','oHxj8sUpVpscBK7Mmroq',
            '6MoEUz34rbRrmmyxgRm4','vn4e1QbAEOawHqqSIJvz',
            'JG3V6gojK42M5cRu9q07','ni6cdqyS9wBvic5LPA7M',
            'U5UXnPygDjprjuoeZRK4',
        }
        live=[{'voice_id':vid,'name':'Approved Hindi'} for vid in account_ids]
        # The fixture is a historical account snapshot, not proof that newly
        # owner-approved automatic profiles appear in the live account.
        historical_voices = {'broklibadsha', 'cobralee', 'gandurollins', 'kodibhai',
                             'romanbhau', 'solocholo', 'taklubos', 'broklibadsha_old',
                             'chachachaboss', 'ortanwa', 'ripmami', 'sinabhai',
                             'tiffinwali', 'tublestayar'}
        locked = [REGISTRY['voices'][key] for key in historical_voices]
        locked += [row for row in REGISTRY['voice_profiles'].values()
                   if row.get('voice_lock') == 'manual' and row.get('language') == 'hi']
        self.assertTrue(all(row['voice_id'] in account_ids for row in locked))
        reel=self.reel(); chosen=voice_quality_gate(reel['scenes'],REGISTRY,live=live)
        self.assertEqual(len(chosen),5)
        self.assertEqual(len({row['voice_id'] for row in chosen.values()}),5)
        self.assertEqual(chosen['taklubos']['voice_id'],'fRV3NpXPa1DGVnFs6Dg5')
        bad=deepcopy(REGISTRY)
        bad['voices']['taklubos']['voice_id']='FRV3NpXPa1DGVnFs6Dg5'
        with self.assertRaisesRegex(StudioError,
                r'voices\.taklubos\.voice_id=FRV3NpXPa1DGVnFs6Dg5'):
            voice_quality_gate(reel['scenes'],bad,live=live)

    def test_reel_delivery_uses_existing_public_name_contract(self):
        from core.studio_runner import delivery_manifest
        import telegram_delivery_v21 as telegram
        m,_=validate_script(self.reel(),NAMES)
        titles=telegram.minimal_titles(delivery_manifest(m,REGISTRY))
        self.assertEqual(titles,m['telegram_titles'])
        self.assertEqual(titles[0],m['title'])

    def test_extended_routing_sfx_dedup_and_whip_cut(self):
        m,_=validate_script(self.reel(),NAMES)
        for s in m['scenes']:
            self.assertEqual('/fast/' in route(s),s['scene_id'] in (10,15))
        for sid in (9,12):
            self.assertEqual(len(m['scenes'][sid-1]['resolved_sfx']),1)
            self.assertTrue(m['scenes'][sid-1]['resolved_sfx'][0]['freeze_drop'])
        self.assertIn({'type':'whip_cut'},m['scenes'][13]['camera_fx'])
        s=deepcopy(m['scenes'][9]);s['video_tier']='standard'
        with self.assertRaisesRegex(StudioError,'Conflicting'):route(s)

    def test_old_resume_hashes_do_not_change_for_absent_extension_fields(self):
        from core.studio_runner import scene_author_key
        fields=('characters','background','background_crop_mode','screen_positions','speaker','dialogue','tts_text',
                'visual_prompt','action_type','shot_type','emotion','voice_override','video_tier','lipsync_mode',
                'continuity_from_prev','end_tail_sec','target_duration_sec','props','resolved_props','resolved_sfx','visual_beat','lighting_lock')
        s=validated()['scenes'][0]
        old=input_hash({k:s.get(k) for k in fields})
        self.assertEqual(scene_author_key(s),old)
        s['seedance_tier']='fast'
        self.assertNotEqual(scene_author_key(s),old)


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
            'Cobralee':'7b9mYhmnp0y2qSH1FnBL', 'Tublestayar':'7b9mYhmnp0y2qSH1FnBL',
            'Taklubos':'fRV3NpXPa1DGVnFs6Dg5', 'SeenuBhai':'fRV3NpXPa1DGVnFs6Dg5',
            'Sinabhai':'fRV3NpXPa1DGVnFs6Dg5',
            'Romanbhau':'qDuRKMlYmrm8trt5QyBn', 'Broklibadsha':'qDuRKMlYmrm8trt5QyBn',
            'HariBadshah':'qDuRKMlYmrm8trt5QyBn',
            'OmiPahalwan':'zUHCtP98Sw6rpaa1NEwZ', 'Ortanwa':'zUHCtP98Sw6rpaa1NEwZ',
            'Chachachaboss':'YkAJCvEzSQvG7K2YK9kx', 'Rollin':'8vqXJx9Riwp7L4KLhsU3',
            'Kodibhai':'3AMU7jXQuQa3oRvRqUmb', 'VillageBuddy':'oHxj8sUpVpscBK7Mmroq',
            'VillageFriend':'6MoEUz34rbRrmmyxgRm4', 'DesiStoryteller':'vn4e1QbAEOawHqqSIJvz',
            'Ripmami':'JG3V6gojK42M5cRu9q07', 'Tiffinwali':'ni6cdqyS9wBvic5LPA7M',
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
                         {'romanbhau':'qDuRKMlYmrm8trt5QyBn','taklubos':'fRV3NpXPa1DGVnFs6Dg5'})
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
        reg=deepcopy(REGISTRY);reg['voices']['broklibadsha'].pop('voice_profile')
        scenes=[{'scene_id':1,'speaker':'romanbhau'},{'scene_id':2,'speaker':'broklibadsha'}]
        with self.assertRaisesRegex(StudioError,'Shared voice IDs'):voice_quality_gate(scenes,reg)
        with self.assertRaisesRegex(Invalid,'Shared voice IDs'):voices(reg)
        live=[{'voice_id':'qDuRKMlYmrm8trt5QyBn','name':'Approved Hindi'}]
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
            def fake_synthesis(route,body,path):
                ff('-f','lavfi','-i','sine=f=510:r=48000:d=2.4','-c:a','libmp3lame',path)
            with patch.object(engine,'synthesize',side_effect=fake_synthesis) as tts:
                engine.speech({'speaker':'VillageBuddy','tts_text':'बबुआ यहाँ आओ'},folder)
            self.assertEqual(tts.call_count,1)
            self.assertEqual(tts.call_args.args[0],'text-to-speech/oHxj8sUpVpscBK7Mmroq')
            self.assertAlmostEqual(read_json(folder/'speech_measurement.json')['dialogue_LUFS'],-16,delta=.6)


class CinemaPromptTests(unittest.TestCase):
    def compiled(self,scene):
        references=refs(scene)
        return compile_seedance_prompt(scene,[r['url'] for r in references],references)

    def test_all_lenses_and_mobile_safe_zones(self):
        for shot,lens in LENSES.items():
            scene=validated()['scenes'][0];scene['shot_type']=shot
            if shot=='side_profile_track':scene.update(speaker=None,lipsync_mode='off')
            text=self.compiled(scene)
            for expected in (lens,'22%–55%','bottom 22%','right 15%','central safe zone'):
                self.assertIn(expected,text)

    def test_global_lighting_default_and_override_rejection(self):
        raw=deepcopy(RAW);raw.pop('lighting_lock')
        scenes=validate_script(raw,NAMES)[0]['scenes']
        self.assertTrue(all(DEFAULT_LIGHTING in self.compiled(s) for s in scenes))
        raw['lighting_lock']='Cool clear village morning, consistent blue shadows and bright daylight'
        scenes=validate_script(raw,NAMES)[0]['scenes']
        self.assertTrue(all(raw['lighting_lock'] in self.compiled(s) for s in scenes))
        raw['scenes'][1]['lighting_lock']='Different night lighting across this scene'
        with self.assertRaisesRegex(StudioError,'lighting'):validate_script(raw,NAMES)

    def test_visual_prompt_blocks_dialogue_quotes_and_fragments(self):
        scene=validated()['scenes'][0]
        for text in (scene['dialogue'],scene['tts_text'],'Romanbhau says: hello there',
                     'He points and says “hello there”.',"He replies 'hello there'."):
            with self.assertRaises(StudioError):assert_visual_only(text,scene)
        scene['visual_prompt']+=' '+scene['dialogue']
        with self.assertRaisesRegex(StudioError,'Dialogue'):self.compiled(scene)
        for s in validated()['scenes']:
            text=self.compiled(s)
            if s.get('dialogue'):self.assertNotIn(s['dialogue'],text)
            if s.get('tts_text'):self.assertNotIn(s['tts_text'],text)

    def test_lipsync_face_hygiene_and_profile_rejection(self):
        scene=validated()['scenes'][0]
        for mode in ('v3','v2_pro'):
            scene['lipsync_mode']=mode;text=self.compiled(scene)
            for word in ('3/4 front','mouth NEVER blocked','mouths firmly closed','no exaggerated open-cavern'):
                self.assertIn(word,text)
            scene['shot_type']='side_profile_track'
            with self.assertRaisesRegex(StudioError,'90-degree'):lipsync_payload(scene,'v','a')
            scene['shot_type']='medium_two_shot'
        scene['lipsync_mode']='off';self.assertEqual(face_hygiene(scene),'')

    def test_emotion_visual_sync_never_enters_tts_settings(self):
        scene=validated()['scenes'][0]
        for emotion,preset in EMOTIONS['presets'].items():
            scene['emotion']=emotion
            self.assertIn(preset['visual_acting'],self.compiled(scene))
            self.assertEqual(set(voice_settings(scene)),set(EMOTIONS['defaults']))

    def test_dna_inventory_anchors_and_safe_fallback(self):
        dna=read_json(ROOT/'config/character_dna.json')['characters']
        active=read_json(ROOT/'characters_manifest.json')['characters']
        self.assertEqual(set(dna),{row['name'] for row in active})
        for row in active:
            key=row['name']
            self.assertEqual(dna[key]['reference_sha256'],row['sha256'])
            self.assertEqual(dna[key]['reference_path'],row['path'])
        self.assertIn('flame-pattern mask',character_dna('cobralee'))
        self.assertEqual(character_dna('future_character'),DNA_FALLBACK)
        text=self.compiled(validated()['scenes'][0])
        for token in ('CHARACTER DNA','5-finger cartoon grip','ZERO speech bubbles','ZERO gibberish letters','ZERO watermarks'):
            self.assertIn(token,text)

    def test_live_assets_and_performance_directions_are_complete(self):
        from core.legacy_seedance import voices, slug, character_path, Invalid
        from pentatoon_v2_extensions import CHARACTER_CONTRAST_LOCKS
        import asset_catalog
        actual={p.stem for p in (ROOT/'characters').glob('*.png')}
        profiles=read_json(ROOT/'character_profiles.json')['characters']
        self.assertEqual(len(actual),30)
        for table in (DNA,profiles,voices(REGISTRY),asset_catalog.CHARACTERS,CHARACTER_CONTRAST_LOCKS):
            self.assertEqual(set(table),actual)
        for key,row in DNA.items():
            self.assertEqual(character_path(slug(key+'.png')),ROOT/row['reference_path'])
            self.assertEqual(file_hash(character_path(key)),row['reference_sha256'])
            self.assertEqual(row['public_name'],REGISTRY['voices'][key]['public_name'])
            for cue in ('hats','caps','glasses','wardrobe swaps'):
                self.assertIn(cue,row['visual_dna'])
            for cue in ('pitch','age','energy','pace','Hindi','Bhojpuri'):
                self.assertIn(cue,row['voice_dna'])
        active_only={**REGISTRY,'voices':{k:REGISTRY['voices'][k] for k in actual}}
        self.assertEqual(voices(active_only),voices(REGISTRY))
        for key in REGISTRY['voices'].keys()-actual:
            with self.assertRaises(Invalid):slug(key)
            with self.assertRaises(Invalid):character_path(key)

    def test_each_background_has_one_reviewed_lighting_tag(self):
        tags=read_json(ROOT/'config/background_lighting.json')
        self.assertEqual(set(tags),{p.name for p in (ROOT/'backgrounds').glob('*.png')})
        self.assertEqual(tags['village_bg2.png'],'sunset')
        self.assertEqual(tags['village_bg7.png'],'late_afternoon')
        self.assertEqual(sum(v=='midday' for v in tags.values()),5)

    def test_retention_estimate_and_measured_gate(self):
        scene=validated()['scenes'][0];scene['camera_fx']=[]
        with self.assertRaisesRegex(StudioError,'3.5s'):validate_retention(scene,3.51)
        warnings=[];validate_retention(scene,3.4,warnings);self.assertIn('punch_in',warnings[0])
        for kind in ('punch_in','dramatic_zoom'):
            scene['camera_fx']=[{'type':kind}];validate_retention(scene,5)
        scene.update(camera_fx=[],action_type='walk');validate_retention(scene,5)
        raw=deepcopy(RAW);raw['scenes'][0]['camera_fx']=[]
        with self.assertRaisesRegex(StudioError,'3.5s'):validate_script(raw,NAMES)

    def test_short_waist_up_chase_and_hook_stinger(self):
        scene=validated()['scenes'][3]
        scene.update(action_type='chase',shot_type='side_profile_track',runner='taklubos',travel_direction='left_to_right',target_duration_sec=2)
        validate_motion(scene);self.assertEqual(clip_timing(scene).native_trim_sec,2)
        self.assertIn('waist-up / three-quarter',motion_direction(scene))
        self.assertIn('natural weight distribution',motion_direction(scene))
        scene['target_duration_sec']=3.3
        with self.assertRaisesRegex(StudioError,'3.2s'):validate_motion(scene)
        first=validated()['scenes'][0]
        self.assertEqual([c['at_sec'] for c in first['resolved_sfx'] if c.get('hook_stinger')],[0])
        raw=deepcopy(RAW);raw.pop('hook_stinger_sfx')
        self.assertFalse(validate_script(raw,NAMES)[0]['scenes'][0]['resolved_sfx'])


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

    def test_sixty_ms_tail_margin_and_speaker_loudness_match(self):
        import numpy as np
        source=self.root/'breath.wav';clean=self.root/'breath_clean.wav'
        ff('-i',self.speech,'-af','adelay=300,apad=pad_dur=0.5',source)
        trim_speech(source,clean)
        raw=ff('-i',clean,'-f','f32le','-ac',1,'pipe:1').stdout
        samples=np.frombuffer(raw,dtype=np.float32)
        tail=(len(samples)-1-np.flatnonzero(abs(samples)>0.0001)[-1])/48000
        self.assertGreaterEqual(tail,.05);self.assertLessEqual(tail,.08)
        levels=[]
        for tag,gain in (('quiet',.3),('loud',2)):
            src=self.root/(tag+'.wav');dest=self.root/(tag+'_matched.wav')
            ff('-i',self.speech,'-af',f'volume={gain}',src)
            info=normalize_dialogue(src,dest);levels.append(float(info['input_i']))
            self.assertAlmostEqual(duration(src),duration(dest),delta=1/48000)
            self.assertAlmostEqual(levels[-1],-16,delta=.6)
        self.assertLess(abs(levels[0]-levels[1]),.4)

    def test_short_peak_limited_mp3_uses_atomic_loudness_recovery(self):
        source=self.root/'dynamic_1p5.mp3';dest=self.root/'dynamic_matched.mp3'
        ff('-f','lavfi','-i','sine=frequency=510:sample_rate=44100:duration=1.5',
           '-af',"volume=0.08,volume=20:enable='between(t,0.7,0.74)'",
           '-ar','44100','-c:a','libmp3lame','-b:a','128k',source)
        info=normalize_dialogue(source,dest)
        self.assertGreaterEqual(float(info['input_i']),-17)
        self.assertLessEqual(float(info['input_i']),-15)
        self.assertEqual(next(s for s in probe(dest)['streams'] if s['codec_type']=='audio')['codec_name'],'mp3')
        self.assertTrue(dest.stat().st_size>1000)
        self.assertFalse(list(self.root.glob('.dialogue-*')))

    def test_spiky_dialogue_warns_with_measured_levels_when_recovery_is_limited(self):
        source=self.root/'spiky_dialogue.mp3';dest=self.root/'spiky_dialogue_matched.wav'
        ff('-f','lavfi','-i','sine=frequency=510:sample_rate=44100:duration=1.5',
           '-af',"volume=0.01,volume=100:enable='between(t,0.7,0.72)'",
           '-ar','44100','-c:a','libmp3lame',source)
        with patch('builtins.print') as log:measured=normalize_dialogue(source,dest)
        self.assertGreater(dest.stat().st_size,1000)
        message=' '.join(str(call.args[0]) for call in log.call_args_list)
        self.assertIn('WARN Dialogue loudness matching failed:',message)
        self.assertIn(f'{float(measured["input_i"]):.2f} LUFS',message)
        self.assertIn(f'{float(measured["input_tp"]):.2f} dBTP',message)

    def test_quiet_peak_limited_master_boost_and_audio_only_qa_warning(self):
        source=self.root/'quiet_master_source.wav';dest=self.root/'quiet_master.m4a'
        ff('-f','lavfi','-i','sine=frequency=210:sample_rate=48000:duration=2.8',
           '-af',"volume=0.04,volume=80:enable='between(t,1.0,1.04)'",'-ac',2,source)
        self.assertLess(float(loudness(source)['input_i']),-20)
        matched=master_audio(source,dest)
        self.assertTrue(-15.5<=float(matched['input_i'])<=-12.5)
        self.assertLessEqual(float(matched['input_tp']),-.8)
        quiet_video=self.root/'quiet_audio_qa.mp4'
        ff('-f','lavfi','-i','testsrc2=s=360x640:r=30:d=1.6',
           '-f','lavfi','-i','sine=frequency=510:sample_rate=48000:duration=1.6',
           '-af','volume=0.04','-c:v','libx264','-preset','ultrafast','-threads',2,
           '-c:a','aac',quiet_video)
        with patch('builtins.print') as log:report=inspect_clip(quiet_video,expected_dimensions=(360,640))
        self.assertFalse(report['checks']['integrated_loudness'])
        self.assertTrue(report['pass'])
        self.assertTrue(all(value for key,value in report['checks'].items()
                            if key not in ('integrated_loudness','true_peak')))
        message=' '.join(str(call.args[0]) for call in log.call_args_list)
        self.assertIn('WARN',message)
        self.assertIn(f'{report["LUFS"]:.2f} LUFS',message)
        self.assertIn(f'{report["dBTP"]:.2f} dBTP',message)

    def test_superglue_audio_preview_real_ffmpeg_end_to_end(self):
        """Only ElevenLabs I/O is replaced; all FFmpeg, cards, mixing and QA run."""
        from core.studio_runner import validate,assemble
        from core.legacy_seedance import inventory
        import shutil
        manifest=extended_fixture()
        reel,_=validate(manifest,REGISTRY,inventory(False))
        with tempfile.TemporaryDirectory(prefix='pentatoon_preview_') as tmp:
            root=Path(tmp);cache=SceneCache(root)
            ordinary=root/'speech_ordinary.mp3';short=root/'speech_short.mp3'
            for path,seconds in ((ordinary,2.7),(short,1.5)):
                ff('-f','lavfi','-i',f'sine=frequency=510:sample_rate=44100:duration={seconds}',
                   '-af','volume=0.08','-ar','44100','-c:a','libmp3lame','-b:a','128k',path)
            def network_only(method,url,**kwargs):
                self.assertEqual(method,'POST')
                target=Path(kwargs['target'])
                if 'text-to-speech/' in url:
                    shutil.copyfile(short if target.parent.name=='scene_013' else ordinary,target)
                else:
                    seconds=float(kwargs['payload']['duration_seconds'])
                    ff('-f','lavfi','-i',f'sine=frequency=1100:sample_rate=44100:duration={seconds}',
                       '-af','volume=0.08','-ar','44100','-c:a','libmp3lame','-b:a','128k',target)
                return True
            with patch.dict(os.environ,{'ELEVENLABS_API_KEY':'offline-test-only'}),\
                 patch('core.audio_engine.request',side_effect=network_only) as provider:
                final,report=assemble(reel,REGISTRY,root,cache,preview=True,
                                      sfx_cache_root=root/'isolated_sfx_cache')
            self.assertTrue(final.is_file() and final.stat().st_size>100_000)
            self.assertTrue(report['pass'],report)
            self.assertEqual(len(list(root.glob('scene_*/speech_matched.wav'))),14)
            self.assertTrue((root/'audio_qa.json').is_file())
            self.assertTrue((root/'qa_contact_sheet.jpg').is_file())
            self.assertGreater(provider.call_count,14)

    def test_seamless_ambience_is_small_and_deterministic(self):
        import numpy as np
        first=ambience_bed(self.root/'amb1');second=ambience_bed(self.root/'amb2')
        self.assertLess(first.stat().st_size,150000);self.assertEqual(file_hash(first),file_hash(second))
        raw=ff('-i',first,'-f','f32le','-ac',1,'pipe:1').stdout
        a=np.frombuffer(raw,dtype=np.float32)
        self.assertAlmostEqual(duration(first),2,delta=.001)
        self.assertLess(abs(a[0]-a[-1]),np.quantile(abs(np.diff(a)),.99)*1.2)

    def test_sidechain_music_recovers_and_ambience_survives_freeze(self):
        import numpy as np
        scene=validated()['scenes'][0];scene['end_tail_sec']=1.8;t=clip_timing(scene,2.4)
        folder=self.root/'sidechain';folder.mkdir()
        scene_audio(scene,t,self.speech,[],self.music,folder)
        raw=ff('-i',folder/'program_mix.wav','-f','f32le','-ac',1,'pipe:1').stdout
        a=np.frombuffer(raw,dtype=np.float32)
        def level(start,end):
            cut=a[round(start*48000):round(end*48000)]
            return abs(np.mean(cut*np.exp(-2j*np.pi*210*np.arange(len(cut))/48000)))
        self.assertGreater(level(3.2,3.6),1.5*level(1,2))
        scene.update(speaker=None,action_type='reaction',target_duration_sec=3,bgm_freeze_drop={'at_sec':1})
        t=clip_timing(scene);drop=self.root/'ambient_drop';drop.mkdir()
        scene_audio(scene,t,None,[],self.music,drop)
        program=np.frombuffer(ff('-i',drop/'program_mix.wav','-f','f32le','-ac',1,'pipe:1').stdout,dtype=np.float32)
        mixed=np.frombuffer(ff('-i',drop/'native_mix.wav','-f','f32le','-ac',1,'pipe:1').stdout,dtype=np.float32)
        self.assertEqual(abs(program[48010:]).max(),0)
        self.assertGreater(np.sqrt(np.mean(mixed[50000:]**2)),0.00001)

    def test_program_microfades_have_zero_click_endpoints(self):
        import numpy as np
        path=self.root/'faded.wav'
        ff('-i',self.speech,'-af',join_fades(2.4),'-c:a','pcm_f32le',path)
        a=np.frombuffer(ff('-i',path,'-f','f32le','-ac',1,'pipe:1').stdout,dtype=np.float32)
        self.assertLess(abs(a[0]),1e-6);self.assertLess(abs(a[-1]),.0002)
        self.assertGreater(abs(a[500:1000]).max(),.01)

    def test_sfx_prompt_cache_reuses_without_second_request(self):
        import shutil
        root=self.root/'sfx_hit';root.mkdir();seed=root/'seed.mp3';ff('-i',self.speech,'-t',.5,seed)
        body={'text':'One brief comic pop, no voice.','duration_seconds':.5,'model_id':'eleven_text_to_sound_v2'}
        def response(*args,**kwargs):shutil.copyfile(seed,kwargs['target']);return True
        with patch('core.audio_engine.ROOT',root),patch.dict(os.environ,{'ELEVENLABS_API_KEY':'mock'}),\
             patch('core.audio_engine.request',side_effect=response) as request:
            for name in ('run_a','run_b'):
                cache=SceneCache(root/name);folder=cache.root/'scene_001';folder.mkdir()
                AudioEngine(cache,REGISTRY).cached_effect(body,folder/'effect_0.mp3')
                self.assertEqual(file_hash(folder/'effect_0.mp3'),file_hash(seed))
                self.assertTrue(list((cache.root/'sfx_cache').glob('*.json')))
            self.assertEqual(request.call_count,1)
        shared=SFXCache(root/'assets/sfx_cache')
        self.assertIsNone(shared.lookup({**body,'duration_seconds':.75}))
        restored=SFXCache(root/'new_cache',root/'run_b/sfx_cache')
        self.assertEqual(file_hash(restored.lookup(body)),file_hash(seed))

    def test_sfx_ambiguous_and_corrupt_cache_never_bill(self):
        root=self.root/'sfx_pending';root.mkdir();cache=SceneCache(root/'run');folder=cache.root/'scene_001';folder.mkdir()
        body={'text':'One short footstep in dry dirt.','duration_seconds':.5,'model_id':'eleven_text_to_sound_v2'}
        shared=SFXCache(root/'assets/sfx_cache');shared.mark(body,'submitting')
        with patch('core.audio_engine.ROOT',root),patch('core.audio_engine.request') as request:
            with self.assertRaisesRegex(StudioError,'charge/refusal'):
                AudioEngine(cache,REGISTRY).cached_effect(body,folder/'effect_0.mp3')
            request.assert_not_called()
        seed=root/'seed.mp3';ff('-i',self.speech,'-t',.5,seed);shared.mark(body,'done',seed)
        (shared.root/(shared.key(body)+'.mp3')).write_bytes(b'corrupt')
        with self.assertRaisesRegex(StudioError,'integrity'):shared.lookup(body)

    def test_texture_toggle_and_grain_does_not_hide_freeze(self):
        self.assertEqual(cinema_filters(False),[])
        self.assertIn('noise=alls=3:allf=t',cinema_filters(True));self.assertIn('vignette=PI/6',cinema_filters(True))
        path=self.root/'grain_freeze.mp4'
        ff('-f','lavfi','-i','color=c=orange:s=360x640:r=30:d=1.2','-f','lavfi','-i','sine=f=510:r=48000:d=1.2',
           '-vf',','.join(cinema_filters()),'-c:v','libx264','-preset','ultrafast','-threads',2,'-c:a','aac',path)
        result=inspect_clip(path,expected_dimensions=(360,640))
        self.assertFalse(result['checks']['no_frozen_stalls']);self.assertGreater(result['max_frozen_sec'],.7)
        self.assertTrue(result['checks']['av_sync'])
        self.assertEqual(freeze_spans('freeze_start: 0.2\nfreeze_end: 0.9',1.2),[.7])

    def test_av_duration_mismatch_is_rejected(self):
        path=self.root/'av_mismatch.mp4'
        ff('-f','lavfi','-i','testsrc2=s=360x640:r=30:d=1','-f','lavfi','-i','sine=f=510:r=48000:d=1.3',
           '-c:v','libx264','-preset','ultrafast','-threads',2,'-c:a','aac',path)
        report=inspect_clip(path,expected_dimensions=(360,640))
        self.assertFalse(report['checks']['av_sync']);self.assertGreater(report['av_sync_delta_sec'],.08)

    def test_contact_guides_do_not_touch_safe_face_interior(self):
        from PIL import Image
        frame=Image.new('RGB',(360,640),(80,90,100));guided=safe_zone_guides(frame)
        self.assertEqual(guided.getpixel((180,180)),frame.getpixel((180,180)))
        self.assertNotEqual(guided.getpixel((340,600)),frame.getpixel((340,600)))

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
        from PIL import Image
        with Image.open(folder/'cover_frame.jpg') as image:self.assertEqual(image.size,(1080,1920))
        self.assertIn('cover_frame',report);self.assertEqual(report['safe_zone_guides'],SAFE_ZONE)
        self.assertLessEqual(report['master']['av_sync_delta_sec'],.08)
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
        body={'text':'One original comic foley tone.','duration_seconds':2.4,'model_id':'eleven_text_to_sound_v2'}
        shared=SFXCache(self.root/'archive_foley',source/'sfx_cache');shared.mark(body,'done',voice)
        archive=self.root/'resume.zip'
        with zipfile.ZipFile(archive,'w') as z:
            z.write(old.path,'cache_manifest.json');z.write(voice,'scene_001/speech.mp3')
            for path in (source/'sfx_cache').iterdir():z.write(path,'sfx_cache/'+path.name)
        new_binding=dict(old_binding,run='456',resume='123',commit='b'*40,mode='full_paid',engine='new-logging-ffmpeg-qa')
        restored=SceneCache(self.root/'restored',new_binding)
        restored.restore(archive,{'run':'123','commit':'a'*40,'sha256':file_hash(archive)})
        self.assertEqual(restored.lookup(restored.root/'scene_001/speech.mp3','same-actual-tts-input')['status'],'done')
        reused=SFXCache(self.root/'archive_foley_restored',restored.root/'sfx_cache')
        self.assertEqual(file_hash(reused.lookup(body)),file_hash(voice))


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
        sfx=[s for s in steps if s.get('with',{}).get('path')=='assets/sfx_cache']
        self.assertEqual({s['uses'] for s in sfx},{'actions/cache/restore@v4','actions/cache/save@v4'})
        final=next(s for s in steps if s.get('id')=='final_artifact')
        self.assertIn('cover_frame.jpg',final['with']['path'])


if __name__=='__main__':unittest.main()

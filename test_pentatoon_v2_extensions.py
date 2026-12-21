import unittest
import tempfile
from pathlib import Path
from PIL import Image
import pentatoon_v2_extensions as e

class Extensions(unittest.TestCase):
    def scene(self,n):
        names=[str(i) for i in range(n)]
        return dict(visible=names,seconds=3,shot_type='GROUP_3_4' if n>2 else ('REACTION_SOLO' if n==1 else 'REACTION_DOUBLE'),continuity=dict(sides=dict(zip(names,e.SLOTS)),kind='reaction'),prompt='staggered 9:16 no overlap max-1 active speaker mouths firmly closed',dialogue_turns=[])
    def test_zoom(self):
        for n,mode in [(1,'REACTION_ZOOM_IN'),(2,'REACTION_ZOOM_OUT')]:
            s=self.scene(n); s['camera_zoom_mode']=mode
            self.assertTrue(e.validate(s,s['visible']))
            self.assertIn('setsar=1',e.zoom_filter(s,72,1))
    def test_trim(self):
        s=self.scene(1); s['trim_target_seconds']=2.5
        self.assertEqual(e.parts(s,[(0,72,72)]),[(0,60,60)])
        self.assertEqual(e.reaction_duration(3.2),5)
    def test_pack(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); roster={}
            for i in range(4):
                p=root/f'{i}.png'; Image.new('RGBA',(80,160),(i*50,0,0,255)).save(p); roster[str(i)]=p
            for n in (3,4):
                refs=e.pack(self.scene(n),roster,root/'bg.png',root)
                self.assertEqual(len(refs),2)
                with Image.open(refs[0]) as im: self.assertEqual(im.size,(1080,1920))
    def test_five(self):
        with self.assertRaises(ValueError): e.validate(self.scene(5),list('01234'))
    def test_legacy(self):
        s=self.scene(2); del s['shot_type']
        self.assertTrue(e.validate(s,s['visible']))
        self.assertIsNone(e.zoom_filter(s,72,1))
        self.assertEqual(e.parts(s,[(0,72,72)]),[(0,72,72)])


class Quality18(unittest.TestCase):
    def scene(self, visible, number=1, kind='dialogue', angle='CENTER_WIDE'):
        sides=dict(zip(visible,('LEFT','RIGHT'))) if len(visible)<=2 else dict(zip(visible,e.SLOTS))
        return dict(number=number,visible=visible,seconds=5,continuity=dict(sides=sides,kind=kind,stage='village'),
                    prompt='No camera stare. Original approved prompt.',dialogue_turns=[],background_angle=angle)

    def story(self,*scenes):
        return dict(reel=18,cast=['gandurollins','romanbhau','tinbambroz'],scenes=list(scenes))

    def validate(self,story):
        return e.validate_quality18(story,e.CHARACTER_CONTRAST_LOCKS)

    def test_equal_crown_boot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); paths=[]; colors=[(255,0,0,255),(0,255,0,255),(0,0,255,255)]
            for i,(w,h) in enumerate([(40,100),(70,130),(80,220)]):
                im=Image.new('RGBA',(200,300),(0,0,0,0))
                im.paste(colors[i],(10+i*10,20+i*20,10+i*10+w,20+i*20+h))
                p=root/f'{i}.png'; im.save(p); paths.append(p)
            sheet,height,baseline=e.equal_height_sheet(paths)
            for i,color in enumerate(colors):
                slot=sheet.crop((360*i,0,360*(i+1),1920))
                # The fixture is a solid colored rectangle; isolate exact RGB pixels.
                ys=[y for y in range(1920) if slot.getpixel((180,y))==color[:3]]
                self.assertEqual((min(ys),max(ys)+1),(baseline-height,baseline))
            opaque=root/'opaque.png'; Image.new('RGB',(100,200),'white').save(opaque)
            with self.assertRaises(ValueError): e.subject_crop(opaque)
            self.assertEqual(e.subject_crop(opaque,[10,20,90,180]).size,(80,160))

    def test_contrast_and_flat_ground(self):
        s=self.scene(['gandurollins','romanbhau'])
        self.assertTrue(self.validate(self.story(s)))
        self.assertIn('LEFT gandurollins:',s['prompt'])
        self.assertIn('NO bare torso',s['prompt'])
        self.assertIn('RIGHT romanbhau:',s['prompt'])
        self.assertIn('NO grey vest, zipper, straps',s['prompt'])
        self.assertIn(e.FLAT_GROUND,s['prompt'])
        self.assertIn('exactly once',s['prompt'])

    def test_solo_eyeline(self):
        s=self.scene(['gandurollins'])
        s.update(stage_positions={'gandurollins':'LEFT','tinbambroz':'CENTER','romanbhau':'RIGHT'},
                 eyeline_target='romanbhau',eyeline_direction='screen-LEFT')
        s['dialogue_turns']=[dict(speaker='gandurollins',text='Hello',addressee='romanbhau')]
        # Addressed character is offscreen; supply an explicitly linked adjacent reaction.
        s['offscreen_addressed_ok']=True
        a=self.scene(['romanbhau'],2,'reaction','LEFT_TREE_CROP')
        a['continuity']['sides']['romanbhau']='RIGHT'
        a.update(reacts_to_scene=1,stage_positions=s['stage_positions'],eyeline_target='gandurollins',eyeline_direction='screen-LEFT')
        a['prompt']='No camera stare. Looks screen-LEFT.'
        with self.assertRaisesRegex(ValueError,'eyeline direction'):
            self.validate(self.story(s,a))
        s['eyeline_direction']='screen-RIGHT'; s['prompt']='No camera stare. Eyes off-camera LEFT. Looks screen-RIGHT.'
        with self.assertRaisesRegex(ValueError,'contradictory solo eyeline'):
            self.validate(self.story(s,a))
        s['prompt']='No camera stare. Looks screen-RIGHT.'
        self.assertTrue(self.validate(self.story(s,a)))

    def test_canonical_group_stage(self):
        s=self.scene(['gandurollins','tinbambroz','romanbhau'])
        s['continuity']['sides']={'gandurollins':'far-left','tinbambroz':'mid-left','romanbhau':'far-right'}
        s['stage_positions']={'gandurollins':'LEFT','tinbambroz':'CENTER','romanbhau':'RIGHT'}
        self.assertTrue(self.validate(self.story(s)))

    def test_addressed_character_presence(self):
        s=self.scene(['gandurollins','romanbhau'])
        s['dialogue_turns']=[dict(speaker='romanbhau',text='Sahi kaha bambroz bhai!')]
        with self.assertRaisesRegex(ValueError,'Addressed character absent'):
            self.validate(self.story(s))
        s['offscreen_addressed_ok']=True
        a=self.scene(['tinbambroz'],2,'reaction','LEFT_TREE_CROP')
        a.update(reacts_to_scene=1,eyeline_target=None)
        self.assertTrue(self.validate(self.story(s,a)))
        self.assertEqual(e.addressed(dict(speaker='tinbambroz',text='Ee sasure rollinwa ke saath mat ghoom'),e.CHARACTER_CONTRAST_LOCKS),set())

    def test_background_crops(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); bg=root/'master.png'
            im=Image.new('RGB',(941,1672),'white')
            im.paste('red',(0,0,470,1672)); im.paste('blue',(470,0,941,1672)); im.save(bg)
            source=bg.read_bytes()
            paths=[e.background_crop(bg,mode,root) for mode in e.BG_ANGLES]
            self.assertEqual(len(set(paths)),4)
            self.assertEqual(len({p.read_bytes() for p in paths}),4)
            for p in paths:
                with Image.open(p) as img: self.assertEqual(img.size,(936,1664))
            self.assertEqual(e.background_crop(bg,e.BG_ANGLES[0],root),paths[0])
            self.assertEqual(bg.read_bytes(),source)

    def test_camera_stare(self):
        s=self.scene(['gandurollins','romanbhau']); s['prompt']='No camera stare. Looks directly at the lens.'
        with self.assertRaisesRegex(ValueError,'Direct camera eye contact'):
            self.validate(self.story(s))

    def test_vision_flags(self):
        from pentatoon_vision_qa import flag_observations
        self.assertEqual(flag_observations({})['height_ratio'],'NOT_EVALUATED')
        flags=flag_observations(dict(height_ratio=.7,camera_stare=True,identity_bleed=True,missing_character=False))
        self.assertEqual(flags,dict(height_ratio='FLAG',camera_stare='FLAG',identity_bleed='FLAG',missing_character='OK'))
        self.assertEqual(flag_observations(dict(height_ratio=1.2))['height_ratio'],'FLAG')


class Reel21PacingAndDelivery(unittest.TestCase):
    def story(self):
        return dict(reel=21,frames=214,total_seconds=214/24,
                    postprocess={'action_speed_segments':{},'impact_windows':[{'scene':1,'planned':2,'search':[1,3]}]},
                    telegram_delivery={},scenes=[
                        {'number':1,'seconds':5,'continuity':{'kind':'dialogue'},'dialogue_turns':[{'start':1,'end':2}],'impact_intervals':[{'start':2,'end':2.1}]},
                        {'number':2,'seconds':5,'continuity':{'kind':'chase','shot':'side_lateral_tracking'},'dialogue_turns':[],'pacing_kind':'chase'}])

    def test_uniform_rates_and_remapped_events(self):
        import reel_16_speed as speed
        m=self.story()
        rendered,maps=speed.render_story(m)
        self.assertEqual(maps,{1:[(0,120,114)],2:[(0,120,100)]})
        self.assertEqual(rendered['frames'],214)
        self.assertAlmostEqual(rendered['scenes'][0]['dialogue_turns'][0]['end'],1.9)
        self.assertAlmostEqual(rendered['scenes'][0]['impact_intervals'][0]['start'],1.9)
        self.assertAlmostEqual(rendered['postprocess']['impact_windows'][0]['planned'],1.9)
        self.assertAlmostEqual(rendered['scenes'][1]['start'],114/24)
        self.assertAlmostEqual(speed.map_time(2,maps[2]),2/1.2)
        for seconds in (3,5,6,7,8,10):
            for kind,rate in [('dialogue',1.05),('chase',1.20)]:
                a,b,c=speed.uniform_parts({'seconds':seconds,'continuity':{'kind':kind}})[0]
                self.assertLessEqual(abs(c-seconds*24/rate),.5)
                self.assertIn('setpts=(PTS-STARTPTS)*',speed.video_graph([(a,b,c)],'null'))
                self.assertIn('atempo=',speed.audio_graph([(a,b,c)]))
        m['postprocess']['action_speed_segments']={'2':[{'start_frame':0,'end_frame':120,'output_frames':96}]}
        with self.assertRaisesRegex(ValueError,'double-retime'): speed.render_story(m)
        m=self.story();m['scenes'][1]['pacing_kind']='normal'
        with self.assertRaisesRegex(ValueError,'Pacing flag'): speed.render_story(m)

    def test_reaction_trim_before_uniform_rate(self):
        import reel_16_speed as speed
        s={'seconds':3,'shot_type':'REACTION_SOLO','trim_target_seconds':2.5,
           'continuity':{'kind':'reaction'},'dialogue_turns':[]}
        self.assertEqual(speed.uniform_parts(s),[(0,60,57)])

    def test_minimal_schema_and_artifact_url(self):
        import telegram_delivery_v21 as d
        m={'reel':21,'cast':['one'],'final_dimensions':[1080,1920],
           'telegram_delivery':{'schema_version':2,'editorial_review':True,'public_names':{'one':'Hero'},
                                'titles':dict(zip(d.PLATFORMS,['Hero Ka Twist','Kya Hua','Funny Scene']))}}
        self.assertEqual(d.messages(m),([],['Hero Ka Twist','Kya Hua','Funny Scene']))
        for bad in ('YouTube: Funny','Instagram Funny','Facebook Funny','Funny #comedy','One\nTwo','Title: Funny','https://example.com'):
            m['telegram_delivery']['titles']['youtube']=bad
            with self.assertRaises(ValueError): d.messages(m)
        m['telegram_delivery']['titles']['youtube']='Hero Ka Twist'
        m['telegram_delivery']['generated_images']=[]
        with self.assertRaises(ValueError): d.messages(m)
        good='https://github.com/a/b/actions/runs/123/artifacts/456'
        self.assertEqual(d.artifact_download_url(good,'a/b','123'),good)
        for bad in (None,good+'?x=1',good.replace('/123/','/321/'),'https://other.example/'+good):
            with self.assertRaises(ValueError): d.artifact_download_url(bad,'a/b','123')

    def test_artifact_only_same_run_delivery_and_no_replay(self):
        import json
        from unittest.mock import patch
        import generate_reel_pro_engine as engine
        import reel_17_audio
        from telegram_delivery_v21 import PLATFORMS
        class Fake:
            def __init__(self): self.texts=[]
            def post(self,url,**kw):
                assert url.endswith('/sendMessage') and not kw.get('files')
                self.texts.append(kw['data']['text'])
                n=len(self.texts)
                class Response:
                    status_code=200
                    def json(self): return {'ok':True,'result':{'message_id':n}}
                return Response()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); out=root/'out'; out.mkdir(); (root/'reels').mkdir()
            manifest={'reel':21,'revision':1,'frames':114,'total_seconds':4.75,
                      'cast':['one'],'final_dimensions':[1080,1920],
                      'telegram_delivery':{'schema_version':2,'editorial_review':True,
                                           'public_names':{'one':'Hero'},
                                           'titles':dict(zip(PLATFORMS,['Hero Ka Twist','Kya Hua','Funny Scene']))}}
            p=root/'reels'/'story.json';p.write_text(json.dumps(manifest))
            (out/'rendered_manifest.json').write_text(json.dumps(manifest))
            final=out/'pentatoon_reel_21_r1.mp4';final.write_bytes(b'local fixture')
            ledger=dict(reel=21,revision=1,run_id='123',commit='abc',manifest_sha256=engine.sha(p),
                        stage='awaiting_final_artifact_upload',delivery='pending_artifact_upload',
                        status='final_qa_passed_artifact_pending',final_qa={'hard_fail':[]},
                        rendered_frames=114,rendered_seconds=4.75,final_media_sha256=engine.sha(final))
            lp=out/'production_ledger.json';lp.write_text(json.dumps(ledger))
            link='https://github.com/owner/repo/actions/runs/123/artifacts/456'
            env=dict(REEL_PRO_APPROVED='true',GITHUB_EVENT_NAME='workflow_dispatch',GITHUB_RUN_ATTEMPT='1',
                     GITHUB_REF='refs/heads/main',GITHUB_RUN_ID='123',GITHUB_SHA='abc',GITHUB_REPOSITORY='owner/repo')
            fake=Fake()
            with patch.object(engine,'ROOT',root),patch.object(engine,'OUT',out),patch.dict('os.environ',env),patch.object(engine.core,'secret',return_value='offline'),patch.object(reel_17_audio,'check_final',return_value={}):
                with self.assertRaises(ValueError): engine.deliver_uploaded_artifact(p,link.replace('/123/','/321/'),fake)
                self.assertEqual(fake.texts,[])
                engine.deliver_uploaded_artifact(p,link,fake)
                self.assertEqual(fake.texts,['Hero Ka Twist','Kya Hua','Funny Scene',link])
                self.assertEqual(json.loads(lp.read_text())['delivery'],'confirmed_minimal_package')
                with self.assertRaises(Exception): engine.deliver_uploaded_artifact(p,link,fake)
                self.assertEqual(len(fake.texts),4)

    def test_optional_sfx_mixes_at_retimed_sample(self):
        import array
        import subprocess
        import wave
        import reel_16_speed as speed
        import reel_17_retention as retention
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/'sfx').mkdir()
            native=root/'native.wav'
            def write(path,values):
                with wave.open(str(path),'wb') as wav:
                    wav.setparams((2,2,48000,0,'NONE','not compressed'))
                    wav.writeframes(array.array('h',values).tobytes())
            write(native,[0]*(48000*2*4))
            write(root/'sfx'/'slap_whip.wav',[12000]*480)
            at=speed.map_time(2,[(0,120,100)])
            dest,report=retention.mix_sfx(native,root,root,[('slap',at)],96)
            data=subprocess.check_output(['ffmpeg','-nostdin','-v','error','-i',str(dest),'-f','f32le','-'])
            samples=array.array('f',data)
            first=next(i//2 for i,x in enumerate(samples) if abs(x)>.01)
            self.assertEqual(first,round(at*48000))
            self.assertEqual(len(samples),96*2000*2)
            self.assertEqual(report[0]['status'],'mixed')


if __name__=='__main__': unittest.main()

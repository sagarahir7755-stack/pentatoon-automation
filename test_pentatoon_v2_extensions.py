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


if __name__=='__main__': unittest.main()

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

if __name__=='__main__': unittest.main()

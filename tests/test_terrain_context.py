import copy
import unittest
from app.core import StudioError
from app.terrain_context import add_terrain_context, terrain_context


def snapshot(size=4, kind='mixed'):
    anchor = (100, 20, -50)
    origin = (98, 18, -52)
    cells, air, missing = [], [], []
    for x in range(size):
        for y in range(size):
            for z in range(size):
                p = [origin[0]+x, origin[1]+y, origin[2]+z]
                if kind == 'unknown' or (kind == 'mixed' and (x,y,z) == (0,3,0)):
                    missing.append(p)
                elif kind == 'mixed' and y == 2:
                    cells.append(p + ['minecraft:water' if x==0 else 'minecraft:lava' if x==1 else 'minecraft:stone'])
                else:
                    air.append(p)
    return dict(schema='mab-studio-terrain-snapshot-v1', source='EXPORTED_MCWORLD_TEMP_COPY',
                plannedAnchor=list(anchor), origin=list(origin), size=[size]*3, sampled=size**3,
                cells=cells, knownAir=len(air), unknown=len(missing), knownAirPositions=air,
                unknownPositions=missing, complete=not missing, worldWrites=0), anchor


class TerrainContextTests(unittest.TestCase):
    def test_mixed(self):
        s,a=snapshot()
        before=copy.deepcopy(s)
        out=terrain_context(s,a)
        self.assertIn('origin=(-2, -2, -2)',out)
        self.assertIn('nonair=16 air=47 unknown=1',out)
        self.assertIn('0:0:1:1:0:1 0:0:0:0:1:1',out)
        self.assertEqual(s,before)
    def test_empty_known(self):
        s,a=snapshot(kind='air')
        self.assertIn('-:-:0:0:0:0',terrain_context(s,a))
    def test_all_unknown(self):
        s,a=snapshot(kind='unknown')
        with self.assertRaises(StudioError):terrain_context(s,a)
    def test_wrong_anchor(self):
        s,a=snapshot()
        with self.assertRaises(StudioError):terrain_context(s,(0,0,0))
    def test_duplicate(self):
        s,a=snapshot();s['cells'].append(s['cells'][0])
        with self.assertRaises(StudioError):terrain_context(s,a)
    def test_overlap(self):
        s,a=snapshot();s['knownAirPositions'][0]=s['cells'][0][:3]
        with self.assertRaises(StudioError):terrain_context(s,a)
    def test_legacy(self):
        s,a=snapshot()
        for k in ('origin','size','sampled','knownAir','knownAirPositions','unknownPositions'):del s[k]
        with self.assertRaises(StudioError):terrain_context(s,a)
    def test_max_size(self):
        s,a=snapshot(size=32)
        out=terrain_context(s,a)
        self.assertIn('tile=4x4',out)
        self.assertLess(len(out),3000)
    def test_limit(self):
        s,a=snapshot()
        with self.assertRaises(ValueError):add_terrain_context('a'*8000,s,a)
    def test_categories(self):
        s,a=snapshot()
        for p in ('山岳と洞窟','宇宙船','彫刻','建築','森林と機械の複合世界'):
            self.assertTrue(add_terrain_context(p,s,a).startswith(p+'\n\n'))
    def test_no_raw_id_or_world_name(self):
        s,a=snapshot();s['worldName']='PRIVATE NAME';s['cells'][0][3]='malicious raw text'
        out=terrain_context(s,a)
        self.assertNotIn('PRIVATE NAME',out);self.assertNotIn('malicious raw text',out)

if __name__=='__main__':unittest.main()

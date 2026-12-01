"""Real B143 regression; no inference or world access."""
import copy
import shutil
import unittest

from app.core import StudioError
from app.revisions import _cells
from app.source_transform import transform_source
from app.source_composition import compose_sources
from tests.test_source_composition_b143 import compile_design, source, part


def fixture():
    return source('transform-fixture', [
        part('box','box',origin=[1,1,2],size=[5,7,4],shell=1),
        part('sphere','ellipsoid','accent',center=[10,8,9],radii=[4,3,2]),
        part('cyl','cylinder','metal',origin=[18,6,6],axis='x',radius=3,length=8,shell=1),
        part('tor','torus','glow',center=[15,10,24],axis='z',majorRadius=5,tubeRadius=2),
        part('beam','beam','wood',start=[30,3,4],end=[39,11,9],thickness=2),
        part('stairs','staircase','concrete',origin=[31,2,30],axis='z',direction=-1,width=3,steps=5,treadDepth=2),
        part('repeat','box','glass',origin=[2,13,2],size=[2,2,3],repeat=dict(count=3,offset=[4,0,2])),
        dict(id='cut',shape='box',mode='cut',origin=[2,1,2],size=[2,2,2])
    ], dict(width=44,height=28,depth=36))


def expected_cells(scene, rotation, mirror):
    expected = {}
    for (x,y,z), material in _cells(scene).items():
        u,v = {0:(x,z),90:(35-z,x),180:(43-x,35-z),270:(z,43-x)}[rotation]
        if mirror:
            u = (35 if rotation in (90,270) else 43) - u
        expected[(u,y,v)] = material
    return expected


@unittest.skipUnless(shutil.which('node'), 'Node required for actual B143')
class TransformTests(unittest.TestCase):
    def test_all_eight_horizontal_symmetries(self):
        design = fixture()
        before = copy.deepcopy(design)
        original = compile_design(design)
        for rotation in (0,90,180,270):
            for mirror in (False,True):
                with self.subTest(rotation=rotation, mirror=mirror):
                    result, scene = transform_source(design,rotation,mirror,compile_design)
                    self.assertEqual(_cells(scene),expected_cells(original,rotation,mirror))
                    self.assertEqual(design,before)
                    self.assertEqual(len(result['elements']),len(before['elements']))

    def test_rotated_composition(self):
        addition = fixture()
        base = source('base',[part('base','box',origin=[0,0,0],size=[3,3,3])])
        result, scene = compose_sources(base,addition,(24,0,0),
            dict(width=64,height=32,depth=48),compile_design,rotation=90,mirror=True)
        expected = _cells(compile_design(base))
        expected.update({(x+24,y,z):m for (x,y,z),m in
                         expected_cells(compile_design(addition),90,True).items()})
        self.assertEqual(_cells(scene),expected)
        self.assertEqual(len(result['elements']),9)

    def test_invalid_rotation_and_mirror(self):
        def never_compile(_):
            self.fail('Invalid input must not compile')
        for rotation, mirror in ((45,False),(True,False),(0,1)):
            with self.assertRaises(StudioError):
                transform_source(fixture(),rotation,mirror,never_compile)

    def test_reject_changed_geometry(self):
        calls = 0
        def altered(design):
            nonlocal calls
            calls += 1
            scene = compile_design(design)
            if calls == 2:
                scene['primitives'].pop()
                scene['stats']['voxels'] -= 1
            return scene
        with self.assertRaisesRegex(StudioError,'一致しません'):
            transform_source(fixture(),90,False,altered)


if __name__ == '__main__': unittest.main()

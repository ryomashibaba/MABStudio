import copy
import hashlib
import json
import random
import unittest

from app.core import StudioError
from app.detail_edit import MATERIALS, _boxes, edit_detail
from app.revisions import _cells


def scope(center, radius):
    return dict(selected=list(center), radius=radius,
                min=[v-radius for v in center], max=[v+radius for v in center])


def box(name, origin, size, material='stone'):
    e = dict(id=name, shape='box', mode='add' if material else 'cut', origin=list(origin), size=list(size))
    if material:
        e['material'] = material
    return e


def design(*elements):
    return dict(id='detail-fixture', title='fixture', brief='manual test', designOnly=True,
                schema='minecraftaibuilder-b143-building-dsl-v1',
                bounds=dict(width=24,height=24,depth=24), elements=list(elements))


def compiler(d):
    """Box-only test double; actual B143 integration has a separate suite."""
    cells = {}
    for e in d['elements']:
        assert e['shape'] == 'box'
        x,y,z = e['origin']
        a,b,c = e['size']
        repeat = e.get('repeat', {'count': 1, 'offset': [0, 0, 0]})
        dx, dy, dz = repeat['offset']
        for n in range(repeat['count']):
            for p in ((i+n*dx,j+n*dy,k+n*dz) for i in range(x,x+a)
                      for j in range(y,y+b) for k in range(z,z+c)):
                if e['mode'] == 'cut':
                    cells.pop(p,None)
                else:
                    cells[p] = MATERIALS.index(e['material'])
    primitives = [[*p,m,p[1]//5] for p,m in sorted(cells.items())]
    h = lambda obj: hashlib.sha256(json.dumps(obj,sort_keys=True).encode()).hexdigest()
    return dict(designOnly=True, readiness='NOT_PREPARED', worldCoordinates=None, worldContacts=0,
                BuildPlan={'operations':[]}, stats=dict(voxels=len(cells),constructionApproved=False),
                layerNames=['B143_'+m.upper() for m in MATERIALS], primitives=primitives,
                sourceSha256=h(d), geometrySha256=h([d,primitives]))


class DetailTests(unittest.TestCase):
    def setUp(self):
        self.design=design(box('mass',(2,2,2),(8,8,8)), box('hole',(4,4,4),(4,4,4),None),
                           box('detail_0',(2,2,2),(1,1,1),'wood'))
        self.original=compiler(self.design)

    def edit(self, s, op, material, c=compiler):
        return edit_detail(self.design,self.original,s,op,material,c)

    def test_paint_preserves_holes_and_outside(self):
        before=copy.deepcopy((self.design,self.original))
        out,scene,delta=self.edit(scope((5,5,5),4),'paint','glass')
        self.assertEqual(set(_cells(scene)),set(_cells(self.original)))
        self.assertEqual(delta['counts']['added'],0)
        self.assertEqual(delta['counts']['removed'],0)
        self.assertEqual(delta['counts']['replaced'],448)
        self.assertEqual((self.design,self.original),before)
        self.assertEqual(len({e['id'] for e in out['elements']}),len(out['elements']))
        self.assertLess(len(out['elements']),15)

    def test_paint_single_cell(self):
        _,scene,delta=self.edit(scope((2,2,2),0),'paint','glow')
        self.assertEqual(delta['counts']['replaced'],1)
        self.assertEqual(_cells(scene)[(2,2,2)],'B143_GLOW')

    def test_carve_and_fill(self):
        _,_,delta=self.edit(scope((2,2,2),1),'carve',None)
        self.assertEqual(delta['counts']['removed'],8)
        _,_,delta=self.edit(scope((5,5,5),1),'fill','accent')
        self.assertEqual(delta['counts']['added'],27)
        self.assertEqual(delta['counts']['replaced'],0)

    def test_fill_explicitly_overwrites(self):
        _,_,delta=self.edit(scope((2,2,2),1),'fill','metal')
        self.assertEqual(delta['counts']['added'],19)
        self.assertEqual(delta['counts']['replaced'],8)

    def test_canvas_boundary_clips(self):
        _,scene,delta=self.edit(scope((0,0,0),1),'fill','wood')
        self.assertEqual(delta['counts']['added'],8)
        self.assertTrue(all(min(p)>=0 for p in _cells(scene)))

    def test_noop(self):
        with self.assertRaisesRegex(StudioError,'変更対象'):
            self.edit(scope((4,4,4),0),'paint','glass')

    def test_invalid_inputs(self):
        for s,op,m in [(None,'fill','wood'),(scope((2,2,2),9),'fill','wood'),
                       (scope((2,2,2),0),'fill','air'),(scope((2,2,2),0),'carve','stone'),
                       (scope((30,30,30),0),'fill','wood')]:
            with self.subTest(s=s,op=op,m=m), self.assertRaises(StudioError):
                self.edit(s,op,m)

    def test_reject_full_delete(self):
        self.design=design(box('one',(1,1,1),(1,1,1)))
        self.original=compiler(self.design)
        with self.assertRaisesRegex(StudioError,'上限または下限'):
            self.edit(scope((1,1,1),0),'carve',None)

    def test_source_mismatch(self):
        self.original['sourceSha256']='f'*64
        with self.assertRaisesRegex(StudioError,'編集元SOURCE'):
            self.edit(scope((2,2,2),0),'paint','glow')

    def test_compiler_drift_rejected(self):
        def drift(d):
            scene=compiler(d)
            if d!=self.design:
                scene['primitives'].append([23,23,23,0,4])
                scene['stats']['voxels']+=1
            return scene
        with self.assertRaisesRegex(StudioError,'セル・材質'):
            self.edit(scope((2,2,2),0),'paint','glow',drift)

    def test_element_limit(self):
        self.design=design(*[box('x'+str(i),(2,2,2),(1,1,1)) for i in range(160)])
        self.original=compiler(self.design)
        with self.assertRaisesRegex(StudioError,'要素数'):
            self.edit(scope((2,2,2),0),'paint','glow')

    def test_box_cover_randomized(self):
        rng=random.Random(711)
        for _ in range(100):
            pts={(x,y,z) for x in range(7) for y in range(6) for z in range(5) if rng.random()<0.4}
            cover=[]
            for a,b,c,d,e,f in _boxes(pts):
                cover.extend((x,y,z) for x in range(a,d+1) for y in range(b,e+1) for z in range(c,f+1))
            self.assertEqual(set(cover),pts)
            self.assertEqual(len(cover),len(pts))


if __name__=='__main__': unittest.main()

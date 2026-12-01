import copy
import unittest
from app.core import StudioError
from app.source_composition import compose_sources


# Deliberately simple compiler double for the orchestration tests only.
# Real fixed B143 integration must be run separately.
def compile_boxes(design):
    cells = {}
    for e in design['elements']:
        origin, size = e['origin'], e['size']
        for i in range(e.get('repeat', {}).get('count', 1)):
            delta = e.get('repeat', {}).get('offset', [0, 0, 0])
            a = [origin[k] + i * delta[k] for k in range(3)]
            for x in range(a[0], a[0] + size[0]):
                for y in range(a[1], a[1] + size[1]):
                    for z in range(a[2], a[2] + size[2]):
                        if any(not 0 <= v < design['bounds'][k] for v,k in zip((x,y,z),('width','height','depth'))):
                            raise StudioError('bounds')
                        if e['mode'] == 'cut':
                            cells.pop((x,y,z),None)
                        else:
                            cells[x,y,z] = e['material']
    palette = ['stone','wood']
    return dict(layerNames=palette, primitives=[[*p,palette.index(m),0] for p,m in sorted(cells.items())],
                designOnly=True, readiness='NOT_PREPARED', worldCoordinates=None, worldContacts=0,
                BuildPlan={'operations': []}, stats=dict(voxels=len(cells), constructionApproved=False),
                sourceSha256='a'*64, geometrySha256='b'*64)


def box(id='x', origin=(0,0,0), size=(2,2,2), material='stone', mode='add', **kw):
    d = dict(id=id,shape='box',mode=mode,origin=list(origin),size=list(size),**kw)
    if mode == 'add': d['material'] = material
    return d


def design(*elements):
    return dict(schema='test',id='source',title='example',brief='test',designOnly=True,
                bounds=dict(width=8,height=8,depth=8),elements=list(elements))


class CompositionTests(unittest.TestCase):
    def setUp(self):
        self.a = design(box())
        self.b = design(box(material='wood'))
        self.bounds = dict(width=16,height=8,depth=8)

    def compose(self, offset=(4,0,0)):
        return compose_sources(self.a,self.b,offset,self.bounds,compile_boxes)

    def test_preserve_inputs(self):
        before = copy.deepcopy((self.a,self.b))
        result,scene = self.compose()
        self.assertEqual((self.a,self.b),before)
        self.assertEqual(len(scene['primitives']),16)
        self.assertEqual(result['elements'][1]['origin'],[4,0,0])
        self.assertEqual(len({e['id'] for e in result['elements']}),2)

    def test_material_conflict(self):
        with self.assertRaisesRegex(StudioError,'材質'):self.compose((0,0,0))

    def test_same_material_overlap(self):
        self.b=design(box())
        self.assertEqual(len(self.compose((0,0,0))[1]['primitives']),8)

    def test_cross_cut_rejected(self):
        self.b=design(box(origin=(3,0,0)),box(id='cut',mode='cut'))
        with self.assertRaisesRegex(StudioError,'変化'):self.compose((0,0,0))

    def test_repeat_offset_preserved(self):
        self.b=design(box(material='wood',repeat={'count':2,'offset':[2,0,0]}))
        result,scene=self.compose()
        self.assertEqual(result['elements'][1]['repeat']['offset'],[2,0,0])
        self.assertEqual(len(scene['primitives']),24)

    def test_bounds_rejection(self):
        with self.assertRaises(StudioError):self.compose((15,0,0))

    def test_volume_rejection(self):
        self.bounds=dict(width=128,height=96,depth=128)
        with self.assertRaises(StudioError):self.compose()

    def test_negative_offset(self):
        self.b=design(box(origin=(4,0,0),material='wood'))
        self.assertEqual(len(self.compose((-2,0,0))[1]['primitives']),16)

    def test_translation_type(self):
        with self.assertRaises(StudioError):self.compose((True,0,0))

    def test_element_limit(self):
        self.a=design(*[box(str(i)) for i in range(160)])
        with self.assertRaises(StudioError):self.compose()


if __name__=='__main__':unittest.main()

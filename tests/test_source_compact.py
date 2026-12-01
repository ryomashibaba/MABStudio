"""Real B143 checks for compact translated runs and composition capacity."""
import copy
import hashlib
import json
import shutil
import unittest

from app.detail_edit import edit_detail
from app.revisions import _cells
from app.source_compact import compact_elements
from app.source_composition import compose_sources
from tests.test_detail_edit_b143 import compile_design, source, part, ROOT, PIN


def translated(e, count, offset):
    parts = []
    for i in range(count):
        item = copy.deepcopy(e)
        item['id'] += f'_{i}'
        for key in ('origin', 'center', 'start', 'end'):
            if key in item:
                item[key] = [v+i*d for v,d in zip(item[key],offset)]
        parts.append(item)
    return parts


def size(d):
    return len(json.dumps(d, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))


@unittest.skipUnless(shutil.which('node'), 'Node required for actual B143')
class CompactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert hashlib.sha256((ROOT/'app/v11_review_compiler.mjs').read_bytes()).hexdigest() == PIN

    def test_six_shapes_all_cell_materials(self):
        for element,offset in [
            (part('rib','box','metal',origin=[2,2,2],size=[3,8,3],shell=1),[5,0,0]),
            (part('crown','ellipsoid','accent',center=[4,8,5],radii=[3,3,2]),[5,0,0]),
            (part('trunk','cylinder','wood',origin=[4,2,5],axis='y',radius=2,length=8),[5,0,0]),
            (part('ring','torus','glow',center=[7,12,5],axis='z',majorRadius=4,tubeRadius=1),[0,0,5]),
            (part('wing','beam','metal',start=[3,4,3],end=[7,8,6],thickness=2),[5,0,0]),
            (part('step','staircase','concrete',origin=[2,2,4],axis='z',direction=1,width=2,steps=3,treadDepth=2),[5,0,0])]:
            with self.subTest(shape=element['shape']):
                before=source('repeated-shape',translated(element,5,offset))
                snapshot=copy.deepcopy(before)
                after=dict(before,elements=compact_elements(before['elements']))
                self.assertEqual(len(after['elements']),1)
                self.assertEqual(_cells(compile_design(before)),_cells(compile_design(after)))
                self.assertEqual(before,snapshot)
                self.assertLess(size(after),size(before))
                print(element['shape'],size(before),size(after))

    def test_ordered_cut_and_add_preserved(self):
        before=source('ordered-edits',[part('mass','box',origin=[0,0,0],size=[24,6,12])]+
            translated(dict(id='hole',shape='box',mode='cut',origin=[2,0,2],size=[2,6,2]),4,[5,0,0])+
            translated(part('glass','box','glass',origin=[2,1,2],size=[1,1,1]),4,[5,0,0]))
        after=dict(before,elements=compact_elements(before['elements']))
        self.assertEqual([e['mode'] for e in after['elements']],['add','cut','add'])
        self.assertEqual(_cells(compile_design(before)),_cells(compile_design(after)))

    def test_do_not_cross_nonmatching_or_existing_repeat(self):
        e=part('post','box','wood',origin=[1,1,1],size=[1,3,1])
        before=translated(e,4,[2,0,0])
        before[1]['material']='metal'
        before[2]['repeat']=dict(count=2,offset=[0,0,2])
        self.assertEqual(compact_elements(before),before)
        self.assertEqual(compact_elements([]),[])

    def test_max_repeat_and_negative_offset(self):
        before=source('negative-run',translated(part('light','box','glow',origin=[70,2,2],size=[1,1,1]),65,[-1,0,0]))
        before['bounds']['width']=80
        after=dict(before,elements=compact_elements(before['elements']))
        self.assertEqual([e.get('repeat',{}).get('count',1) for e in after['elements']],[32,32,1])
        self.assertEqual(_cells(compile_design(before)),_cells(compile_design(after)))

    def test_composition_over_old_element_limit(self):
        def component(name, material):
            elements=[]
            for j in range(3):
                elements+=translated(part('row'+str(j),'box',material,origin=[0,2,j*3],size=[1,2,1]),32,[1,0,0])
            return source(name,elements)
        a,b=component('base','stone'),component('addition','glow')
        a0,b0=copy.deepcopy(a),copy.deepcopy(b)
        merged,scene=compose_sources(a,b,(32,0,0),dict(width=64,height=28,depth=32),compile_design)
        expected=_cells(compile_design(a))
        expected.update({(x+32,y,z):mat for (x,y,z),mat in _cells(compile_design(b)).items()})
        self.assertEqual(_cells(scene),expected)
        self.assertEqual(len(merged['elements']),6)
        self.assertEqual((a,b),(a0,b0))
        print('composition elements:',192,'->',6,'cells:',len(expected),'component bytes:',size(a)+size(b),'merged bytes:',size(merged))

    def test_detail_edit_near_element_limit(self):
        filler=[part('f'+str(i),'box',origin=[1,1,1],size=[1,1,1]) for i in range(156)]
        d=source('detail-near-limit',filler+translated(part('light','box','wood',origin=[4,5,5],size=[1,1,1]),3,[2,0,0]))
        before=compile_design(d)
        scope=dict(selected=[6,5,5],radius=2,min=[4,3,3],max=[8,7,7])
        revised,after,delta=edit_detail(d,before,scope,'paint','glow',compile_design)
        self.assertEqual(len(revised['elements']),160)
        self.assertEqual(revised['elements'][:159],d['elements'])
        self.assertEqual(revised['elements'][-1]['repeat'],dict(count=3,offset=[2,0,0]))
        self.assertEqual(delta['counts']['replaced'],3)
        self.assertEqual(set(_cells(after)),set(_cells(before)))

    def test_no_false_merge_across_cut(self):
        a=part('a','box',origin=[1,1,1],size=[3,3,3])
        c=dict(id='cut',shape='box',mode='cut',origin=[2,1,1],size=[1,3,3])
        b=dict(a,id='b',origin=[2,1,1])
        self.assertEqual(compact_elements([a,c,b]),[a,c,b])


if __name__=='__main__': unittest.main()

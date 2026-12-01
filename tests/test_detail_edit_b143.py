"""End-to-end detail operations against the pinned, actual B143 compiler."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import unittest

from app.detail_edit import edit_detail
from app.revisions import _cells

ROOT = Path(__file__).resolve().parents[1]
PIN = '477c4306689d9fa62e91cefb30fa2ca877e934479f824585c5f71c7fdb56455d'


def compile_design(design):
    script = '''import fs from 'node:fs';
import {compileDesign, verifyCompiled} from './app/v11_review_compiler.mjs';
const d=JSON.parse(fs.readFileSync(0,'utf8')), s=compileDesign(d);
if(!verifyCompiled(d,s))throw Error('verification failed');
process.stdout.write(JSON.stringify(s));'''
    p = subprocess.run(['node','--input-type=module','-e',script], cwd=ROOT,
        input=json.dumps(design), capture_output=True, text=True, encoding='utf-8', timeout=30)
    if p.returncode:
        raise AssertionError(p.stderr)
    return json.loads(p.stdout)


def source(name, elements):
    return dict(schema='minecraftaibuilder-b143-building-dsl-v1', id=name,
        title=name, brief='Manual quality-edit fixture, not AI output.', designOnly=True,
        bounds=dict(width=32,height=28,depth=32),elements=elements)


def part(name, shape, material='stone', **kw):
    return dict(id=name,shape=shape,mode='add',material=material,**kw)


def fixtures():
    return [
        source('terrain',[part('island','ellipsoid',center=[15,12,15],radii=[12,8,12]),
            dict(id='cave',shape='ellipsoid',mode='cut',center=[15,12,15],radii=[7,4,7])]),
        source('spacecraft',[part('body','cylinder','metal',origin=[5,10,15],axis='x',radius=5,length=21,shell=1),
            part('wing','beam','metal',start=[10,10,9],end=[22,10,3],thickness=2)]),
        source('sculpture',[part('ring','torus','accent',center=[15,13,15],axis='z',majorRadius=9,tubeRadius=3),
            part('base','box','stone',origin=[10,0,10],size=[12,2,10])]),
        source('organism',[part('trunk','cylinder','wood',origin=[15,2,15],axis='y',radius=2,length=13),
            part('crown','ellipsoid','accent',center=[15,19,15],radii=[8,6,7]),
            part('branch','beam','wood',start=[15,10,15],end=[7,16,15],thickness=2)]),
        source('building',[part('shell','box',origin=[3,2,3],size=[24,18,24],shell=1),
            dict(id='door',shape='box',mode='cut',origin=[14,2,3],size=[3,5,2]),
            part('stairs','staircase','wood',origin=[6,3,6],axis='z',direction=1,width=3,steps=6,treadDepth=1),
            part('lights','box','glow',origin=[6,10,3],size=[1,1,1],repeat=dict(count=5,offset=[4,0,0]))])]


@unittest.skipUnless(shutil.which('node'), 'Node required for real B143')
class ActualDetailTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert hashlib.sha256((ROOT/'app/v11_review_compiler.mjs').read_bytes()).hexdigest() == PIN

    def test_five_domains_three_operations(self):
        for d in fixtures():
            original = compile_design(d)
            before = _cells(original)
            old_design = copy.deepcopy(d)
            old_scene = copy.deepcopy(original)
            # Lexicographic edge cell makes fill and carve meaningful, even for a solid body.
            center = min(before)
            radius = 2
            scope = dict(selected=list(center), radius=radius,
                         min=[v-radius for v in center],max=[v+radius for v in center])
            selected = {(x,y,z) for x in range(max(0,center[0]-radius),min(32,center[0]+radius+1))
                        for y in range(max(0,center[1]-radius),min(28,center[1]+radius+1))
                        for z in range(max(0,center[2]-radius),min(32,center[2]+radius+1))}
            for op, material in [('paint','glass'),('carve',None),('fill','glow')]:
                with self.subTest(domain=d['id'],operation=op):
                    revised, scene, delta = edit_detail(d,original,scope,op,material,compile_design)
                    expected = dict(before)
                    for p in selected:
                        if op == 'carve': expected.pop(p,None)
                        elif op == 'fill' or p in before: expected[p] = 'B143_'+material.upper()
                    self.assertEqual(_cells(scene),expected)
                    self.assertEqual(revised['elements'][:len(d['elements'])],d['elements'])
                    self.assertEqual((d,original),(old_design,old_scene))
                    self.assertFalse(delta['worldWriteAllowed'])
                    print(d['id'],op,delta['counts'], 'elements+',len(revised['elements'])-len(d['elements']))


if __name__ == '__main__': unittest.main()

"""Integration with the actual bundled B143, without GUI or model inference."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import unittest
from app.core import StudioError
from app.revisions import _cells
from app.source_composition import compose_sources

COMPILER = Path(__file__).resolve().parents[1] / 'app' / 'v11_review_compiler.mjs'
PIN = '477c4306689d9fa62e91cefb30fa2ca877e934479f824585c5f71c7fdb56455d'


def compile_design(design):
    script = '''import fs from "node:fs";
import {compileDesign,verifyCompiled} from "./app/v11_review_compiler.mjs";
const d=JSON.parse(fs.readFileSync(0,"utf8"));
const s=compileDesign(d); if(!verifyCompiled(d,s))throw Error("verify failed");
process.stdout.write(JSON.stringify(s));'''
    proc = subprocess.run(['node', '--input-type=module', '-e', script],
                          cwd=COMPILER.parent.parent, input=json.dumps(design),
                          capture_output=True, text=True, encoding='utf-8', timeout=30)
    if proc.returncode:
        raise StudioError(proc.stderr)
    return json.loads(proc.stdout)


def source(id, elements, bounds=None):
    return dict(schema='minecraftaibuilder-b143-building-dsl-v1', id=id,
                title=id, brief='Manual integration fixture; not AI output.', designOnly=True,
                bounds=bounds or dict(width=24,height=24,depth=24), elements=elements)


def part(id, shape, material='stone', **kw):
    return dict(id=id,shape=shape,mode='add',material=material,**kw)


def fixtures():
    return [
        source('terrain',[part('island','ellipsoid',center=[11,9,11],radii=[10,6,10]),
                          dict(id='cave',shape='ellipsoid',mode='cut',center=[11,9,11],radii=[6,3,6])]),
        source('spacecraft',[part('body','cylinder','metal',origin=[4,10,11],axis='x',radius=4,length=15,shell=1),
                             part('wing','beam','metal',start=[7,10,6],end=[15,10,2],thickness=1)]),
        source('sculpture',[part('ring','torus','accent',center=[11,10,11],axis='z',majorRadius=7,tubeRadius=2),
                            part('base','box','stone',origin=[5,0,8],size=[12,1,7])]),
        source('organism',[part('trunk','cylinder','wood',origin=[11,1,11],axis='y',radius=1,length=10),
                           part('crown','ellipsoid','accent',center=[11,14,11],radii=[5,4,5]),
                           part('branch','beam','wood',start=[11,8,11],end=[5,12,11],thickness=1)]),
        source('building',[part('shell','box','stone',origin=[2,1,2],size=[18,12,18],shell=1),
                           dict(id='door',shape='box',mode='cut',origin=[10,1,2],size=[3,4,2]),
                           part('stairs','staircase','wood',origin=[4,2,4],axis='z',direction=1,width=2,steps=5,treadDepth=1),
                           part('lights','box','glow',origin=[5,9,5],size=[1,1,1],repeat=dict(count=4,offset=[3,0,0]))])]


@unittest.skipUnless(shutil.which('node'), 'Node is required for the bundled B143 test')
class ActualB143Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if hashlib.sha256(COMPILER.read_bytes()).hexdigest() != PIN:
            raise AssertionError('Unexpected B143 compiler version')

    def test_all_five_domains_in_one_source(self):
        items = fixtures()
        originals = copy.deepcopy(items)
        bounds = dict(width=120,height=32,depth=32)
        expected = {}
        for i, d in enumerate(items):
            expected.update({(x+24*i,y,z):m for (x,y,z),m in _cells(compile_design(d)).items()})
        result = items[0]
        for i, d in enumerate(items[1:],1):
            result, scene = compose_sources(result,d,(24*i,0,0),bounds,compile_design)
        self.assertEqual(_cells(scene),expected)
        self.assertEqual(items,originals)
        self.assertEqual(_cells(compile_design(result)),expected)
        print('Five-domain union:',len(expected),'voxels;',len(result['elements']),'elements')

    def test_cross_cut_with_actual_compiler(self):
        a = source('base',[part('base','box',origin=[0,0,0],size=[3,3,3])])
        b = source('other',[part('other','box',origin=[8,0,0],size=[3,3,3]),
                            dict(id='cut',shape='box',mode='cut',origin=[0,0,0],size=[3,3,3])])
        with self.assertRaisesRegex(StudioError,'変化'):
            compose_sources(a,b,(0,0,0),a['bounds'],compile_design)

    def test_large_union(self):
        bounds = dict(width=128,height=32,depth=96)
        a = source('mass-a',[part('a','box',origin=[0,0,0],size=[32,24,64])],bounds)
        b = source('mass-b',[part('b','box','metal',origin=[0,0,0],size=[32,24,64])],bounds)
        result, scene = compose_sources(a,b,(64,0,0),bounds,compile_design)
        self.assertEqual(scene['stats']['voxels'],98304)
        self.assertEqual(scene['stats']['layerCounts']['metal'],49152)
        self.assertEqual(len(result['elements']),2)


if __name__=='__main__':unittest.main()

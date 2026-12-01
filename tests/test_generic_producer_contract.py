"""Cross-repository contract test, using an explicitly supplied owner source.

Only the artifact writer and receipt formatter are executed. Model output,
owner lifecycle evidence and directory guard are test doubles; no PRIVATE
binding, inference, service or world is contacted. Set MAB_CONTRACT_OWNER_SOURCE
 to scripts/r125-local-architecture-plan-owned.mjs from the pinned revision.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from app.detail_edit import edit_detail
from app.generic_run_import import read_generic_run, RECEIPT_NAME
from app.revisions import _cells, assert_changes_within_scope
from app.source_composition import compose_sources
from tests.test_detail_edit_b143 import compile_design, fixtures, ROOT, PIN

OWNER_HEAD = '7b707933f661357e4d28a2727b0a44c7fd7457b1'
EXCERPT_SHA = 'ab406c1935f14281092c1f02ab93b91d1349eee27cbd1a629efac891bb6f74c7'

# This scaffold deliberately cannot start an actual model or owner lifecycle.
PREFIX = '''import fs from 'node:fs';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {compileDesign} from './app/v11_review_compiler.mjs';
const data=JSON.parse(fs.readFileSync(0,'utf8'));
const shaText=s=>createHash('sha256').update(s).digest('hex');
const SHA256_RE=/^[a-f0-9]{64}$/;
const MODEL_DIGEST='bdbd181c33f2ed1b31c972991882db3cf4d192569092138a7d29e973cd9debe8';
const OWNED_ENDPOINT='fixture-only',MAX_OUTPUT_TOKENS=4096;
const ensurePrivateNewDirectory=p=>{
 if(p!==path.resolve(data.outDir)||fs.existsSync(p))throw Error('fixture path');
};
const generateGenericReview=async options=>{
 const raw=JSON.stringify({design:data.design,explanation:'手設計の試験データ🚀',assumptions:[]});
 options.onRawModelResponse(raw);
 return {design:data.design,scene:compileDesign(data.design)};
};
'''
SUFFIX = '''
const run=await runOwnedGenericReview(data,{fetcher:()=>{throw Error('NO MODEL IO')},timeoutMs:1000});
const request={schema:'mab-generic-review-request-v1',mode:data.previousDesign?'revision':'creation',
 headSha:data.head,model:data.model,briefSha256:shaText(data.prompt),requestSha256:data.requestSha};
if(data.previousDesign){
 const previous=compileDesign(data.previousDesign);
 request.previousSourceSha256=previous.sourceSha256;
 request.previousGeometrySha256=previous.geometrySha256;
}
const result={...run.report,modelPostCount:1,unloadConfirmed:true,ownedServiceStopConfirmed:true,
 monitorStopConfirmed:true,loadedModelObserved:true};
const receipt=summarizeR125StudioRun(request,result,run.outputDirectory,data.settled);
fs.writeFileSync(path.join(data.outDir,'BOUNDED_OWNED_RESULT.json'),JSON.stringify(receipt));
'''


@unittest.skipUnless(os.getenv('MAB_CONTRACT_OWNER_SOURCE'), 'explicit owner source required')
class ProducerContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source=Path(os.environ['MAB_CONTRACT_OWNER_SOURCE']).read_text(encoding='utf-8')
        start=source.index('async function runOwnedGenericReview(')
        end=source.index('\n}',source.index('export function summarizeR125StudioRun(',start))+2
        snippet=source[start:end]
        if hashlib.sha256(snippet.encode()).hexdigest()!=EXCERPT_SHA:
            raise AssertionError('Owner contract changed; review the new producer before running')
        if hashlib.sha256((ROOT/'app/v11_review_compiler.mjs').read_bytes()).hexdigest()!=PIN:
            raise AssertionError('Wrong Studio B143 compiler')
        cls.program=PREFIX+snippet+SUFFIX
        terrain,ship,*_=fixtures()
        cls.base,cls.scene=compose_sources(terrain,ship,(32,0,0),
            dict(width=64,height=28,depth=32),compile_design,rotation=90,mirror=True)
        center=list(min(_cells(cls.scene)))
        cls.scope=dict(selected=center,radius=1,min=[v-1 for v in center],max=[v+1 for v in center])
        cls.revised,cls.revised_scene,cls.delta=edit_detail(cls.base,cls.scene,cls.scope,
            'paint','glass',compile_design)

    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory=Path(temp.name).resolve()/'fixture-run'

    def fixture(self, design, previous=None, settled=True):
        prompt='手設計試験：地形と宇宙船の複合作品'
        request_sha=hashlib.sha256(b'fixture-only-request').hexdigest()
        data=dict(outDir=str(self.directory),prompt=prompt,model='qwen3:14b',head=OWNER_HEAD,
            requestSha=request_sha,design=design,previousDesign=previous,settled=settled)
        proc=subprocess.run(['node','--input-type=module','-e',self.program],cwd=ROOT,
            input=json.dumps(data),encoding='utf-8',capture_output=True,timeout=30)
        self.assertEqual(proc.returncode,0,proc.stderr)
        return dict(expected_prompt=prompt,expected_request_sha=request_sha,expected_model='qwen3:14b',
                    expected_head=OWNER_HEAD,expected_previous_design=previous,bounds_limit=design['bounds'])

    def accept(self, binding):
        return read_generic_run(self.directory,load_design=lambda p:json.loads(p.read_text(encoding='utf-8')),
                               compile_design=compile_design,**binding)

    def test_creation(self):
        result=self.accept(self.fixture(self.base))
        self.assertEqual(result['scene'],self.scene)
        self.assertEqual(result['kind'],'new')
        self.assertFalse(result['constructionApproved'])
        self.assertEqual(result['provenance'],'GENERIC_RECEIPT_NOT_INDEPENDENTLY_ATTESTED')

    def test_revision_of_composed_source(self):
        result=self.accept(self.fixture(self.revised,self.base))
        self.assertEqual(result['kind'],'revision')
        self.assertEqual(result['previousScene'],self.scene)
        self.assertEqual(result['scene'],self.revised_scene)
        self.assertEqual(assert_changes_within_scope(self.scene,result['scene'],self.scope),self.delta)
        print('producer contract cells:',len(_cells(self.scene)),'delta:',self.delta['counts'])

    def test_unsettled_producer_result_never_accepted(self):
        binding=self.fixture(self.base,settled=False)
        receipt=json.loads((self.directory/RECEIPT_NAME).read_text(encoding='utf-8'))
        self.assertEqual(receipt['status'],'HOLD')
        with self.assertRaisesRegex(ValueError,'not settled'):
            self.accept(binding)


if __name__=='__main__': unittest.main()

"""Offline integration: hand-authored fixtures, real pinned B143, real disk history.

These synthetic receipts are never evidence of model execution. No GUI, PRIVATE
binding, model service, or Minecraft world is contacted by this test.
"""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from app.core import SCHEMA, V11_ENGINE_SHA, StudioError
from app.generic_run_import import RECEIPT_NAME, read_generic_run
from app.project_io import save_unapproved_draft, read_unapproved_draft
from app.revisions import (GENERIC_AUTHORING_MODE, RevisionStore,
                           assert_changes_within_scope)
from app.v11_source_import import read_external_b143_source

COMPILER = Path(__file__).resolve().parents[1] / 'app' / 'v11_review_compiler.mjs'
COMPILER_SHA = '477c4306689d9fa62e91cefb30fa2ca877e934479f824585c5f71c7fdb56455d'
NODE = shutil.which('node')
COMPILE_SCRIPT = """
import {readFileSync} from 'node:fs';
const {compileDesign,verifyCompiled}=await import(process.argv[1]);
const design=JSON.parse(readFileSync(0,'utf8'));
const scene=compileDesign(design);
if(!verifyCompiled(design,scene))throw Error('fixture compile verification failed');
process.stdout.write(JSON.stringify(scene));
"""


def compile_source(design):
    result = subprocess.run([NODE, '--input-type=module', '-e', COMPILE_SCRIPT,
                             COMPILER.as_uri()], input=json.dumps(design, ensure_ascii=False),
                            capture_output=True, text=True, encoding='utf-8', timeout=30,
                            check=True)
    return json.loads(result.stdout)


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')


@unittest.skipUnless(NODE, 'Node.js is required for real B143 compilation')
class GenericRealCompilerRoundtripTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if hashlib.sha256(COMPILER.read_bytes()).hexdigest() != COMPILER_SHA:
            raise AssertionError('Pinned compiler SHA mismatch')

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='mab-test-fixture-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.history_dir = self.root / 'history'
        self.store = RevisionStore(self.history_dir)
        self.design = dict(schema=SCHEMA, id='fixture-orbit-sculpture',
                           title='試験用の環状彫刻', brief='Hand-authored test only',
                           bounds=dict(width=32,height=20,depth=32), elements=[
            dict(id='ring',shape='torus',mode='add',material='metal',center=[12,10,12],
                 axis='y',majorRadius=6,tubeRadius=2),
            dict(id='marker',shape='box',mode='add',material='accent',origin=[5,0,5],
                 size=[1,1,1],repeat=dict(count=2,offset=[2,0,0]))], designOnly=True)
        self.before = compile_source(self.design)
        self.scope = dict(selected=[18,11,12],radius=2,min=[16,9,10],max=[20,13,14])

    def fixture_run(self, name, design, previous=None):
        directory = self.root / name
        directory.mkdir()
        prompt = 'Offline hand-authored integration fixture, not inference'
        brief = hashlib.sha256(prompt.encode()).hexdigest()
        wire = hashlib.sha256(('FIXTURE_ONLY:'+name).encode()).hexdigest()
        scene = compile_source(design)
        common = dict(status='SOURCE_READY_REVIEW_ONLY',sourceVerified=True,
                      worldContacts=0,worldWrites=0,constructionApproved=False,
                      executionAllowed=False,artStatus='NOT_REVIEWED',BuildPlan={'operations':[]},
                      model='qwen3:14b',sourceSha256=scene['sourceSha256'],
                      geometrySha256=scene['geometrySha256'],testFixture=True)
        report = dict(common,schema='mab-generic-review-run-v1',requestSha256=brief,
                      voxels=scene['stats']['voxels'])
        receipt = dict(common,schema='r125-studio-owned-result-v1',mode='generic-review',
                       modelPostCount=1,automaticRetries=0,loadedModelObserved=True,
                       unloadConfirmed=True,ownedServiceStopConfirmed=True,monitorStopConfirmed=True,
                       projectLockReleased=True,gates=['BLOCKED']*9,requestSha256=wire,
                       briefSha256=brief,headSha='a'*40,runPath=str(directory),reason=None)
        if previous is not None:
            old = compile_source(previous)
            identity = dict(previousSourceSha256=old['sourceSha256'],
                            previousGeometrySha256=old['geometrySha256'])
            report.update(generationMode='revision',**identity)
            receipt.update(mode='generic-revision',**identity)
            write_json(directory/'PREVIOUS_SOURCE.json',previous)
        write_json(directory/'RUN_REPORT.json',report)
        write_json(directory/RECEIPT_NAME,receipt)
        write_json(directory/'MODEL_RESPONSE_ORIGINAL.txt',dict(design=design,
                   explanation='Hand-authored test fixture only',assumptions=[]))
        write_json(directory/'B143_SOURCE_REVIEW_ONLY.json',design)
        (directory/'REQUEST_ORIGINAL.txt').write_bytes(prompt.encode())
        return directory,dict(expected_prompt=prompt,expected_model='qwen3:14b',
                              expected_head='a'*40,expected_request_sha=wire,
                              bounds_limit=self.design['bounds'])

    def accept(self, directory, **kwargs):
        return read_generic_run(directory,load_design=lambda p:
            read_external_b143_source(p,allow_v11_shapes=True),compile_design=compile_source,**kwargs)

    def save_reload(self, result, filename, parent=None, scope=None):
        metadata = dict(draftKind=result['kind'],origin='revision' if parent else 'new-ai',
                        engineSha=V11_ENGINE_SHA,expectedHead=parent['revisionId'] if parent else None,
                        expectedHeadSnapshotSha256=parent['snapshotSha256'] if parent else None,
                        provider='GENERIC_OWNED_REVIEW',model='qwen3:14b',editScope=scope)
        if parent:
            metadata.update(parentId=parent['revisionId'],parentGeometrySha256=parent['geometrySha256'])
        path=self.root/filename
        scene=result['scene']
        save_unapproved_draft(path,result['design'],metadata,scene['sourceSha256'],
                              scene['geometrySha256'],compile_source)
        restored,info=read_unapproved_draft(path)
        compiled=compile_source(restored)
        self.assertEqual(compiled,scene)
        self.assertEqual(info['provider'],'GENERIC_OWNED_REVIEW')
        self.assertEqual(info['sourceSha256'],compiled['sourceSha256'])
        self.assertEqual(info['geometrySha256'],compiled['geometrySha256'])
        return restored,compiled,info

    def test_creation_save_reload_and_revision_undo(self):
        directory,binding=self.fixture_run('creation-fixture',self.design)
        result=self.accept(directory,**binding)
        self.assertEqual(result['scene'],self.before)
        self.assertEqual(result['provenance'],'GENERIC_RECEIPT_NOT_INDEPENDENTLY_ATTESTED')
        design,scene,_=self.save_reload(result,'new-draft.json')
        self.assertIsNone(self.store.head())
        original=self.store.commit(design,scene,engine_commit=V11_ENGINE_SHA,
                                   authoring_mode=GENERIC_AUTHORING_MODE,expected_head_id=None)
        self.store=RevisionStore(self.history_dir)
        self.assertEqual(self.store.head(),original)
        after=copy.deepcopy(design)
        after['elements'] += [
            dict(id='recolor',shape='box',mode='add',material='glow',origin=[18,10,12],size=[1,1,1]),
            dict(id='remove',shape='box',mode='cut',origin=[18,10,13],size=[1,1,1]),
            dict(id='add',shape='box',mode='add',material='accent',origin=[18,13,12],size=[1,1,1])]
        directory,binding=self.fixture_run('revision-fixture',after,previous=design)
        result=self.accept(directory,expected_previous_design=original['design'],**binding)
        self.assertEqual(result['previousScene'],scene)
        delta=assert_changes_within_scope(scene,result['scene'],self.scope)
        self.assertEqual([delta['counts'][k] for k in ('added','removed','replaced')],[1,1,1])
        draft,compiled,meta=self.save_reload(result,'revision-draft.json',original,self.scope)
        self.assertEqual(self.store.head(),original)
        self.assertEqual(assert_changes_within_scope(scene,compiled,meta['editScope']),delta)
        revised=self.store.commit(draft,compiled,engine_commit=V11_ENGINE_SHA,operation='revision',
                                  previous_id=original['revisionId'],expected_head_id=original['revisionId'])
        self.assertEqual(revised['authoringMode'],GENERIC_AUTHORING_MODE)
        restored=RevisionStore(self.history_dir).restore_previous(engine_commit=V11_ENGINE_SHA,verify=compile_source)
        self.assertEqual(restored['scene'],scene)
        self.assertEqual(restored['authoringMode'],GENERIC_AUTHORING_MODE)
        self.assertFalse(restored['constructionApproved'])
        self.assertEqual(restored['worldWrites'],0)
        print('fixture voxels:',scene['stats']['voxels'],compiled['stats']['voxels'],
              'delta:',delta['counts'])

    def test_valid_geometry_outside_scope_not_adopted(self):
        original=self.store.commit(self.design,self.before,engine_commit=V11_ENGINE_SHA,
                                   authoring_mode=GENERIC_AUTHORING_MODE)
        after=copy.deepcopy(self.design)
        after['elements'].append(dict(id='outside',shape='box',mode='add',material='glow',
                                      origin=[1,1,1],size=[1,1,1]))
        directory,binding=self.fixture_run('outside-fixture',after,previous=self.design)
        result=self.accept(directory,expected_previous_design=self.design,**binding)
        with self.assertRaisesRegex(StudioError,'選択範囲外'):
            assert_changes_within_scope(self.before,result['scene'],self.scope)
        self.assertEqual(self.store.head(),original)

    def test_real_compiler_rejects_different_source_with_stale_receipt(self):
        directory,binding=self.fixture_run('mismatch-fixture',self.design)
        changed=copy.deepcopy(self.design)
        changed['title']='異なる作品'
        write_json(directory/'B143_SOURCE_REVIEW_ONLY.json',changed)
        write_json(directory/'MODEL_RESPONSE_ORIGINAL.txt',dict(design=changed,
                   explanation='Fixture only',assumptions=[]))
        with self.assertRaisesRegex(ValueError,'B143 mismatch'):
            self.accept(directory,**binding)
        self.assertIsNone(self.store.head())


if __name__ == '__main__':
    unittest.main()

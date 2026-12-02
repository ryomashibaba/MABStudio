"""Offline generic receipt -> actual pinned B143 -> draft save/reopen/undo.

All model responses and owner receipts here are synthetic test fixtures.
No local-model request, PRIVATE approval, GUI launch, or world I/O occurs.
"""
import copy
import hashlib
import json
from pathlib import Path
import shutil

import pytest

from app.core import (ENGINE_FILE, SCHEMA, V11_ENGINE_SHA,
                      V11_B143_SOURCE_SHA256, StudioError, run_bridge)
from app.generic_run_import import RECEIPT_NAME, read_generic_run
from app.project_io import (read_unapproved_draft, restore_previous_draft,
                            save_unapproved_draft)
from app.revisions import assert_changes_within_scope, compare_scenes
from app.v11_source_import import read_external_b143_source


@pytest.mark.real_engine
def test_generic_creation_revision_draft_roundtrip(tmp_path):
    if not shutil.which('node'):
        pytest.skip('Node.js 22+ required for actual B143')
    bundled = Path(__file__).resolve().parents[1] / 'app' / 'v11_review_compiler.mjs'
    raw = bundled.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == V11_B143_SOURCE_SHA256
    engine = tmp_path / 'engine'
    source = engine / ENGINE_FILE
    source.parent.mkdir(parents=True)
    source.write_bytes(raw)
    compile_design = lambda design: run_bridge(engine, design)
    bounds = dict(width=24, height=16, depth=24)
    initial = dict(schema=SCHEMA, id='orbit-fixture', title='軌道リング',
        brief='リングと中心コア', designOnly=True, bounds=bounds,
        elements=[
            dict(id='ring', shape='torus', mode='add', material='metal',
                 center=[12,6,12], axis='y', majorRadius=6, tubeRadius=1),
            dict(id='core', shape='box', mode='add', material='glass',
                 origin=[12,6,12], size=[1,1,1]),
        ])
    revised = copy.deepcopy(initial)
    revised['elements'][1]['material'] = 'glow'
    head = 'c'*40

    def fixture(directory, design, prompt, request_sha, previous=None):
        directory.mkdir()
        scene = compile_design(design)
        brief = hashlib.sha256(prompt.encode('utf-8')).hexdigest()
        common = dict(status='SOURCE_READY_REVIEW_ONLY', sourceVerified=True,
            worldContacts=0, worldWrites=0, constructionApproved=False,
            executionAllowed=False, artStatus='NOT_REVIEWED',
            BuildPlan={'operations': []}, model='qwen3:14b',
            sourceSha256=scene['sourceSha256'], geometrySha256=scene['geometrySha256'])
        report = dict(common, schema='mab-generic-review-run-v1',
                      requestSha256=brief, voxels=scene['stats']['voxels'],
                      generationMode='creation' if previous is None else 'revision')
        receipt = dict(common, schema='r125-studio-owned-result-v1',
            mode='generic-review' if previous is None else 'generic-revision',
            modelPostCount=1, automaticRetries=0, loadedModelObserved=True,
            unloadConfirmed=True, ownedServiceStopConfirmed=True,
            monitorStopConfirmed=True, projectLockReleased=True,
            gates=['BLOCKED']*9, requestSha256=request_sha, briefSha256=brief,
            headSha=head, runPath=str(directory.resolve()), reason=None)

        def write(name, value):
            (directory/name).write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
        if previous is not None:
            prior_scene = compile_design(previous)
            identity = dict(previousSourceSha256=prior_scene['sourceSha256'],
                            previousGeometrySha256=prior_scene['geometrySha256'])
            receipt.update(identity)
            report.update(identity)
            write('PREVIOUS_SOURCE.json', previous)
        write(RECEIPT_NAME, receipt)
        write('RUN_REPORT.json', report)
        write('MODEL_RESPONSE_ORIGINAL.txt', dict(design=design,
              explanation=prompt, assumptions=['試験用データ']))
        write('B143_SOURCE_REVIEW_ONLY.json', design)
        (directory/'REQUEST_ORIGINAL.txt').write_bytes(prompt.encode('utf-8'))
        return read_generic_run(directory,
            load_design=lambda p: read_external_b143_source(p, allow_v11_shapes=True),
            compile_design=compile_design, expected_prompt=prompt,
            expected_model='qwen3:14b', expected_request_sha=request_sha,
            expected_head=head, expected_previous_design=previous, bounds_limit=bounds)

    first = fixture(tmp_path/'create', initial, 'リングの試験用説明', 'a'*64)
    second = fixture(tmp_path/'revise', revised, '中心コアの材質変更', 'b'*64, initial)
    assert first['kind'] == 'new' and second['kind'] == 'revision'
    assert first['scene']['primitives'] == second['previousScene']['primitives']
    assert first['scene']['sourceSha256'] != second['scene']['sourceSha256']
    scope = dict(selected=[12,6,12], radius=0, min=[12,6,12], max=[12,6,12])
    delta = assert_changes_within_scope(first['scene'], second['scene'], scope)
    assert delta['counts']['added'] == delta['counts']['removed'] == 0
    assert delta['counts']['replaced'] == 1
    assert delta['replaced'][0][:3] == [12,6,12]
    outside = dict(selected=[0,0,0], radius=0, min=[0,0,0], max=[0,0,0])
    with pytest.raises(StudioError, match='範囲外'):
        assert_changes_within_scope(first['scene'], second['scene'], outside)

    meta = dict(draftKind='new', origin='new-ai', engineSha=V11_ENGINE_SHA,
        expectedHead=None, expectedHeadSnapshotSha256=None, provider='GENERIC_OWNED_REVIEW',
        model='qwen3:14b', editScope=scope, genericReview=second['genericReview'],
        previousDraft=dict(design=first['design'],
            sourceSha256=first['scene']['sourceSha256'],
            geometrySha256=first['scene']['geometrySha256'],
            provider='GENERIC_OWNED_REVIEW', model='qwen3:14b',
            editScope=None, genericReview=first['genericReview']))
    path = save_unapproved_draft(tmp_path/'draft.json', second['design'], meta,
        second['scene']['sourceSha256'], second['scene']['geometrySha256'], compile_design)
    design, loaded = read_unapproved_draft(path)
    restored = compile_design(design)
    assert restored['sourceSha256'] == loaded['sourceSha256']
    assert restored['geometrySha256'] == loaded['geometrySha256']
    assert restored['primitives'] == second['scene']['primitives']
    assert loaded['genericReview'] == second['genericReview']
    undo = restore_previous_draft(loaded, compile_design)
    assert undo['genericReview'] == first['genericReview']
    assert undo['scene']['primitives'] == first['scene']['primitives']
    assert compare_scenes(undo['scene'], restored) == delta
    assert json.loads(path.read_text(encoding='utf-8'))['status'] == 'UNAPPROVED'
    assert all(s['worldContacts'] == 0 and s['BuildPlan']['operations'] == []
               and s['stats']['constructionApproved'] is False for s in
               (first['scene'], second['scene'], restored, undo['scene']))

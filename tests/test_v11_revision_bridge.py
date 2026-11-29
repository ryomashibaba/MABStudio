"""No actual model, world, process, or saved revision is touched."""
import hashlib
import json
import copy
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core import SCHEMA, StudioError
from app.v11_revision_bridge import generate_revision_draft, MODEL, DIGEST
from app.examples import example_library
from app.v11_studio_generation import V11_HEAD


def test_revision_bridge_preserves_base_and_checks_receipt(tmp_path):
    base = tmp_path / 'base'
    base.mkdir()
    out = tmp_path / 'next'
    head = 'a' * 40
    instruction = '入口を明るくして使いやすくしてください。'
    sha = lambda x: hashlib.sha256(x).hexdigest()
    raw = b'{"schema":"original authored plan"}'
    brief = sha(instruction.encode())
    source = 'b' * 64
    geometry = 'c' * 64
    new_source = 'd' * 64
    new_geometry = 'e' * 64
    base_plan = 'f' * 64
    wire = '1' * 64
    def write(path, value):
        path.write_text(json.dumps(value), encoding='utf-8')
    def design(title):
        return {'schema': SCHEMA, 'designOnly': True, 'id': 'sample', 'title': title,
                'brief': 'test', 'bounds': {'width': 12, 'height': 12, 'depth': 12},
                'elements': [{'id': 'base', 'shape': 'box', 'mode': 'add', 'material': 'stone',
                              'origin': [2, 1, 2], 'size': [8, 3, 8]}]}
    def scene(s, g):
        return {'sourceSha256': s, 'geometrySha256': g, 'designOnly': True,
                'readiness': 'NOT_PREPARED', 'worldContacts': 0, 'worldCoordinates': None,
                'stats': {'constructionApproved': False}, 'BuildPlan': {'operations': []}}
    (base / 'MODEL_RESPONSE_ORIGINAL.txt').write_bytes(raw)
    write(base / 'RUN_REPORT.json', {'sourceVerified': True, 'model': MODEL,
        'sourceSha256': source, 'geometrySha256': geometry, 'originalSha256': sha(raw)})
    write(base / 'B143_SOURCE_REVIEW_ONLY.json', design('base'))
    current = scene(source, geometry)
    calls = []
    prepared = {'schema': 'r125-studio-revision-request-v1', 'mode': 'revision',
        'headSha': head, 'model': MODEL, 'briefSha256': brief, 'requestSha256': wire,
        'basePlanSha256': base_plan, 'sourceDiagnosisSha256': None, 'modelPostCount': 0,
        'endpoint': 'http://127.0.0.1:11435/v1/chat/completions', 'maxOutputTokens': 4096}
    bad = False
    def invoke(args):
        calls.append(args)
        if args[0] == '--prepare-studio-revision':
            return prepared
        assert args[:2] == ['--studio-revision-bounded', wire]
        out.mkdir()
        write(out / 'RUN_REPORT.json', {'sourceVerified': True, 'model': MODEL,
            'requestSha256': brief, 'revisionBasePlanSha256': base_plan, 'revisionDiagnosisSha256': None,
            'sourceSha256': new_source, 'geometrySha256': new_geometry})
        (out / 'REQUEST_ORIGINAL.txt').write_bytes(instruction.encode())
        (out / 'REVISION_BASE_PLAN.json').write_bytes(raw)
        write(out / 'B143_SOURCE_REVIEW_ONLY.json', design('revised'))
        return {**prepared, 'schema': 'r125-studio-owned-result-v1',
            'status': 'SOURCE_READY_REVIEW_ONLY', 'modelDigest': DIGEST, 'modelPostCount': 1,
            'sourceVerified': True, 'loadedModelObserved': True, 'unloadConfirmed': True,
            'ownedServiceStopConfirmed': True, 'monitorStopConfirmed': True, 'projectLockReleased': not bad,
            'automaticRetries': 0, 'worldContacts': 0, 'worldWrites': 0, 'artStatus': 'NOT_REVIEWED',
            'constructionApproved': False, 'executionAllowed': False, 'BuildPlan': {'operations': []},
            'resourceMode': 'BOUNDED_REAL_REQUEST_TRIAL', 'resourceSafetyCertified': False,
            'inferenceMemoryPeakCalibrated': False, 'resourceEvidenceSha256': '2' * 64,
            'gates': ['BLOCKED'] * 9, 'sourceSha256': new_source, 'geometrySha256': new_geometry,
            'runPath': str(out)}
    def compile_source(engine, doc):
        return current if doc['title'] == 'base' else scene(new_source, new_geometry)
    kwargs = dict(base_run=base, current_scene=current, instruction=instruction, output_dir=out,
                  engine=Path('unused'), head=head, invoke=invoke, compile_source=compile_source,
                  expected_report_sha256=sha((base / 'RUN_REPORT.json').read_bytes()))
    draft, result = generate_revision_draft(**kwargs)
    assert draft['title'] == 'revised'
    assert result['geometrySha256'] == new_geometry
    assert len(calls) == 2
    assert (base / 'MODEL_RESPONSE_ORIGINAL.txt').read_bytes() == raw
    import shutil
    shutil.rmtree(out)
    bad = True
    with pytest.raises(StudioError, match='RESULT_HOLD'):
        generate_revision_draft(**kwargs)
    assert len(calls) == 4
    shutil.rmtree(out)
    with pytest.raises(StudioError, match='CANCELLED'):
        generate_revision_draft(**kwargs, cancelled=lambda: True)
    assert len(calls) == 4
    assert not out.exists()
    (base / 'RUN_REPORT.json').write_bytes((base / 'RUN_REPORT.json').read_bytes() + b' ')
    with pytest.raises(StudioError, match='BASE_REPORT_CHANGED'):
        generate_revision_draft(**kwargs)
    assert len(calls) == 4


def test_v11_unapproved_studio_revision_uses_owned_bridge_and_updates_provenance(monkeypatch, tmp_path):
    import app.main as main

    original = example_library()
    revised = copy.deepcopy(original)
    revised['elements'][0]['material'] = 'oak_planks'
    old_run = {'directory': str(tmp_path / 'old'), 'sourceSha256': 'b' * 64,
               'reportSha256': '3' * 64}
    new_dir = tmp_path / 'new-run'
    new_dir.mkdir()
    prompt = '入口を保ち、室内の採光を改善してください。'
    report = {'requestSha256': hashlib.sha256(prompt.encode()).hexdigest(),
              'originalSha256': 'c' * 64, 'sourceSha256': 'd' * 64,
              'geometrySha256': 'e' * 64}
    (new_dir / 'RUN_REPORT.json').write_text(json.dumps(report), encoding='utf-8')
    receipt = {'basePlanSha256': 'f' * 64, 'sourceDiagnosisSha256': None}
    invoke_state = {'receipt': receipt}
    monkeypatch.setattr(main, 'v11_revision_cli_invoker',
        lambda **_kw: (new_dir, lambda _argv: {}, invoke_state))
    bridge_calls = []
    monkeypatch.setattr(main, 'generate_v11_revision_draft',
        lambda **kw: (bridge_calls.append(kw) or (revised, {'sourceSha256': 'd' * 64,
                                                             'geometrySha256': 'e' * 64})))
    delta = {'counts': {'added': 1, 'removed': 0, 'replaced': 0}}
    monkeypatch.setattr(main, 'assert_changes_within_scope', lambda *_args: delta)

    candidate = {'kind': 'new', 'design': original,
        'scene': {'sourceSha256': 'a' * 64, 'geometrySha256': '1' * 64},
        'engineSha': 'engine-sha', 'expectedHead': None,
        'provider': 'V11_R125_STUDIO', 'model': MODEL, 'v11Run': old_run}
    studio = object.__new__(main.Studio)
    studio.busy = False
    studio.pending_revision = candidate
    studio.manager = SimpleNamespace(active_path=Path('pinned-b143'), active_sha='engine-sha')
    studio.prompt = SimpleNamespace(get=lambda *_args: prompt)
    studio.llm_provider = SimpleNamespace(get=lambda: 'Ollama')
    studio.model = SimpleNamespace(get=lambda: MODEL)
    studio.fast_revision_mode = SimpleNamespace(get=lambda: False)
    studio.edit_scope = None
    studio.history = SimpleNamespace(head=lambda: None)
    studio.pending_events = SimpleNamespace(put=lambda *_args: None)
    studio.view_mode = SimpleNamespace(set=lambda *_args: None)
    studio.caption = SimpleNamespace(set=lambda *_args: None)
    studio.status = SimpleNamespace(set=lambda *_args: None)
    studio._refresh_view = lambda **_kw: None
    studio._refresh_buttons = lambda: None
    studio._start = lambda _title, work, done, **_kw: done(work())

    studio._revise_unapproved_generation()

    assert bridge_calls[0]['base_run'] == Path(old_run['directory'])
    assert bridge_calls[0]['head'] == V11_HEAD
    assert bridge_calls[0]['expected_report_sha256'] == old_run['reportSha256']
    assert candidate['design'] == revised
    assert candidate['v11Run']['directory'] == str(new_dir)
    assert candidate['v11Run']['provenance']['basePlanSha256'] == 'f' * 64
    assert candidate['previousDraft']['v11Run'] == old_run
    assert candidate['delta'] == delta

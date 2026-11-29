"""Unapproved proposal packages stay outside approved RevisionStore history."""
from __future__ import annotations

import copy
import json
import os

import pytest

from app import core, main as studio_main
from app.examples import example_library
from app.project_io import read_unapproved_draft, save_unapproved_draft
from tests.test_gui_review_flow import _complete, _scene, studio


def _metadata(**overrides):
    value = {
        'draftKind': 'new', 'origin': 'v11-external',
        'engineSha': core.BASELINE_SHA, 'expectedHead': None,
        'expectedHeadSnapshotSha256': None, 'provider': 'V11_EXTERNAL_SOURCE',
        'model': '',
    }
    value.update(overrides)
    return value


def test_unapproved_package_round_trip_and_tamper_hold(tmp_path):
    design = example_library()
    scene = _scene(design)
    destination = tmp_path / 'lakefront-unapproved.json'
    saved = save_unapproved_draft(destination, design, _metadata(),
                                  scene['sourceSha256'], scene['geometrySha256'],
                                  lambda _: scene)
    loaded, metadata = read_unapproved_draft(saved)
    assert loaded == design
    assert metadata['origin'] == 'v11-external'
    assert metadata['sourceSha256'] == scene['sourceSha256']
    assert metadata['geometrySha256'] == scene['geometrySha256']
    package = json.loads(saved.read_text(encoding='utf-8'))
    package['design']['title'] = 'edited'
    saved.write_text(json.dumps(package), encoding='utf-8')
    with pytest.raises(core.StudioError, match='改変|破損|内容改変'):
        read_unapproved_draft(saved)


def test_v11_run_pointer_survives_unapproved_package_round_trip(tmp_path):
    design = example_library()
    scene = _scene(design)
    run = tmp_path / 'v11-run'
    run.mkdir()
    report = run / 'RUN_REPORT.json'
    report.write_text('{"sourceVerified":true}', encoding='utf-8')
    pointer = {'directory': str(run),
               'reportSha256': __import__('hashlib').sha256(report.read_bytes()).hexdigest()}
    saved = save_unapproved_draft(
        tmp_path / 'v11-unapproved.json', design,
        _metadata(v11Run=pointer), scene['sourceSha256'], scene['geometrySha256'],
        lambda _: scene)
    _, metadata = read_unapproved_draft(saved)
    assert metadata['v11Run'] == pointer
    with pytest.raises(core.StudioError, match='V11実行元'):
        save_unapproved_draft(
            tmp_path / 'invalid-v11-unapproved.json', design,
            _metadata(v11Run={'directory': 'relative', 'reportSha256': 'f' * 64}),
            scene['sourceSha256'], scene['geometrySha256'], lambda _: scene)


def test_saved_unapproved_package_keeps_one_source_only_undo_snapshot(tmp_path):
    original = example_library()
    revised = copy.deepcopy(original)
    revised['title'] = '保存済み修正案'
    scenes = {original['title']: _scene(original), revised['title']: _scene(revised)}
    prior = {'design': original, 'sourceSha256': scenes[original['title']]['sourceSha256'],
             'geometrySha256': scenes[original['title']]['geometrySha256'],
             'provider': 'V11_R125_STUDIO', 'model': 'qwen3:14b'}
    saved = save_unapproved_draft(
        tmp_path / 'undo-unapproved.json', revised,
        _metadata(previousDraft=prior), scenes[revised['title']]['sourceSha256'],
        scenes[revised['title']]['geometrySha256'], lambda d: scenes[d['title']])
    loaded, metadata = read_unapproved_draft(saved)
    assert loaded == revised
    assert metadata['previousDraft']['design'] == original
    assert metadata['previousDraft']['sourceSha256'] == prior['sourceSha256']
    assert metadata['previousDraft']['geometrySha256'] == prior['geometrySha256']

def test_unapproved_package_holds_wrong_engine_and_compile_hash(tmp_path):
    design = example_library()
    scene = _scene(design)
    with pytest.raises(core.StudioError, match='固定B143'):
        save_unapproved_draft(tmp_path / 'wrong-engine.json', design,
            _metadata(engineSha='0' * 40), scene['sourceSha256'],
            scene['geometrySha256'], lambda _: scene)
    with pytest.raises(core.StudioError, match='SOURCE/geometry'):
        save_unapproved_draft(tmp_path / 'wrong-sha.json', design,
            _metadata(), scene['sourceSha256'], '0' * 64, lambda _: scene)


def test_gui_saves_and_reopens_as_unapproved_without_history_write(studio, monkeypatch):
    if os.name != 'nt' and not os.getenv('DISPLAY'):
        pytest.skip('GUI test needs DISPLAY (use xvfb-run -a on Linux)')
    app, _ = studio
    monkeypatch.setattr(studio_main.messagebox, 'showinfo', lambda *a, **k: None)
    design = copy.deepcopy(example_library())
    design['title'] = '湖畔の船史資料館'
    scene = _scene(design)
    monkeypatch.setattr(studio_main, 'run_bridge', lambda _, d: _scene(d))
    head_before = app.history.head()
    revisions_before = sorted(p.name for p in (app.manager.root / 'projects' / 'revisions').glob('*.json'))
    app._hold_generated_candidate(design, scene, 'V11_EXTERNAL_SOURCE', '',
                                  head_before['revisionId'])
    app.export_draft_source()
    _complete(app)
    paths = list((app.manager.root / 'unapproved-drafts').glob('*.json'))
    assert len(paths) == 1
    assert app.history.head()['revisionId'] == head_before['revisionId']
    assert sorted(p.name for p in (app.manager.root / 'projects' / 'revisions').glob('*.json')) == revisions_before
    app.pending_revision = None
    assert app._open_saved_unapproved_filename(paths[0])
    _complete(app)
    assert app.pending_revision['kind'] == 'new'
    assert app.pending_revision['provider'] == 'V11_EXTERNAL_SOURCE'
    assert app.pending_revision['design'] == design
    assert app.pending_revision['scene']['sourceSha256'] == scene['sourceSha256']
    assert app.pending_revision['scene']['geometrySha256'] == scene['geometrySha256']
    assert app.history.head()['revisionId'] == head_before['revisionId']
    assert sorted(p.name for p in (app.manager.root / 'projects' / 'revisions').glob('*.json')) == revisions_before


def test_saved_v11_draft_keeps_private_revision_origin_and_holds_changed_report(
        studio, monkeypatch, tmp_path):
    app, _ = studio
    monkeypatch.setattr(studio_main.messagebox, 'showinfo', lambda *a, **k: None)
    monkeypatch.setattr(studio_main.messagebox, 'showerror', lambda *a, **k: None)
    design = copy.deepcopy(example_library())
    scene = _scene(design)
    monkeypatch.setattr(studio_main, 'run_bridge', lambda _, d: _scene(d))
    head = app.history.head()
    run_dir = tmp_path / 'owned-run'
    run_dir.mkdir()
    report = run_dir / 'RUN_REPORT.json'
    report.write_text('{"sourceVerified":true}', encoding='utf-8')
    pointer = {'directory': str(run_dir),
               'reportSha256': __import__('hashlib').sha256(report.read_bytes()).hexdigest()}
    app._hold_generated_candidate(design, scene, 'V11_R125_STUDIO', 'qwen3:14b',
                                  head['revisionId'])
    app.pending_revision['v11Run'] = pointer
    app.export_draft_source()
    _complete(app)
    path = next((app.manager.root / 'unapproved-drafts').glob('*.json'))
    _, metadata = read_unapproved_draft(path)
    assert metadata['origin'] == 'v11-external'
    assert metadata['v11Run'] == pointer
    app.pending_revision = None
    assert app._open_saved_unapproved_filename(path)
    _complete(app)
    assert app.pending_revision is not None, app.status.get()
    assert app.pending_revision['v11Run'] == pointer
    assert app.pending_revision['provider'] == 'V11_R125_STUDIO'

    report.write_text('{"sourceVerified":false}', encoding='utf-8')
    app.pending_revision = None
    app._open_saved_unapproved_filename(path)
    _complete(app)
    assert app.pending_revision is None


def test_saved_revised_draft_reloads_and_undoes_to_original_v11_source(
        studio, monkeypatch, tmp_path):
    app, _ = studio
    monkeypatch.setattr(studio_main.messagebox, 'showinfo', lambda *a, **k: None)
    monkeypatch.setattr(studio_main.messagebox, 'showerror', lambda *a, **k: None)
    original = copy.deepcopy(example_library())
    revised = copy.deepcopy(original)
    revised['title'] = '観光案内所の修正版'
    original_scene, revised_scene = _scene(original), _scene(revised)
    monkeypatch.setattr(studio_main, 'run_bridge', lambda _, d: _scene(d))
    head = app.history.head()
    run_dir = tmp_path / 'owned-run'
    run_dir.mkdir()
    report = run_dir / 'RUN_REPORT.json'
    report.write_text('{"sourceVerified":true}', encoding='utf-8')
    pointer = {'directory': str(run_dir),
               'reportSha256': __import__('hashlib').sha256(report.read_bytes()).hexdigest()}
    app._hold_generated_candidate(revised, revised_scene, 'Ollama', 'qwen3:14b',
                                  head['revisionId'])
    app.pending_revision['v11Run'] = pointer
    app.pending_revision['previousDraft'] = {
        'design': original, 'scene': original_scene,
        'provider': 'V11_R125_STUDIO', 'model': 'qwen3:14b',
        'editScope': None, 'v11Run': pointer,
    }
    app.export_draft_source()
    _complete(app)
    path = next((app.manager.root / 'unapproved-drafts').glob('*.json'))
    _, metadata = read_unapproved_draft(path)
    assert metadata['previousDraft']['design'] == original
    assert metadata['previousDraft']['v11Run'] == pointer

    app.pending_revision = None
    assert app._open_saved_unapproved_filename(path)
    _complete(app)
    candidate = app.pending_revision
    assert candidate['design'] == revised
    assert candidate['previousDraft']['design'] == original
    assert candidate['previousDraft']['v11Run'] == pointer
    app.undo_unapproved_draft()
    _complete(app)
    assert app.pending_revision['design'] == original
    assert app.pending_revision['v11Run'] == pointer
    assert 'previousDraft' not in app.pending_revision
    assert app.history.head()['revisionId'] == head['revisionId']


def test_unapproved_revision_round_trip_keeps_diff_and_base_head(studio, monkeypatch):
    app, _ = studio
    monkeypatch.setattr(studio_main.messagebox, 'showinfo', lambda *a, **k: None)
    monkeypatch.setattr(studio_main, 'run_bridge', lambda _, d: _scene(d))
    head = app.history.head()
    app.revise_design()
    _complete(app)
    candidate = app.pending_revision
    assert candidate['kind'] == 'revision'
    assert candidate['expectedHead'] == head['revisionId']
    app.export_draft_source()
    _complete(app)
    path = next((app.manager.root / 'unapproved-drafts').glob('*.json'))
    design, metadata = read_unapproved_draft(path)
    assert metadata['draftKind'] == 'revision'
    assert metadata['origin'] == 'revision'
    assert metadata['parentId'] == metadata['expectedHead'] == head['revisionId']
    assert design == candidate['design']

    app.pending_revision = None
    assert app._open_saved_unapproved_filename(path)
    _complete(app)
    restored = app.pending_revision
    assert restored['kind'] == 'revision'
    assert restored['parentId'] == head['revisionId']
    assert restored['delta']['newGeometrySha256'] == restored['scene']['geometrySha256']
    assert app.history.head()['revisionId'] == head['revisionId']


def test_saved_draft_stops_when_approved_head_has_changed(studio, monkeypatch):
    app, _ = studio
    monkeypatch.setattr(studio_main.messagebox, 'showerror', lambda *a, **k: None)
    design = copy.deepcopy(example_library())
    design['title'] = 'stale lakefront draft'
    scene = _scene(design)
    monkeypatch.setattr(studio_main, 'run_bridge', lambda _, d: _scene(d))
    head = app.history.head()
    path = save_unapproved_draft(
        app.manager.root / 'unapproved-drafts' / 'stale.json', design,
        _metadata(expectedHead=head['revisionId'],
                  expectedHeadSnapshotSha256=head['snapshotSha256']),
        scene['sourceSha256'], scene['geometrySha256'], lambda _: scene)
    # Advance the approved history through the existing explicit approval path.
    revised = copy.deepcopy(example_library())
    revised['title'] = 'approved next head'
    app.history.commit(revised, _scene(revised), engine_commit=core.BASELINE_SHA,
                       expected_head_id=head['revisionId'])
    before = app.history.head()['revisionId']
    app._open_saved_unapproved_filename(path)
    _complete(app)
    assert app.pending_revision is None
    assert app.history.head()['revisionId'] == before
    assert path.exists()

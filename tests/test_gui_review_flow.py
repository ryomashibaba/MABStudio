"""Actual Tkinter review controls; simulated local model, NO Minecraft/real AI."""
from __future__ import annotations
import copy
import hashlib
import os
from pathlib import Path
import threading
import time
import pytest
from app import core
from app.examples import example_library
from app import main as studio_main


def _scene(design, material='stone'):
    # Fixture respects RevisionStore's verified-source fields.
    digest = hashlib.sha256((design['title']+material).encode()).hexdigest()
    cells = [[x,1,z,0,0] for x in range(3,6) for z in range(3,5)]
    if material=='glass':
        cells[0][3]=1
    return {'title':design['title'], 'designOnly':True, 'readiness':'NOT_PREPARED',
            'worldContacts':0,'worldCoordinates':None,'BuildPlan':{'operations':[]},
            'stats':{'voxels':len(cells),'constructionApproved':False},
            'sourceSha256':digest,'geometrySha256':digest,'layerNames':['stone','glass'],
            'primitives':cells,'bounds':{'minX':3,'maxX':5,'minY':1,'maxY':1,'minZ':3,'maxZ':4}}


@pytest.fixture
def studio(tmp_path,monkeypatch):
    if os.name!='nt' and not os.getenv('DISPLAY'):
        pytest.skip('GUI test needs DISPLAY (use xvfb-run -a on Linux)')
    class Manager:
        root=tmp_path
        active_sha=core.BASELINE_SHA
        active_path=tmp_path/'fixed-engine'
        state={'tracked_branch':core.DEFAULT_BRANCH}
    monkeypatch.setattr(studio_main,'EngineManager',Manager)
    orig=example_library()
    revised=copy.deepcopy(orig)
    revised['title']='approved draft candidate'
    scenes={orig['title']:_scene(orig),revised['title']:_scene(revised,'glass')}
    calls=[]
    def fake_bridge(engine, design):
        calls.append(design['title'])
        return copy.deepcopy(scenes[design['title']])
    monkeypatch.setattr(studio_main,'run_bridge',fake_bridge)
    monkeypatch.setattr(studio_main,'ask_llm',lambda *a,**kw:copy.deepcopy(revised))
    monkeypatch.setattr(studio_main,'verify_loaded_model', lambda provider,model: {'loaded': True, 'inferenceModel': model})
    root=studio_main.Studio()
    # This fixture represents an already opened project, not startup QA.
    # Keep deferred startup/model discovery from racing test-supplied state.
    root.after_cancel(root._startup_after)
    root.model.set('fixture-model')
    root.prompt.insert('1.0', '現在の作品を修正してください。')
    root._display_design(orig,scenes[orig['title']],'OFFLINE_SAMPLE','','original')
    try:
        yield root,calls
    finally:
        for pending in root.tk.call('after', 'info'):
            try: root.after_cancel(pending)
            except Exception: pass
        root.destroy()


def _complete(root,limit=3.0):
    end=time.monotonic()+limit
    while root.busy and time.monotonic()<end:
        root.update()
        time.sleep(.02)
    root.update()
    assert not root.busy,'worker hung during GUI review test'


def test_ai_draft_never_commits_until_explicit_approval(studio):
    app,calls=studio
    initial=app.history.head()
    original_src=(app.manager.root/'outputs'/'latest-design.json').read_bytes()
    app.revise_design()
    _complete(app)
    assert app.pending_revision is not None
    # A real review must identify the changed design declaration, not just
    # report a B143 voxel count and invite an uninformed approval.
    assert '修正内容：' in app.caption.get()
    assert '3Dと動線を確認' in app.caption.get()
    assert app.history.head()['revisionId']==initial['revisionId']
    assert (app.manager.root/'outputs'/'latest-design.json').read_bytes()==original_src
    # A user decides from the full revised building; delta is optional.
    assert app.view_mode.get()=='修正案（未承認）'
    assert app.preview.scene['geometrySha256']==app.pending_revision['scene']['geometrySha256']
    app.view_mode.set('変更差分')
    app._refresh_view()
    assert app.preview.scene['previewOnly'] is True
    app.view_mode.set('修正案（未承認）')
    app._refresh_view()
    assert app.preview.scene['geometrySha256']==app.pending_revision['scene']['geometrySha256']
    assert 'disabled' not in app.approve_draft_btn.state()
    assert 'disabled' not in app.reject_draft_btn.state()
    # Approved source remains unchanged during candidate review.
    assert app.design['title']==initial['design']['title']
    app.approve_revision()
    _complete(app)
    assert calls.count('approved draft candidate')>=2
    assert app.pending_revision is None
    assert app.history.head()['parentId']==initial['revisionId']
    assert app.history.head()['design']['title']=='approved draft candidate'
    assert app.history.head()['worldWrites']==0
    assert app.view_mode.get()=='作品のみ'
    assert app.preview.scene['geometrySha256']==app.scene['geometrySha256']
    assert 'disabled' in app.approve_draft_btn.state()


def test_reject_discards_candidate_without_touching_history(studio):
    app,_=studio
    start=app.history.head()['revisionId']
    app.revise_design()
    _complete(app)
    app.reject_revision()
    assert app.pending_revision is None
    assert app.history.head()['revisionId']==start
    assert app.view_mode.get()=='作品のみ'
    assert 'disabled' not in app.revise_btn.state()


def test_cancel_requested_revision_is_discarded_without_history_write(studio,monkeypatch):
    app,calls=studio
    before=app.history.head()
    output=(app.manager.root/'outputs'/'latest-design.json').read_bytes()
    entered=threading.Event();release=threading.Event()
    def slow_double(*args,**kwargs):
        entered.set()
        release.wait(2)
        return copy.deepcopy(example_library())
    monkeypatch.setattr(studio_main,'ask_llm',slow_double)
    app.prompt.insert('1.0','窓を修正')
    app.revise_design()
    assert entered.wait(1)
    app.update()
    assert 'disabled' not in app.cancel_btn.state()
    app.cancel_btn.invoke()
    assert 'サーバー側の推論停止は未確認' in app.status.get()
    release.set()
    _complete(app)
    assert 'キャンセル済み' in app.status.get()
    assert app.pending_revision is None
    assert app.history.head()['revisionId']==before['revisionId']
    assert (app.manager.root/'outputs'/'latest-design.json').read_bytes()==output
    assert calls.count('approved draft candidate')==0
    assert 'disabled' in app.cancel_btn.state()
    assert 'disabled' not in app.generate_btn.state()
    assert 'disabled' not in app.revise_btn.state()


def test_generate_cancel_before_v11_dispatch_discards_without_post(studio,monkeypatch):
    app,calls=studio
    app.llm_provider.set('Ollama')
    app.model.set(studio_main.V11_STUDIO_MODEL)
    before=app.history.head()
    output=(app.manager.root/'outputs'/'latest-design.json').read_bytes()
    entered=threading.Event();release=threading.Event()
    def owner(*,node_exe,prompt,model,bounded,cancel_event,on_execution_start):
        assert model == studio_main.V11_STUDIO_MODEL and bounded is True
        entered.set()
        release.wait(2)
        assert cancel_event.is_set()
        raise RuntimeError('CANCELLED_BEFORE_STUDIO_NEW_POST')
    monkeypatch.setattr(studio_main,'run_v11_studio_generation',owner)
    monkeypatch.setattr(studio_main,'ask_llm',lambda *a,**kw:pytest.fail('legacy model call'))
    app.prompt.insert('1.0','未来的な建物を作る')
    app.generate()
    assert entered.wait(1)
    app.update()
    assert 'disabled' not in app.cancel_btn.state()
    app.cancel_btn.invoke()
    release.set()
    _complete(app)
    assert calls==[]
    assert app.history.head()['revisionId']==before['revisionId']
    assert (app.manager.root/'outputs'/'latest-design.json').read_bytes()==output
    assert app.current_snapshot['revisionId']==before['revisionId']
    assert app.pending_revision is None
    assert 'キャンセル済み' in app.status.get()
    assert 'disabled' in app.cancel_btn.state()
    assert 'disabled' not in app.generate_btn.state()


def test_generate_disables_cancel_after_v11_dispatch_until_owner_settles(studio,monkeypatch):
    app,calls=studio
    before=app.history.head()
    output=(app.manager.root/'outputs'/'latest-design.json').read_bytes()
    entered=threading.Event();release=threading.Event();events=[]
    monkeypatch.setattr(studio_main,'ask_llm',lambda *a,**kw:copy.deepcopy(example_library()))
    install_owned_generation_double(app,monkeypatch,lambda:studio_main.ask_llm(),
                                   after_dispatch=(entered,release,events))
    app.prompt.insert('1.0','未来的な建物を作る')
    app.generate()
    end=time.monotonic()+1
    while not entered.is_set() and time.monotonic()<end:
        app.update();time.sleep(.01)
    assert entered.is_set()
    assert len(events)==1 and not events[0].is_set()
    assert 'disabled' in app.cancel_btn.state()
    app.cancel_btn.invoke()
    assert not events[0].is_set()
    release.set()
    _complete(app)
    assert app.history.head()['revisionId']==before['revisionId']
    assert (app.manager.root/'outputs'/'latest-design.json').read_bytes()==output
    assert app.current_snapshot['revisionId']==before['revisionId']
    assert app.pending_revision is not None
    assert app.pending_revision['kind']=='new'
    assert 'disabled' in app.cancel_btn.state()
    assert 'disabled' in app.generate_btn.state()
    assert 'disabled' not in app.revise_btn.state()


def test_restart_restore_and_reopen_keeps_append_only_history(studio):
    app,_=studio
    original=app.history.head()
    app.revise_design();_complete(app)
    app.approve_revision();_complete(app)
    approved=app.history.head()
    assert approved['parentId']==original['revisionId']
    assert approved['sourceSha256']!=original['sourceSha256']
    assert approved['geometrySha256']!=original['geometrySha256']
    app.destroy()

    restarted=studio_main.Studio()
    restarted.model.set('fixture-model')
    try:
        items=restarted.history.list_saved()
        assert {item['revisionId'] for item in items}>={original['revisionId'],approved['revisionId']}
        restarted.load_saved_design();_complete(restarted)
        assert restarted.current_snapshot['revisionId']==approved['revisionId']
        assert restarted.scene['sourceSha256']==approved['sourceSha256']
        assert restarted.scene['geometrySha256']==approved['geometrySha256']
        restarted.restore_previous();_complete(restarted)
        restored=restarted.history.head()
        assert restored['operation']=='restore'
        assert restored['parentId']==approved['revisionId']
        assert restored['sourceSha256']==original['sourceSha256']
        assert restored['geometrySha256']==original['geometrySha256']
        restarted._open_saved_revision(approved['revisionId']);_complete(restarted)
        reopened=restarted.history.head()
        assert reopened['revisionId']==approved['revisionId']
        assert reopened['sourceSha256']==approved['sourceSha256']
        assert reopened['geometrySha256']==approved['geometrySha256']
        snapshots=restarted.history.list_saved()
        assert len(snapshots)==3
    finally:
        for pending in restarted.tk.call('after','info'):
            try:restarted.after_cancel(pending)
            except Exception:pass
        restarted.destroy()


def test_old_cancelled_model_progress_cannot_replace_new_request_status(studio):
    app, _ = studio
    old = threading.Event()
    old.set()
    current = threading.Event()
    app.busy = True
    app._active_cancel_event = current
    app.status.set('新しい操作が開始されました')
    app.pending_events.put(('progress','LOCAL_LLM','前の推論の古い進捗', None, True, old))
    app.pending_events.put(('progress','LOCAL_LLM','現在の推論', None, True, current))
    app._poll()
    assert app.status.get() == '現在の推論'
    app.busy = False
    app._active_cancel_event = None


def test_closing_gui_requests_cancellation_of_active_model(studio):
    app, _ = studio
    event = threading.Event()
    app._active_cancel_event = event
    app.destroy()
    assert event.is_set()


def test_draft_before_after_preserves_camera_and_section(studio):
    """A/B comparisons must not lose the user's interior inspection view."""
    app, _ = studio
    original = app.scene
    saved_id = app.history.head()['revisionId']
    app.prompt.delete('1.0', 'end')
    app.prompt.insert('1.0', '屋根の材質だけ変更して')
    app.revise_design()
    _complete(app)
    assert app.pending_revision is not None
    revised = app.pending_revision['scene']
    assert app.view_mode.get() == '修正案（未承認）'
    assert app.compare_draft_btn.cget('text') == '元の作品を見る'
    app.preview.zoom = 2.25
    app.preview.pan_x = 31.5
    app.preview.pan_y = -14.0
    app.preview.angle = 1.1
    app.section_enabled.set(True)
    app.section_level.set(1)
    app._section_changed()
    baseline = (app.preview.zoom, app.preview.pan_x, app.preview.pan_y,
                app.preview.angle, app.preview.section_level)

    app.compare_draft_btn.invoke()
    assert app.view_mode.get() == '作品のみ'
    assert app.preview.scene['geometrySha256'] == original['geometrySha256']
    assert app.compare_draft_btn.cget('text') == '修正案を見る'
    assert (app.preview.zoom, app.preview.pan_x, app.preview.pan_y,
            app.preview.angle, app.preview.section_level) == baseline

    app.compare_draft_btn.invoke()
    assert app.preview.scene['geometrySha256'] == revised['geometrySha256']
    assert app.compare_draft_btn.cget('text') == '元の作品を見る'
    assert (app.preview.zoom, app.preview.pan_x, app.preview.pan_y,
            app.preview.angle, app.preview.section_level) == baseline

    # The existing view selector also retains the inspection camera.
    app.view_mode.set('変更差分')
    app.view_box.event_generate('<<ComboboxSelected>>')
    app.update()
    assert app.preview.scene.get('previewOnly') is True
    assert (app.preview.zoom, app.preview.pan_x, app.preview.pan_y,
            app.preview.angle, app.preview.section_level) == baseline
    assert app.history.head()['revisionId'] == saved_id
    app.reject_revision()
    assert 'disabled' in app.compare_draft_btn.state()
    assert app.history.head()['revisionId'] == saved_id


def test_draft_review_controls_fit_on_minimum_window(studio):
    app, _ = studio
    app.revise_design()
    _complete(app)
    app.geometry('990x690+0+0')
    app.update()
    right_edge = app.viewer_host.winfo_rootx() + app.viewer_host.winfo_width()
    for btn in (app.approve_draft_btn, app.reject_draft_btn, app.compare_draft_btn):
        assert btn.winfo_ismapped()
        assert btn.winfo_rootx() + btn.winfo_width() <= right_edge, btn.cget('text')


def install_owned_generation_double(app, monkeypatch, answer, *, after_dispatch=None):
    """Test-only settled owner/reader doubles; keep real GUI routing/review.

    The actual receipt reader and compiler contract have separate integration
    tests. No PRIVATE, model POST, or real approval is performed here.
    """
    app.llm_provider.set('Ollama')
    app.model.set(studio_main.V11_STUDIO_MODEL)
    app.prompt_mode.set('new')
    if not app.prompt.get('1.0', 'end').strip():
        app.prompt.insert('1.0', '新しい作品を作ってください。')
    receipts = {}
    def owner(*, node_exe, prompt, model, bounded, cancel_event, on_execution_start):
        assert model == studio_main.V11_STUDIO_MODEL and bounded is True
        assert not cancel_event.is_set()
        on_execution_start()
        if after_dispatch is not None:
            entered, release, events = after_dispatch
            events.append(cancel_event)
            entered.set()
            release.wait(2)
        if cancel_event.is_set():
            raise RuntimeError('CANCELLED_BEFORE_STUDIO_NEW_POST')
        design = answer()
        scene = studio_main.run_bridge(app.manager.active_path, design)
        brief_sha = hashlib.sha256(prompt.encode('utf-8')).hexdigest()
        report = dict(requestSha256=brief_sha, sourceSha256=scene['sourceSha256'],
                      geometrySha256=scene['geometrySha256'], originalSha256='0'*64)
        receipt = dict(briefSha256=brief_sha, sourceSha256=report['sourceSha256'],
                       geometrySha256=report['geometrySha256'])
        directory = app.manager.root/'fixture-owned-run'
        receipts[directory] = dict(design=design, scene=scene, report=report,
                                   reportSha256='1'*64, provenance='TEST_DOUBLE')
        return receipt, directory
    def reader(directory, *, load_design, compile_design, expected_prompt, expected_model):
        result = receipts[directory]
        assert expected_model == studio_main.V11_STUDIO_MODEL
        assert result['report']['requestSha256'] == hashlib.sha256(expected_prompt.encode('utf-8')).hexdigest()
        # Recompile at the GUI acceptance boundary, even with a fixture receipt.
        assert compile_design(result['design']) == result['scene']
        return copy.deepcopy(result)
    monkeypatch.setattr(studio_main, 'run_v11_studio_generation', owner)
    monkeypatch.setattr(studio_main, 'read_v11_run', reader)
    monkeypatch.setattr(studio_main, 'node_binary', lambda: 'fixture-node')

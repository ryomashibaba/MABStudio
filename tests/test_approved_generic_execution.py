"""Headless regression of the production Studio entry; owner/GUI mocked."""
import ast
import copy
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch
from app.generic_generation import generic_hold_message
from app.generic_generation import (MODEL, ENDPOINT, PRIVATE_APPROVAL_ENV,
                                    generic_studio_approval_environment)
from app.revisions import assert_prepared_edit_scope
from app.core import StudioError

V11_ENGINE_SHA = 'e' * 40
GENERIC_AUTHORING_MODE = 'generic'


node_binary = Mock(return_value='node')
run_bridge = Mock()
run_prepared_generic = Mock()


def load_method():
    path = Path(__file__).resolve().parents[1] / 'app' / 'main.py'
    tree = ast.parse(path.read_text(encoding='utf-8-sig'), filename=str(path))
    studio = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Studio')
    names = {'execute_approved_generic', '_check_generic_terrain_context', '_check_generic_scope'}
    methods = [n for n in studio.body if isinstance(n, ast.FunctionDef) and n.name in names]
    if {n.name for n in methods} != names:
        raise AssertionError('Expected production methods missing')
    cls = ast.ClassDef(name='Studio', bases=[], keywords=[], body=methods, decorator_list=[])
    module = ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[]))
    ns = dict(globals())
    exec(compile(module, str(path), 'exec'), ns)
    return ns['Studio']


Studio = load_method()


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name) / 'run'
        self.sha = 'a' * 64
        self.s = s = Studio()
        s.busy = s._closed = False
        s.manager = SimpleNamespace(active_path=Path(tmp.name), active_sha=V11_ENGINE_SHA)
        s.history = Mock()
        s.history.head.return_value = None
        s.status = Mock()
        s.pending_revision = None
        s.terrain = None
        s.edit_scope = None
        s._coords = Mock(return_value=(1, 2, 3))
        s.prompt = Mock()
        s.prompt.get.return_value = 'visible prompt'
        s.model = Mock()
        s.model.get.return_value = MODEL
        s.prompt_mode = Mock()
        s.prompt_mode.get.return_value = 'new'
        s.generic_terrain_enabled = Mock()
        s.generic_terrain_enabled.get.return_value = False
        s.llm_provider = Mock()
        s.llm_provider.get.return_value = 'Ollama'
        s._generic_prepared_request = dict(schema='mab-generic-review-request-v1',
            purpose='GENERIC_B143_REVIEW', requestSha256=self.sha, briefSha256='d'*64,
            headSha='c'*40, model=MODEL, endpoint=ENDPOINT, maxOutputTokens=4096,
            modelPostCount=0, studioExpectedHead=None,
            studioExpectedHeadSnapshotSha256=None, mode='creation', outDir=str(self.out),
            studioPrompt='fixture', studioInputPrompt='visible prompt',
            studioInputModel=MODEL, studioInputMode='new', studioTerrainEnabled=False)
        s.accept_prepared_generic = Mock(return_value=True)
        s._check_generic_draft_base = Mock()
        s._start = Mock()
        run_prepared_generic.reset_mock(side_effect=True, return_value=True)
        run_bridge.reset_mock(side_effect=True, return_value=True)

    def launch(self):
        with patch.dict(os.environ, {PRIVATE_APPROVAL_ENV: 'stale approval'}):
            return self.s.execute_approved_generic()

    def callbacks(self):
        return self.s._start.call_args.args[1:]

    def test_success_once(self):
        self.assertTrue(self.launch())
        work, done = self.callbacks()

        def owner(**kw):
            expected = generic_studio_approval_environment(
                {}, self.s._generic_prepared_request)[PRIVATE_APPROVAL_ENV]
            self.assertEqual(kw['approved_environ'][PRIVATE_APPROVAL_ENV],
                             expected)
            self.assertNotEqual(kw['approved_environ'][PRIVATE_APPROVAL_ENV], 'stale approval')
            self.received_env = dict(kw['approved_environ'])
            return {'status': 'SOURCE_READY_REVIEW_ONLY'}, self.out

        run_prepared_generic.side_effect = owner
        done(work())
        self.s.accept_prepared_generic.assert_called_once()
        self.assertFalse(self.launch())
        run_prepared_generic.assert_called_once()
        self.assertNotIn(PRIVATE_APPROVAL_ENV, os.environ)

    def test_wrong_sha(self):
        self.s._generic_prepared_request['modelPostCount'] = 1
        self.assertFalse(self.launch())
        self.s._start.assert_not_called()

    def test_busy_closed(self):
        for attr in ('busy', '_closed'):
            setattr(self.s, attr, True)
            self.assertFalse(self.launch())
            setattr(self.s, attr, False)
        self.s._start.assert_not_called()

    def test_old_engine(self):
        self.s.manager.active_sha = 'old'
        self.assertFalse(self.launch())
        self.s._start.assert_not_called()

    def test_head_changed(self):
        self.s.history.head.return_value = dict(revisionId='new', snapshotSha256='changed')
        self.assertFalse(self.launch())
        self.s._start.assert_not_called()

    def test_existing_output(self):
        self.out.mkdir()
        self.assertFalse(self.launch())
        self.s._start.assert_not_called()

    def test_hold_no_retry(self):
        self.assertTrue(self.launch())
        work, done = self.callbacks()
        run_prepared_generic.return_value = ({'status': 'HOLD', 'reason': 'GENERIC_APPROVAL_DENIED',
                                              'modelPostCount': 0}, None)
        done(work())
        self.assertIn('GENERIC_APPROVAL_DENIED', self.s.status.set.call_args.args[0])
        self.s.accept_prepared_generic.assert_not_called()
        self.assertFalse(self.launch())
        run_prepared_generic.assert_called_once()

    def test_exception_redacted_no_retry(self):
        self.assertTrue(self.launch())
        work, done = self.callbacks()
        run_prepared_generic.side_effect = RuntimeError('private fixture secret')
        with self.assertRaises(StudioError) as e:
            work()
        self.assertNotIn('secret', str(e.exception))
        self.assertFalse(self.launch())
        self.s.accept_prepared_generic.assert_not_called()

    def test_wrong_result_dir(self):
        self.assertTrue(self.launch())
        work, done = self.callbacks()
        run_prepared_generic.return_value = ({'status': 'SOURCE_READY_REVIEW_ONLY'}, self.out.parent / 'other')
        with self.assertRaises(StudioError):
            done(work())
        self.s.accept_prepared_generic.assert_not_called()

    def test_changed_request(self):
        self.assertTrue(self.launch())
        work, done = self.callbacks()
        self.s._generic_prepared_request = None
        run_prepared_generic.return_value = ({'status': 'SOURCE_READY_REVIEW_ONLY'}, self.out)
        done(work())
        self.s.accept_prepared_generic.assert_not_called()

    def test_changed_visible_prompt_cannot_authorize_prepared_request(self):
        self.s.prompt.get.return_value = 'different visible prompt'
        self.assertFalse(self.launch())
        self.s._start.assert_not_called()

    def revision(self):
        s = self.s
        p = s._generic_prepared_request
        h = dict(revisionId='r', snapshotSha256='snap', authoringMode=GENERIC_AUTHORING_MODE,
                 design={'id': 'reef'}, sourceSha256='e'*64, geometrySha256='f'*64)
        s.history.head.return_value = h
        s.current_snapshot = {'revisionId': 'r'}
        s.design = h['design']
        s.scene = dict(sourceSha256='e'*64, geometrySha256='f'*64)
        p.update(mode='revision', studioExpectedHead='r', studioExpectedHeadSnapshotSha256='snap',
                 studioParentId='r', previousSourceSha256='e'*64, previousGeometrySha256='f'*64,
                 studioEditScope=None)
        return p

    def test_saved_revision(self):
        self.revision()
        self.assertTrue(self.launch())
        work, done = self.callbacks()
        run_bridge.return_value = self.s.scene
        run_prepared_generic.return_value = ({'status': 'SOURCE_READY_REVIEW_ONLY'}, self.out)
        done(work())
        run_bridge.assert_called_once()
        self.s.accept_prepared_generic.assert_called_once()

    def test_changed_scope_refuses_before_owner_launch(self):
        p = self.revision()
        p['studioEditScope'] = dict(selected=[1,2,3], radius=1, min=[0,1,2], max=[2,3,4])
        self.assertFalse(self.launch())
        self.s._start.assert_not_called()
        run_prepared_generic.assert_not_called()
        self.s.edit_scope = copy.deepcopy(p['studioEditScope'])
        self.assertTrue(self.launch())

    def test_bad_revision_source(self):
        self.revision()
        self.assertTrue(self.launch())
        work, done = self.callbacks()
        run_bridge.return_value = dict(sourceSha256='wrong', geometrySha256='geo')
        with self.assertRaises(StudioError):
            work()
        run_prepared_generic.assert_not_called()
        self.s.accept_prepared_generic.assert_not_called()

    def test_draft_revision(self):
        p = self.revision()
        p['studioDraftRevision'] = True
        self.s.pending_revision = {'design': {'id': 'reef'}}
        self.assertTrue(self.launch())
        work, done = self.callbacks()
        run_bridge.return_value = self.s.scene
        run_prepared_generic.return_value = ({'status': 'SOURCE_READY_REVIEW_ONLY'}, self.out)
        done(work())
        self.s._check_generic_draft_base.assert_called_once()
        self.s.accept_prepared_generic.assert_called_once()

    def test_terrain_changed(self):
        self.s._generic_prepared_request.update(studioTerrainAnchor=[1, 2, 3],
            studioTerrainArchiveSha256='archive', studioTerrainEnabled=True)
        self.s.generic_terrain_enabled.get.return_value = True
        self.s.terrain = {'archiveSha256': 'another'}
        self.assertFalse(self.launch())
        self.s._start.assert_not_called()
        self.s.terrain = {'archiveSha256': 'archive'}
        self.s._coords.return_value = (3, 2, 1)
        self.assertFalse(self.launch())
        self.s._start.assert_not_called()
        self.s._coords.return_value = (1, 2, 3)
        self.assertTrue(self.launch())

    def test_pending_conflict(self):
        self.s.pending_revision = {}
        self.assertFalse(self.launch())
        self.s._start.assert_not_called()


if __name__ == '__main__':
    unittest.main()

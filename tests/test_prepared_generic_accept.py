"""Headless UI-method regressions; no PRIVATE, compiler or model invocation.

Load only the three production methods under test: this suite requires no
display, native renderer or Windows runtime. Actual receipt validation remains
covered by the generic run importer tests.
"""
import ast
import copy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

V11_ENGINE_SHA = 'e' * 40
GENERIC_RECEIPT_NAME = 'BOUNDED_OWNED_RESULT.json'
messagebox = Mock()


class StudioError(Exception):
    pass


def load_methods():
    path = Path(__file__).resolve().parents[1] / 'app' / 'main.py'
    tree = ast.parse(path.read_text(encoding='utf-8-sig'), filename=str(path))
    studio = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Studio')
    names = {'accept_prepared_generic', '_is_generic_new_draft', '_check_generic_draft_base'}
    methods = [n for n in studio.body if isinstance(n, ast.FunctionDef) and n.name in names]
    if {n.name for n in methods} != names:
        raise AssertionError('Expected production methods missing')
    cls = ast.ClassDef(name='StudioMethods', bases=[], keywords=[], body=methods, decorator_list=[])
    module = ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[]))
    ns = dict(globals())
    exec(compile(module, str(path), 'exec'), ns)
    return ns['StudioMethods']


StudioMethods = load_methods()


class AcceptPreparedTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name) / 'run'
        self.directory.mkdir()
        self.receipt = self.directory / GENERIC_RECEIPT_NAME
        self.studio = StudioMethods()
        self.studio.busy = False
        self.studio.pending_revision = None
        self.studio.manager = SimpleNamespace(active_sha=V11_ENGINE_SHA, active_path=self.directory)
        self.studio.status = Mock()
        self.studio._generic_prepared_request = dict(outDir=str(self.directory))
        self.studio._import_generic_run = Mock(return_value=True)
        self.studio._import_generic_draft_run = Mock(return_value=True)
        messagebox.reset_mock()

    def no_dispatch(self):
        self.studio._import_generic_run.assert_not_called()
        self.studio._import_generic_draft_run.assert_not_called()

    def test_source_alone_is_not_ready(self):
        (self.directory / 'B143_SOURCE_REVIEW_ONLY.json').write_text('{}')
        self.assertFalse(self.studio.accept_prepared_generic())
        self.no_dispatch()

    def test_creation_dispatch(self):
        self.receipt.write_text('{}')
        self.assertTrue(self.studio.accept_prepared_generic())
        self.studio._import_generic_run.assert_called_once_with(self.directory)
        self.studio._import_generic_draft_run.assert_not_called()

    def test_revision_dispatch(self):
        self.receipt.write_text('{}')
        self.studio._generic_prepared_request['studioDraftRevision'] = True
        self.studio.pending_revision = dict(kind='new', provider='GENERIC_OWNED_REVIEW')
        self.assertTrue(self.studio.accept_prepared_generic())
        self.studio._import_generic_draft_run.assert_called_once_with(self.directory)
        self.studio._import_generic_run.assert_not_called()

    def test_incompatible_states(self):
        self.receipt.write_text('{}')
        s = self.studio
        for attr, obj, value in (
                ('busy', s, True),
                ('active_sha', s.manager, 'other'),
                ('active_path', s.manager, None),
                ('_generic_prepared_request', s, None),
                ('pending_revision', s, {})):
            with self.subTest(attr=attr):
                old = getattr(obj, attr)
                setattr(obj, attr, value)
                try:
                    self.assertFalse(s.accept_prepared_generic())
                    self.no_dispatch()
                finally:
                    setattr(obj, attr, old)
        s._generic_prepared_request['studioDraftRevision'] = True
        s.pending_revision = dict(kind='new', provider='Ollama')
        self.assertFalse(s.accept_prepared_generic())
        self.no_dispatch()

    def test_symlink_receipt(self):
        target = self.directory / 'other'
        target.write_text('{}')
        try:
            self.receipt.symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest('Symlink permission unavailable')
        self.assertFalse(self.studio.accept_prepared_generic())
        self.no_dispatch()
        messagebox.showerror.assert_called_once()


class DraftIdentityTests(unittest.TestCase):
    def setUp(self):
        self.studio = StudioMethods()
        self.studio.manager = SimpleNamespace(active_sha=V11_ENGINE_SHA, active_path='present')
        self.studio.history = Mock()
        self.head = dict(revisionId='rev-1', snapshotSha256='snapshot-1')
        self.studio.history.head.return_value = self.head
        self.draft = dict(kind='new', provider='GENERIC_OWNED_REVIEW',
                          engineSha=V11_ENGINE_SHA, expectedHead='rev-1',
                          scene=dict(sourceSha256='s', geometrySha256='g'))
        self.studio.pending_revision = self.draft
        self.prepared = dict(studioDraftRevision=True, mode='revision', studioParentId='rev-1',
                             studioExpectedHead='rev-1', studioExpectedHeadSnapshotSha256='snapshot-1',
                             previousSourceSha256='s', previousGeometrySha256='g')

    def check(self):
        return self.studio._check_generic_draft_base(self.draft, V11_ENGINE_SHA, self.prepared)

    def test_unchanged(self):
        self.assertIsNone(self.check())

    def test_changed_history_and_scene(self):
        for obj, key in ((self.head, 'revisionId'), (self.head, 'snapshotSha256'),
                         (self.draft['scene'], 'sourceSha256'), (self.draft['scene'], 'geometrySha256')):
            with self.subTest(key=key):
                old = obj[key]
                obj[key] = 'changed'
                try:
                    with self.assertRaises(StudioError):
                        self.check()
                finally:
                    obj[key] = old

    def test_replaced_candidate(self):
        self.studio.pending_revision = copy.deepcopy(self.draft)
        with self.assertRaises(StudioError):
            self.check()

    def test_first_project(self):
        self.studio.history.head.return_value = None
        self.draft['expectedHead'] = None
        self.prepared.update(studioParentId=None, studioExpectedHead=None,
                             studioExpectedHeadSnapshotSha256=None)
        self.assertIsNone(self.check())


if __name__ == '__main__':
    unittest.main()

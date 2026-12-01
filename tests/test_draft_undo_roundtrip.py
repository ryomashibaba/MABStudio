"""Portable SOURCE workflow; real pinned B143, no GUI/model/world."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from app.core import StudioError, V11_ENGINE_SHA
from app.detail_edit import edit_detail
from app.project_io import (save_unapproved_draft, read_unapproved_draft,
                            restore_previous_draft, _canonical_sha256)
from app.revisions import _cells, compare_scenes
from app.source_composition import compose_sources
from tests.test_detail_edit_b143 import compile_design, fixtures, ROOT, PIN


@unittest.skipUnless(shutil.which('node'), 'Node required for actual B143')
class DraftUndoRoundtrip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert hashlib.sha256((ROOT/'app/v11_review_compiler.mjs').read_bytes()).hexdigest() == PIN
        terrain, ship, *_ = fixtures()
        cls.base, cls.before = compose_sources(terrain, ship, (32,0,0),
            dict(width=64,height=28,depth=32), compile_design, rotation=90, mirror=True)
        center = list(min(_cells(cls.before)))
        scope = dict(selected=center, radius=1, min=[v-1 for v in center], max=[v+1 for v in center])
        cls.current, cls.after, cls.delta = edit_detail(cls.base, cls.before, scope,
            'paint', 'glass', compile_design)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root/'draft.json'
        self.metadata = dict(draftKind='new', origin='offline-detail-edit',
            engineSha=V11_ENGINE_SHA, expectedHead=None, expectedHeadSnapshotSha256=None,
            provider='OFFLINE_DETAIL_EDIT', model='', editScope=None,
            previousDraft=dict(design=copy.deepcopy(self.base),
                sourceSha256=self.before['sourceSha256'], geometrySha256=self.before['geometrySha256'],
                provider='OFFLINE_COMPOSITION', model='', editScope=None))

    def save(self):
        return save_unapproved_draft(self.path, self.current, self.metadata,
            self.after['sourceSha256'], self.after['geometrySha256'], compile_design)

    def rewrite_package(self, edit):
        p = json.loads(self.path.read_text(encoding='utf-8'))
        edit(p)
        del p['packageSha256']
        p['packageSha256'] = _canonical_sha256(p)
        self.path.write_text(json.dumps(p), encoding='utf-8')

    def test_compose_edit_save_reload_undo(self):
        self.save()
        current, meta = read_unapproved_draft(self.path)
        actual = compile_design(current)
        previous = restore_previous_draft(meta, compile_design)
        self.assertEqual(current, self.current)
        self.assertEqual(actual, self.after)
        self.assertEqual(previous['scene'], self.before)
        self.assertEqual(previous['design'], self.base)
        self.assertEqual(previous['provider'], 'OFFLINE_COMPOSITION')
        self.assertEqual(compare_scenes(previous['scene'], actual), self.delta)
        self.assertNotIn('scene', meta['previousDraft'])
        self.assertFalse((self.root/'projects').exists())
        self.assertEqual(set(_cells(actual)), set(_cells(previous['scene'])))
        self.assertGreater(self.delta['counts']['replaced'], 0)
        print('roundtrip cells:',len(_cells(actual)), 'repainted:',self.delta['counts']['replaced'], 'package bytes:',self.path.stat().st_size)

    def test_legacy_package_without_undo(self):
        del self.metadata['previousDraft']
        self.save()
        _,meta = read_unapproved_draft(self.path)
        self.assertIsNone(restore_previous_draft(meta, compile_design))

    def test_wrong_previous_sha_rejected_before_write(self):
        self.metadata['previousDraft']['geometrySha256'] = '0'*64
        with self.assertRaisesRegex(StudioError,'SOURCE/geometry'):
            self.save()
        self.assertFalse(self.path.exists())

    def test_rehashed_wrong_previous_geometry_rejected_on_restore(self):
        self.save()
        self.rewrite_package(lambda p:p['metadata']['previousDraft']['design'].update(title='edited'))
        _,meta=read_unapproved_draft(self.path)
        with self.assertRaisesRegex(StudioError,'SOURCE/geometry'):
            restore_previous_draft(meta, compile_design)
        self.assertTrue(self.path.exists())

    def test_nested_undo_rejected(self):
        self.metadata['previousDraft']['previousDraft'] = {}
        with self.assertRaises(StudioError):
            self.save()
        self.assertFalse(self.path.exists())

    def test_revision_parent_mismatch_and_undo_rejected(self):
        self.metadata.update(draftKind='revision',origin='revision',expectedHead='a'*32,
            expectedHeadSnapshotSha256='b'*64,parentId='a'*32,parentGeometrySha256=self.before['geometrySha256'])
        with self.assertRaises(StudioError): self.save()
        del self.metadata['previousDraft']
        self.metadata['parentId']='c'*32
        with self.assertRaises(StudioError): self.save()
        self.metadata['parentId']='a'*32
        self.save()
        self.rewrite_package(lambda p:p['metadata'].update(parentId='c'*32))
        with self.assertRaises(StudioError): read_unapproved_draft(self.path)

    def test_oversize_and_overwrite_rejected(self):
        self.metadata['extra']='x'*(2*1024*1024)
        with self.assertRaisesRegex(StudioError,'2MiB'):
            self.save()
        self.assertFalse(self.path.exists())
        del self.metadata['extra']
        self.save()
        raw=self.path.read_bytes()
        with self.assertRaises(StudioError): self.save()
        self.assertEqual(self.path.read_bytes(),raw)


if __name__ == '__main__': unittest.main()

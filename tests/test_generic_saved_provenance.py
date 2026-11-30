"""Saved generic SOURCE retains its authoring route, even across undo/reopen."""
import json
from pathlib import Path
import tempfile
import unittest

from app.core import SCHEMA, StudioError
from app.revisions import GENERIC_AUTHORING_MODE, RevisionStore


class GenericSavedProvenanceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = RevisionStore(self.root)
        self.engine = 'a'*40
        self.design = dict(schema=SCHEMA, title='Reef')
        self.scene = dict(designOnly=True, readiness='NOT_PREPARED',
                          worldCoordinates=None, worldContacts=0,
                          BuildPlan={'operations': []},
                          layerNames=['stone'], primitives=[[0,0,0,0,0]],
                          stats=dict(voxels=1, constructionApproved=False),
                          sourceSha256='b'*64, geometrySha256='c'*64)

    def commit(self, **kwargs):
        return self.store.commit(self.design, self.scene,
                                 engine_commit=self.engine, **kwargs)

    def test_generic_mode_persists_across_fresh_store(self):
        saved = self.commit(authoring_mode=GENERIC_AUTHORING_MODE)
        self.assertEqual(RevisionStore(self.root).head()['authoringMode'],
                         GENERIC_AUTHORING_MODE)
        self.assertFalse(saved['constructionApproved'])
        self.assertEqual(saved['worldWrites'], 0)

    def test_legacy_unchanged_and_select_generic_again(self):
        generic = self.commit(authoring_mode=GENERIC_AUTHORING_MODE)
        legacy = self.commit()
        self.assertNotIn('authoringMode', legacy)
        selected = self.store.open_saved(generic['revisionId'],
                     verify=lambda _: self.scene, expected_head_id=legacy['revisionId'])
        self.assertEqual(selected['authoringMode'], GENERIC_AUTHORING_MODE)

    def test_revision_and_restore_preserve_mode(self):
        first = self.commit(authoring_mode=GENERIC_AUTHORING_MODE)
        second = self.commit(operation='revision', previous_id=first['revisionId'])
        self.assertEqual(second['authoringMode'], GENERIC_AUTHORING_MODE)
        restored = self.store.restore_previous(engine_commit=self.engine,
                                                verify=lambda _: self.scene)
        self.assertEqual(restored['authoringMode'], GENERIC_AUTHORING_MODE)
        self.assertEqual(restored['operation'], 'restore')

    def test_invalid_mode_and_tamper(self):
        with self.assertRaises(StudioError):
            self.commit(authoring_mode='unknown')
        saved = self.commit(authoring_mode=GENERIC_AUTHORING_MODE)
        file = self.root/'revisions'/(saved['revisionId']+'.json')
        payload = json.loads(file.read_text(encoding='utf-8'))
        del payload['authoringMode']
        file.write_text(json.dumps(payload), encoding='utf-8')
        with self.assertRaises(StudioError):
            self.store.head()


if __name__ == '__main__':
    unittest.main()

"""Offline startup selection fixtures; no actual compiler or model is run."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from app.core import BASELINE_SHA, V11_ENGINE_SHA, StudioError
from app.startup_engine import startup_engine


class StartupEngineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.manager = SimpleNamespace(root=self.root, active_sha=BASELINE_SHA,
            active_path=self.root/'active', install=Mock(), rollback=Mock())
        self.history = SimpleNamespace(head=Mock(return_value=None))
        self.scene = dict(sourceSha256='a'*64, geometrySha256='b'*64)
        self.manager.install.side_effect = lambda sha, before_activate: before_activate(self.root/'target',sha)
        self.manager.rollback.side_effect = lambda before_activate: before_activate(self.root/'previous',BASELINE_SHA)

    def test_healthy_current_never_downgraded(self):
        self.manager.active_sha = V11_ENGINE_SHA
        self.assertEqual(startup_engine(self.manager,self.history),'CURRENT')
        self.manager.install.assert_not_called()
        self.manager.rollback.assert_not_called()

    def test_reviewed_upgrade_checks_saved_source(self):
        self.history.head.return_value = dict(design={'id':'reef'},revisionId='c'*32,
            snapshotSha256='d'*64,**self.scene)
        with patch('app.startup_engine.run_bridge',return_value=self.scene) as compiler:
            self.assertEqual(startup_engine(self.manager,self.history,reviewed_target=V11_ENGINE_SHA),'UPDATED')
            compiler.assert_called_once_with(self.root/'target',{'id':'reef'})
        self.manager.install.assert_called_once()

    def test_incompatible_project_keeps_current(self):
        self.history.head.return_value = dict(design={},revisionId='c'*32,snapshotSha256='d'*64,**self.scene)
        with patch('app.startup_engine.run_bridge',return_value=dict(self.scene,geometrySha256='e'*64)):
            self.assertEqual(startup_engine(self.manager,self.history),'KEPT_CURRENT')
        self.manager.rollback.assert_not_called()

    def test_damaged_active_uses_existing_rollback(self):
        self.manager.active_sha = V11_ENGINE_SHA
        self.manager.active_path = None
        self.assertEqual(startup_engine(self.manager,self.history),'ROLLED_BACK')
        self.manager.rollback.assert_called_once()
        self.manager.install.assert_not_called()

    def test_failed_recovery_never_installs_over_cache(self):
        self.manager.active_path = None
        self.manager.rollback.side_effect = StudioError('unavailable')
        self.assertEqual(startup_engine(self.manager,self.history),'RECOVERY_HELD')
        self.manager.install.assert_not_called()

    def test_first_install(self):
        self.manager.active_path = None
        self.manager.active_sha = None
        self.assertEqual(startup_engine(self.manager,self.history),'INSTALLED')
        self.manager.install.assert_called_once()
        self.assertEqual(self.manager.install.call_args.args[0],V11_ENGINE_SHA)

    def test_default_target_upgrades_legacy_only_after_compatibility(self):
        self.history.head.return_value = dict(design={'id':'legacy'},revisionId='c'*32,
            snapshotSha256='d'*64,**self.scene)
        with patch('app.startup_engine.run_bridge',return_value=self.scene) as compiler:
            self.assertEqual(startup_engine(self.manager,self.history),'UPDATED')
            compiler.assert_called_once_with(self.root/'target',{'id':'legacy'})
        self.assertEqual(self.manager.install.call_args.args[0],V11_ENGINE_SHA)

    def test_saved_current_draft_prevents_incompatible_switch(self):
        folder=self.root/'unapproved-drafts'
        folder.mkdir()
        path=folder/'draft.json'
        path.write_text('fixture',encoding='utf-8')
        metadata=dict(expectedHead=None,expectedHeadSnapshotSha256=None,
                      engineSha=BASELINE_SHA,**self.scene)
        with patch('app.startup_engine.read_unapproved_draft',return_value=({},metadata)):
            self.assertEqual(startup_engine(self.manager,self.history),'KEPT_CURRENT')
        self.assertEqual(path.read_text(encoding='utf-8'),'fixture')

    def test_unreviewed_target_not_executed(self):
        with self.assertRaises(StudioError):
            startup_engine(self.manager,self.history,reviewed_target='f'*40)
        self.manager.install.assert_not_called()


if __name__ == '__main__':
    unittest.main()

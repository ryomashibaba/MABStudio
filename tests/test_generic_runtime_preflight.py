"""Real disposable Git checkout, inert executable/binding files, no owner launch."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from app.generic_generation import _runtime_environment


@unittest.skipUnless(shutil.which('git'), 'Git required for runtime preflight')
class RuntimePreflightTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='mab-runtime-test-')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.local = self.root / 'local'
        self.repo = self.root / 'candidate'
        self.repo.mkdir()
        self.script = self.repo / 'scripts' / 'r125-local-architecture-plan-owned.mjs'
        self.script.parent.mkdir()
        self.script.write_text('throw Error("fixture must never execute");', encoding='utf-8')
        self.git('init', '-q', '-b', 'fixture')
        self.git('add', '.')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                 '-c', 'commit.gpgsign=false', 'commit', '-qm', 'fixture')
        self.head = self.git('rev-parse', 'HEAD')
        self.binding = self.root / 'private.mjs'
        self.binding.write_text('throw Error("fixture must never execute");', encoding='utf-8')
        self.ollama = self.root / 'ollama.exe'
        self.ollama.touch()
        self.python = self.local / 'Programs' / 'Python' / 'Python313' / 'python.exe'
        self.python.parent.mkdir(parents=True)
        self.python.touch()
        self.shared = self.local / 'StrataP' / 'SharedLocks-77214370'
        self.owner = self.shared / 'research' / 'p_owned_queue_native_owner.py'
        self.owner.parent.mkdir(parents=True)
        self.owner.touch()
        self.env = dict(LOCALAPPDATA=str(self.local), MAB_GENERIC_REPO=str(self.repo),
                        MAB_GENERIC_HEAD=self.head, MAB_GENERIC_PRIVATE_MODULE=str(self.binding),
                        MAB_OLLAMA_EXE=str(self.ollama))

    def git(self, *args):
        return subprocess.run(['git','-C',str(self.repo),*args], check=True,
                              capture_output=True, text=True, timeout=10).stdout.strip()

    def test_existing_default_paths(self):
        original = dict(self.env)
        repo, script, head, env = _runtime_environment(self.env)
        self.assertEqual((repo,script,head),(self.repo,self.script,self.head))
        self.assertEqual(env['MAB_PYTHON_EXE'],str(self.python))
        self.assertEqual(env['MAB_SHAREDLOCK_REPO'],str(self.shared))
        self.assertEqual(env['MAB_STRATA_SHAREDLOCK_REPO'],str(self.shared))
        self.assertEqual(env['MAB_V7_PRIVATE_HOST_MODULE'],str(self.binding))
        self.assertEqual(self.env,original)

    def test_explicit_runtime_without_localappdata(self):
        env = dict(self.env, MAB_PYTHON_EXE=str(self.python),
                   MAB_STRATA_SHAREDLOCK_REPO=str(self.shared))
        del env['LOCALAPPDATA']
        _,_,_,child = _runtime_environment(env)
        self.assertEqual(child['MAB_SHAREDLOCK_REPO'],str(self.shared))
        self.assertEqual(child['MAB_PYTHON_EXE'],str(self.python))

    def test_two_aliases_agree(self):
        env = dict(self.env, MAB_SHAREDLOCK_REPO=str(self.shared),
                   MAB_STRATA_SHAREDLOCK_REPO=str(self.shared / 'research' / '..'))
        _,_,_,child = _runtime_environment(env)
        self.assertEqual(child['MAB_SHAREDLOCK_REPO'],child['MAB_STRATA_SHAREDLOCK_REPO'])

    def test_conflicting_shared_paths(self):
        with self.assertRaisesRegex(ValueError,'configuration conflicts'):
            _runtime_environment(dict(self.env,MAB_SHAREDLOCK_REPO=str(self.shared),
                                      MAB_STRATA_SHAREDLOCK_REPO=str(self.root)))

    def test_missing_python_or_owner(self):
        self.python.unlink()
        with self.assertRaisesRegex(ValueError,'runtime missing'):
            _runtime_environment(self.env)
        self.python.touch()
        self.owner.unlink()
        with self.assertRaisesRegex(ValueError,'runtime missing'):
            _runtime_environment(self.env)

    def test_relative_direct_path_rejected(self):
        with self.assertRaisesRegex(ValueError,'must be absolute'):
            _runtime_environment(dict(self.env,MAB_PYTHON_EXE='python.exe'))

    def test_dirty_wrong_head_and_detached(self):
        with self.assertRaisesRegex(ValueError,'clean branch'):
            _runtime_environment(dict(self.env,MAB_GENERIC_HEAD='f'*40))
        extra = self.repo/'untracked.txt'
        extra.touch()
        with self.assertRaisesRegex(ValueError,'clean branch'):
            _runtime_environment(self.env)
        extra.unlink()
        self.git('checkout','--detach','-q',self.head)
        with self.assertRaisesRegex(ValueError,'clean branch'):
            _runtime_environment(self.env)

    def test_no_legacy_binding_fallback(self):
        env = dict(self.env, MAB_V7_PRIVATE_HOST_MODULE=str(self.binding))
        del env['MAB_GENERIC_PRIVATE_MODULE']
        with self.assertRaisesRegex(ValueError,'not configured'):
            _runtime_environment(env)


if __name__ == '__main__': unittest.main()

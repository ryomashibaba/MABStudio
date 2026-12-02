"""Subprocess fixtures: no model, PRIVATE verifier, or Windows process is run."""
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.generic_generation import (MODEL, ENDPOINT, PRIVATE_APPROVAL_ENV,
                                    generic_studio_approval, run_prepared_generic)


class GenericExecutionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.out = self.root/'test-generic'
        self.python = self.root/'python.exe'
        self.python.touch()
        self.prompt = 'Add a stone arch to the reef.'
        self.head = 'a'*40
        self.sha = 'b'*64
        self.prepared = dict(schema='mab-generic-review-request-v1', mode='creation',
            purpose='GENERIC_B143_REVIEW', headSha=self.head, model=MODEL,
            endpoint=ENDPOINT, maxOutputTokens=4096, modelPostCount=0,
            briefSha256=hashlib.sha256(self.prompt.encode()).hexdigest(),
            effectiveBoundsLimit=dict(width=40,height=24,depth=40),
            requestSha256=self.sha, resourceEvidenceSha256='c'*64,
            inputTokenUpperBound=1000, outDir=str(self.out))
        self.env = dict(MAB_PYTHON_EXE=str(self.python))
        self.env[PRIVATE_APPROVAL_ENV] = generic_studio_approval(self.prepared)
        self.runtime = patch('app.generic_generation._runtime_environment',
            return_value=(self.root,self.root/'owned.mjs',self.head,self.env))
        self.parent = patch('app.generic_generation.private_run_parent',return_value=self.root)
        self.runtime.start()
        self.parent.start()
        self.addCleanup(self.runtime.stop)
        self.addCleanup(self.parent.stop)

    def launch(self, **overrides):
        args = dict(node_exe='node',prepared=self.prepared,prompt=self.prompt,
                    approved_environ=self.env,approved_request_sha=self.sha)
        args.update(overrides)
        return run_prepared_generic(**args)

    def receipt(self):
        return dict(schema='r125-studio-owned-result-v1',mode='generic-review',
                    status='SOURCE_READY_REVIEW_ONLY',headSha=self.head,model=MODEL,
                    requestSha256=self.sha,briefSha256=self.prepared['briefSha256'],
                    modelPostCount=1,automaticRetries=0,sourceVerified=True,
                    loadedModelObserved=True,unloadConfirmed=True,
                    ownedServiceStopConfirmed=True,monitorStopConfirmed=True,
                    projectLockReleased=True,worldContacts=0,worldWrites=0,
                    constructionApproved=False,executionAllowed=False,
                    artStatus='NOT_REVIEWED', BuildPlan={'operations': []},
                    gates=['BLOCKED']*9, reason=None, runPath=str(self.out))

    def test_exact_dispatch_once(self):
        receipt=self.receipt()
        self.out.mkdir()
        self.out.rmdir()
        def run(argv,**kwargs):
            self.assertEqual(argv[:4],['node',str(self.root/'owned.mjs'),'--generic-review',self.sha])
            self.assertEqual(argv[-2:],['--bounds','40,24,40'])
            self.assertIs(kwargs['env'],self.env)
            self.assertEqual(kwargs['env'][PRIVATE_APPROVAL_ENV],
                             generic_studio_approval(self.prepared))
            self.out.mkdir()
            (self.out/'BOUNDED_OWNED_RESULT.json').write_text(json.dumps(receipt),encoding='utf-8')
            return SimpleNamespace(returncode=0,stdout=json.dumps(receipt))
        with patch('app.generic_generation.subprocess.run',side_effect=run) as call:
            self.assertEqual(self.launch(),(receipt,self.out))
            call.assert_called_once()

    def test_hold_is_not_retried(self):
        hold=dict(status='HOLD',reason='MODEL_UNLOAD_UNCONFIRMED',modelPostCount=1)
        with patch('app.generic_generation.subprocess.run',
                   return_value=SimpleNamespace(returncode=2,stdout=json.dumps(hold))) as call:
            self.assertEqual(self.launch(),(hold,None))
            call.assert_called_once()

    def test_mismatched_approval_or_cancel_no_launch(self):
        with patch('app.generic_generation.subprocess.run') as call:
            with self.assertRaisesRegex(ValueError,'approval request mismatch'):
                self.launch(approved_request_sha='d'*64)
            with self.assertRaisesRegex(ValueError,'cancelled'):
                self.launch(cancel_event=SimpleNamespace(is_set=lambda:True))
            call.assert_not_called()

    def test_missing_or_stale_private_approval_no_launch(self):
        for value in (None, 'stale approval', 'duplicate-case'):
            with self.subTest(value=value):
                env = dict(self.env)
                if value is None:
                    env.pop(PRIVATE_APPROVAL_ENV)
                elif value == 'duplicate-case':
                    env[PRIVATE_APPROVAL_ENV.lower()] = 'old approval'
                else:
                    env[PRIVATE_APPROVAL_ENV] = value
                with patch('app.generic_generation.subprocess.run') as call:
                    with self.assertRaisesRegex(ValueError, 'fresh, exact Studio approval'):
                        self.launch(approved_environ=env)
                    call.assert_not_called()

    def test_revision_original_changed_no_launch(self):
        original=self.out.with_name(self.out.name+'-previous.json')
        original.write_bytes(b'{}')
        self.prepared.update(mode='revision',previousSourceSha256='e'*64,
            previousGeometrySha256='f'*64,studioPreviousSourcePath=str(original),
            studioPreviousFileSha256=hashlib.sha256(b'{"before":true}').hexdigest())
        with patch('app.generic_generation.subprocess.run') as call:
            with self.assertRaisesRegex(ValueError,'previous SOURCE changed'):
                self.launch()
            call.assert_not_called()

    def test_ready_receipt_must_also_keep_all_review_only_gates(self):
        for field, value in [('artStatus','ADOPTED'), ('BuildPlan',{'operations':[{}]}),
                             ('gates',['BLOCKED']*8), ('reason','unexpected'),
                             ('previousSourceSha256','c'*64)]:
            with self.subTest(field=field):
                receipt = dict(self.receipt(), **{field:value})
                with patch('app.generic_generation.subprocess.run',
                           return_value=SimpleNamespace(returncode=0,stdout=json.dumps(receipt))) as call:
                    with self.assertRaisesRegex(ValueError,'settled receipt mismatch'):
                        self.launch()
                    call.assert_called_once()

    def test_persisted_receipt_rejects_numeric_boolean_aliases_and_duplicate_keys(self):
        receipt = self.receipt()
        bad = [json.dumps(dict(receipt, modelPostCount=True)),
               json.dumps(dict(receipt, modelPostCount=1.0)),
               json.dumps(receipt).replace('"modelPostCount": 1',
                    '"modelPostCount": 0, "modelPostCount": 1')]
        for raw in bad:
            with self.subTest(raw=raw[:40]):
                def run(*a, **k):
                    self.out.mkdir()
                    (self.out/'BOUNDED_OWNED_RESULT.json').write_text(raw, encoding='utf-8')
                    return SimpleNamespace(returncode=0,stdout=json.dumps(receipt))
                with patch('app.generic_generation.subprocess.run',side_effect=run) as call:
                    try:
                        with self.assertRaises(ValueError):
                            self.launch()
                        call.assert_called_once()
                    finally:
                        (self.out/'BOUNDED_OWNED_RESULT.json').unlink(missing_ok=True)
                        self.out.rmdir()

    def test_false_success_without_persisted_receipt(self):
        with patch('app.generic_generation.subprocess.run',
                   return_value=SimpleNamespace(returncode=0,stdout=json.dumps(self.receipt()))) as call:
            with self.assertRaisesRegex(ValueError,'persisted receipt missing'):
                self.launch()
            call.assert_called_once()


if __name__ == '__main__':
    unittest.main()

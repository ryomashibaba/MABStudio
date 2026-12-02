"""Owner diagnostics are display-only and never expose unrecognized strings."""
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from app.generic_generation import MODEL, normalize_xyz, generic_hold_message, prepare_generic


class HoldMessageTests(unittest.TestCase):
    def test_known_reasons_and_reported_count(self):
        for reason in ('GENERIC_APPROVAL_DENIED', 'GENERIC_APPROVAL_REQUEST_MISMATCH',
                       'BOUNDED_COMPETING_MODEL_HOLD', 'BOUNDED_RESOURCE_HOLD',
                       'PROJECT_MODEL_LOCK_NOT_ACQUIRED', 'OWNED_SERVICE_STOP_UNCONFIRMED'):
            with self.subTest(reason=reason):
                msg = generic_hold_message(dict(reason=reason, modelPostCount=1,
                    reasonDetail='PRIVATE fixture detail'))
                self.assertIn(reason,msg)
                self.assertIn('報告POST数: 1',msg)
                self.assertNotIn('PRIVATE fixture detail',msg)
                self.assertIn('自動再試行なし',msg)

    def test_unknown_or_malformed_reasons_redacted(self):
        for reason in ('PRIVATE fixture detail', ['GENERIC_APPROVAL_DENIED'], None):
            for count in (False, True, None, 2, '1'):
                msg=generic_hold_message(dict(reason=reason, modelPostCount=count))
                self.assertNotIn('PRIVATE fixture detail',msg)
                self.assertIn('報告POST数: 不明',msg)
        self.assertIn('不明',generic_hold_message(None))

    def test_only_allowlisted_b143_failure_code_is_explained(self):
        msg = generic_hold_message(dict(reason='ARCHITECTURE_PLAN_RUN_FAILED',
            sourceFailureCode='B143_BOX_COORD', modelPostCount=1,
            reasonDetail='PRIVATE fixture detail'))
        self.assertIn('B143_BOX_COORD', msg)
        self.assertIn('箱の原点または寸法', msg)
        self.assertIn('新しい要求として準備', msg)
        self.assertNotIn('PRIVATE fixture detail', msg)
        self.assertIn('自動再試行なし', msg)
        unknown = generic_hold_message(dict(reason='ARCHITECTURE_PLAN_RUN_FAILED',
            sourceFailureCode='PRIVATE fixture detail', modelPostCount=1))
        self.assertNotIn('PRIVATE fixture detail', unknown)
        self.assertIn('詳細は非表示', unknown)

    def test_preparation_failure_redacted_without_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            for stdout, expected in (
                (json.dumps(dict(reason='GENERIC_BOUNDED_PRIVATE_BINDING_REQUIRED', modelPostCount=0,
                                 reasonDetail='PRIVATE fixture detail')), 'GENERIC_BOUNDED_PRIVATE_BINDING_REQUIRED'),
                ('PRIVATE fixture detail', '詳細は非表示'),
                ('', '詳細は非表示')):
                with self.subTest(expected=expected), \
                     patch('app.generic_generation._runtime_environment',return_value=(root,root/'owner.mjs','a'*40,{})), \
                     patch('app.generic_generation.private_run_parent',return_value=root), \
                     patch('app.generic_generation.subprocess.run',return_value=SimpleNamespace(
                         returncode=2,stdout=stdout,stderr='PRIVATE fixture detail')) as run:
                    with self.assertRaises(ValueError) as exc:
                        prepare_generic(node_exe='fixture',prompt='作りたい作品：山',model=MODEL,
                                        bounds=normalize_xyz(40,24,40))
                    self.assertIn(expected,str(exc.exception))
                    self.assertNotIn('PRIVATE fixture detail',str(exc.exception))
                    run.assert_called_once()
                    self.assertEqual(run.call_args.args[0][2],'--prepare-generic-review')


if __name__=='__main__': unittest.main()

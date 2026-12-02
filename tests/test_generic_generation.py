import hashlib
from pathlib import Path
import tempfile
import unittest

from app.generic_generation import (normalize_xyz, build_args, validate_prepared,
                                    MODEL, ENDPOINT, generic_hold_message,
                                    PRIVATE_APPROVAL_ENV, generic_studio_approval,
                                    generic_studio_approval_environment,
                                    _preparation_environment)
from app.revisions import assert_prepared_edit_scope
from app.core import StudioError


class GenericPreparationTests(unittest.TestCase):
    def test_studio_approval_binds_exact_request_and_head(self):
        request = dict(schema='mab-generic-review-request-v1',
            purpose='GENERIC_B143_REVIEW', mode='creation', model=MODEL,
            endpoint=ENDPOINT, maxOutputTokens=4096, modelPostCount=0,
            headSha='a'*40, requestSha256='b'*64, briefSha256='c'*64)
        approval = generic_studio_approval(request)
        self.assertEqual(approval,
            f"APPROVE ONE R125 QWEN3:14B STUDIO NEW POST {'b'*64} ON HEAD {'a'*40}")
        for field, value in (('modelPostCount', True), ('modelPostCount', 1),
                             ('headSha', 'bad'), ('requestSha256', 'bad'),
                             ('purpose', 'ARCHPLAN'), ('mode', 'other')):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                generic_studio_approval(dict(request, **{field:value}))

    def test_revision_approval_requires_exact_original_identity(self):
        request = dict(schema='mab-generic-review-request-v1',
            purpose='GENERIC_B143_REVIEW', mode='revision', model=MODEL,
            endpoint=ENDPOINT, maxOutputTokens=4096, modelPostCount=0,
            headSha='a'*40, requestSha256='b'*64, briefSha256='c'*64,
            previousSourceSha256='d'*64, previousGeometrySha256='e'*64)
        self.assertIn('b'*64, generic_studio_approval(request))
        with self.assertRaisesRegex(ValueError, 'REVISION_MISMATCH'):
            generic_studio_approval(dict(request, previousGeometrySha256='bad'))

    def test_preparation_drops_inherited_approval_without_mutating_environment(self):
        source = {PRIVATE_APPROVAL_ENV.lower():'old request approval', 'OTHER':'kept'}
        prepared_env = _preparation_environment(source)
        self.assertNotIn(PRIVATE_APPROVAL_ENV, prepared_env)
        self.assertNotIn(PRIVATE_APPROVAL_ENV.lower(), prepared_env)
        self.assertEqual(prepared_env['OTHER'], 'kept')
        self.assertEqual(source[PRIVATE_APPROVAL_ENV.lower()], 'old request approval')

    def test_execution_environment_replaces_old_approval_with_current_one(self):
        request = dict(schema='mab-generic-review-request-v1',
            purpose='GENERIC_B143_REVIEW', mode='creation', model=MODEL,
            endpoint=ENDPOINT, maxOutputTokens=4096, modelPostCount=0,
            headSha='a'*40, requestSha256='b'*64, briefSha256='c'*64)
        source = {PRIVATE_APPROVAL_ENV.lower():'old request approval', 'OTHER':'kept'}
        env = generic_studio_approval_environment(source, request)
        self.assertEqual(env[PRIVATE_APPROVAL_ENV], generic_studio_approval(request))
        self.assertNotIn(PRIVATE_APPROVAL_ENV.lower(), env)
        self.assertEqual(source[PRIVATE_APPROVAL_ENV.lower()], 'old request approval')

    def test_xyz_order(self):
        self.assertEqual(normalize_xyz('40','20','50'), dict(width=40,height=20,depth=50))
        self.assertEqual(build_args('Create a ring', MODEL, normalize_xyz(40,20,50),
                                   Path('private-run'))[-2:], ['--bounds','40,20,50'])

    def test_invalid_xyz_and_model(self):
        for value in ('7', '20.5', '', True, -2):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_xyz(value,20,50)
        with self.assertRaises(ValueError):
            build_args('Create a ring','different-model',normalize_xyz(40,20,50),Path('run'))

    def test_exact_request(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'run'
            prompt = '浮遊する未来的なリングを作る'
            bounds = normalize_xyz(200,20,50)
            head = 'a'*40
            receipt = dict(schema='mab-generic-review-request-v1', mode='creation',
                purpose='GENERIC_B143_REVIEW', headSha=head, model=MODEL,
                endpoint=ENDPOINT, maxOutputTokens=4096, modelPostCount=0,
                briefSha256=hashlib.sha256(prompt.encode()).hexdigest(),
                effectiveBoundsLimit=dict(width=128,height=20,depth=50),
                requestSha256='b'*64,resourceEvidenceSha256='c'*64,
                inputTokenUpperBound=666,outDir=str(path))
            def check(r):
                return validate_prepared(r,prompt=prompt,model=MODEL,bounds=bounds,
                                         out_dir=path,head=head)
            self.assertEqual(check(receipt),receipt)
            for key,value in [('modelPostCount',False),('modelPostCount',1),
                              ('effectiveBoundsLimit',dict(width=128,height=50,depth=20)),
                              ('effectiveBoundsLimit',dict(width=128.0,height=20,depth=50)),
                              ('effectiveBoundsLimit',dict(width=128,height=20.0,depth=50)),
                              ('effectiveBoundsLimit',dict(width=128,height=20,depth=50.0)),
                              ('outDir',str(path.parent/'other')),('inputTokenUpperBound',12289),
                              ('requestSha256','invalid'),('headSha','d'*40)]:
                with self.subTest(key=key,value=value), self.assertRaises(ValueError):
                    check(dict(receipt, **{key:value}))


    def test_revision_args_and_exact_original(self):
        path = Path('private-run').resolve()
        source = path.with_name('previous.json')
        prompt = '岩礁にアーチを追加してください'
        bounds = normalize_xyz(40,24,40)
        head = 'a'*40
        identity = dict(previousSourceSha256='e'*64, previousGeometrySha256='f'*64)
        receipt = dict(schema='mab-generic-review-request-v1', mode='revision',
            purpose='GENERIC_B143_REVIEW', headSha=head, model=MODEL,
            endpoint=ENDPOINT, maxOutputTokens=4096, modelPostCount=0,
            briefSha256=hashlib.sha256(prompt.encode()).hexdigest(),
            effectiveBoundsLimit=bounds, requestSha256='b'*64,
            resourceEvidenceSha256='c'*64, inputTokenUpperBound=1000,
            outDir=str(path), **identity)
        self.assertEqual(build_args(prompt,MODEL,bounds,path,previous_source=source)[-2:],
                         ['--previous-source',str(source)])
        def check(value, previous=identity):
            return validate_prepared(value,prompt=prompt,model=MODEL,bounds=bounds,
                                     out_dir=path,head=head,previous_identity=previous)
        self.assertEqual(check(receipt), receipt)
        for value in (dict(receipt,mode='creation'),
                      dict(receipt,previousSourceSha256='0'*64),
                      dict(receipt,previousGeometrySha256='0'*64)):
            with self.assertRaises(ValueError):
                check(value)
        with self.assertRaises(ValueError):
            check(receipt, None)
        with self.assertRaises(ValueError):
            check(receipt, dict(previousSourceSha256='bad'))


    def test_prepared_revision_scope_cannot_change(self):
        scope = dict(selected=[4,5,6], radius=1, min=[3,4,5], max=[5,6,7])
        other = dict(selected=[5,5,6], radius=1, min=[4,4,5], max=[6,6,7])
        prepared = dict(mode='revision', studioEditScope=scope)
        assert_prepared_edit_scope(prepared, dict(scope))
        for value in (None, other):
            with self.assertRaises(StudioError):
                assert_prepared_edit_scope(prepared, value)
        assert_prepared_edit_scope(dict(mode='revision', studioEditScope=None), None)
        with self.assertRaises(StudioError):
            assert_prepared_edit_scope(dict(mode='revision', studioEditScope=None), scope)
        with self.assertRaises(StudioError):
            assert_prepared_edit_scope(dict(mode='revision'), None)
        assert_prepared_edit_scope(dict(mode='creation'), scope)

    def test_missing_private_approval_and_lock_are_explained(self):
        for reason, message in (
            ('GENERIC_PRIVATE_APPROVAL_BINDING_REQUIRED', '承認検証関数'),
            ('EXISTING_PROJECT_MODEL_LOCK_BINDING_REQUIRED', '共有モデルロック関数'),
        ):
            text = generic_hold_message(dict(reason=reason, modelPostCount=0))
            self.assertIn(message, text)
            self.assertIn('報告POST数: 0', text)


if __name__ == '__main__':
    unittest.main()

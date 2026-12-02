"""Receipt fixtures exercise the importer, not genuine inference or B143."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from app.generic_run_import import read_generic_run, RECEIPT_NAME, validate_generic_review_note


class GenericRunImportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.design = dict(id='orbital-ring', bounds=dict(width=24,height=16,depth=32))
        self.scene = dict(sourceSha256='a'*64, geometrySha256='b'*64, stats=dict(voxels=64))
        self.prompt = '架空の軌道リングを設計する'
        brief = hashlib.sha256(self.prompt.encode()).hexdigest()
        common = dict(status='SOURCE_READY_REVIEW_ONLY', sourceVerified=True,
                      worldContacts=0, worldWrites=0, constructionApproved=False,
                      executionAllowed=False, artStatus='NOT_REVIEWED',
                      BuildPlan={'operations': []}, model='qwen3:14b',
                      sourceSha256='a'*64, geometrySha256='b'*64)
        self.report = dict(common, schema='mab-generic-review-run-v1', requestSha256=brief, voxels=64)
        self.receipt = dict(common, schema='r125-studio-owned-result-v1',
                            mode='generic-review', modelPostCount=1, automaticRetries=0,
                            loadedModelObserved=True, unloadConfirmed=True,
                            ownedServiceStopConfirmed=True, monitorStopConfirmed=True,
                            projectLockReleased=True, gates=['BLOCKED']*9,
                            requestSha256='d'*64, briefSha256=brief, headSha='c'*40,
                            runPath=str(self.root.resolve()), reason=None)
        self.write('RUN_REPORT.json', self.report)
        self.write(RECEIPT_NAME, self.receipt)
        self.write('MODEL_RESPONSE_ORIGINAL.txt', dict(design=self.design,
                   explanation='A ring', assumptions=[]))
        self.write('B143_SOURCE_REVIEW_ONLY.json', self.design)
        (self.root / 'REQUEST_ORIGINAL.txt').write_bytes(self.prompt.encode())

    def write(self, name, value):
        (self.root / name).write_text(json.dumps(value), encoding='utf-8')

    def read(self, **kwargs):
        return read_generic_run(self.root,
            load_design=lambda p: json.loads(p.read_text(encoding='utf-8')),
            compile_design=kwargs.pop('compile_design', lambda _: self.scene), **kwargs)

    def test_valid_review(self):
        result = self.read(expected_prompt=self.prompt, expected_model='qwen3:14b',
                           expected_request_sha='d'*64, bounds_limit=self.design['bounds'],
                           expected_head='c'*40)
        self.assertEqual(result['design'], self.design)
        self.assertFalse(result['constructionApproved'])
        note = result['genericReview']
        self.assertEqual(note['explanation'], 'A ring')
        self.assertEqual(note['assumptions'], [])
        self.assertEqual(note['reportSha256'], result['reportSha256'])
        self.assertEqual(note['receiptSha256'], result['receiptSha256'])
        self.assertEqual(note['originalSha256'], result['originalSha256'])
        self.assertEqual(validate_generic_review_note(note, 'a'*64, 'b'*64), note)
        for changed in (dict(note, sourceSha256='f'*64), dict(note, assumptions=['x'*251]),
                        dict(note, receiptSha256='bad'), dict(note, extra=True)):
            with self.assertRaises(ValueError):
                validate_generic_review_note(changed, 'a'*64, 'b'*64)

    def test_report_only(self):
        (self.root / RECEIPT_NAME).unlink()
        with self.assertRaises(ValueError):
            self.read()

    def test_unsettled(self):
        for field, value in [('status','HOLD'), ('unloadConfirmed',False),
                             ('projectLockReleased',False), ('modelPostCount',True)]:
            with self.subTest(field=field):
                self.write(RECEIPT_NAME, dict(self.receipt, **{field:value}))
                with self.assertRaisesRegex(ValueError, 'not settled'):
                    self.read()

    def test_original_changed(self):
        self.write('MODEL_RESPONSE_ORIGINAL.txt', dict(design={}, explanation='Other', assumptions=[]))
        with self.assertRaisesRegex(ValueError, 'original/source'):
            self.read()

    def test_geometry_mismatch(self):
        with self.assertRaisesRegex(ValueError, 'B143 mismatch'):
            self.read(compile_design=lambda _: dict(self.scene, geometrySha256='e'*64))

    def test_bounds_xyz(self):
        for axis, limit in [('width',23), ('height',15), ('depth',31)]:
            with self.subTest(axis=axis):
                with self.assertRaisesRegex(ValueError, 'XYZ'):
                    self.read(bounds_limit=dict(self.design['bounds'], **{axis:limit}))

    def test_request_mismatch(self):
        with self.assertRaisesRegex(ValueError, 'identity'):
            self.read(expected_request_sha='e'*64)

    def test_head_mismatch(self):
        with self.assertRaisesRegex(ValueError, 'HEAD mismatch'):
            self.read(expected_head='e'*40)

    def test_revision_bound_to_original(self):
        previous = dict(self.design, title='Before')
        before = dict(self.scene, sourceSha256='e'*64, geometrySha256='f'*64)
        self.write('PREVIOUS_SOURCE.json', previous)
        identity = dict(previousSourceSha256='e'*64, previousGeometrySha256='f'*64)
        self.write('RUN_REPORT.json', dict(self.report, generationMode='revision', **identity))
        self.write(RECEIPT_NAME, dict(self.receipt, mode='generic-revision', **identity))
        def compiler(design):
            return before if design == previous else self.scene
        result = self.read(expected_previous_design=previous, compile_design=compiler)
        self.assertEqual(result['kind'], 'revision')
        self.assertEqual(result['previousScene'], before)
        for expected in (None, self.design):
            with self.assertRaisesRegex(ValueError, 'original'):
                self.read(expected_previous_design=expected, compile_design=compiler)
        self.write(RECEIPT_NAME, dict(self.receipt, mode='generic-revision',
                   previousSourceSha256='0'*64, previousGeometrySha256='f'*64))
        with self.assertRaisesRegex(ValueError, 'original SHA'):
            self.read(expected_previous_design=previous, compile_design=compiler)

    def test_creation_receipt_cannot_import_revision_report(self):
        self.write('RUN_REPORT.json', dict(self.report, generationMode='revision'))
        with self.assertRaisesRegex(ValueError, 'creation report mode'):
            self.read()

    def test_original_metadata_contract(self):
        for explanation, assumptions in [
                (False, []), ('ab', []), ('x'*801, []), ('valid', {}),
                ('valid', [False]), ('valid', ['x'*251]), ('valid', ['']*13),
                ('invalid\x00', []), ('valid', ['🚀'*126]),
                ('invalid\ud800', []), ('valid', ['\udfff'])]:
            with self.subTest(explanation=repr(explanation)[:20], assumptions=repr(assumptions)[:20]):
                self.write('MODEL_RESPONSE_ORIGINAL.txt', dict(design=self.design,
                           explanation=explanation, assumptions=assumptions))
                with self.assertRaisesRegex(ValueError, 'metadata'):
                    self.read()
        self.write('MODEL_RESPONSE_ORIGINAL.txt', dict(design=self.design,
                   explanation='日本語🚀', assumptions=['🚀'*125, '']))
        self.assertEqual(self.read()['design'], self.design)

    def test_raw_number_and_boolean_identity(self):
        raw = dict(self.design, bounds=dict(self.design['bounds'], width=24.0))
        self.write('MODEL_RESPONSE_ORIGINAL.txt', dict(design=raw, explanation='valid', assumptions=[]))
        self.assertEqual(self.read()['design'], self.design)
        # Python considers True == 1; JavaScript and B143 do not.
        self.design['flag'] = 1
        self.write('B143_SOURCE_REVIEW_ONLY.json', self.design)
        self.write('MODEL_RESPONSE_ORIGINAL.txt', dict(design=dict(self.design, flag=True),
                   explanation='valid', assumptions=[]))
        with self.assertRaisesRegex(ValueError, 'original/source'):
            self.read()

    def test_original_order_mismatch(self):
        raw = dict(reversed(list(self.design.items())))
        self.write('MODEL_RESPONSE_ORIGINAL.txt', dict(design=raw, explanation='valid', assumptions=[]))
        with self.assertRaisesRegex(ValueError, 'original/source'):
            self.read()

    def test_unbound_head_must_be_sha(self):
        for head in (None, 'c'*39, 'not-a-head'):
            self.write(RECEIPT_NAME, dict(self.receipt, headSha=head))
            with self.assertRaisesRegex(ValueError, 'HEAD mismatch'):
                self.read()

    def test_creation_rejects_stale_revision_identity(self):
        for field in ('previousSourceSha256','previousGeometrySha256'):
            self.write(RECEIPT_NAME, dict(self.receipt, **{field:'a'*64}))
            with self.assertRaisesRegex(ValueError, 'revision identity'):
                self.read()

    def test_changed_during_compile(self):
        def compile_changed(_):
            self.write('RUN_REPORT.json', dict(self.report, extra='changed'))
            return self.scene
        with self.assertRaisesRegex(ValueError, 'changed during import'):
            self.read(compile_design=compile_changed)

    def test_overflowing_json_number(self):
        for raw in ('{"extra":1e999}', '{"extra":[-1e999]}'):
            with self.subTest(raw=raw):
                (self.root / 'RUN_REPORT.json').write_text(raw, encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'Invalid JSON number'):
                    self.read()

    def test_duplicate_json(self):
        (self.root / 'RUN_REPORT.json').write_text('{"status":"HOLD","status":"SOURCE_READY_REVIEW_ONLY"}')
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            self.read()


if __name__ == '__main__':
    unittest.main()

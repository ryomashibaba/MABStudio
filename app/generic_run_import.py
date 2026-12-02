"""Offline import of a settled generic owned run; no model or world I/O."""
from __future__ import annotations
import hashlib
import json
import math
from pathlib import Path
import re
import tempfile

RECEIPT_NAME = 'BOUNDED_OWNED_RESULT.json'
SHA = re.compile(r'[0-9a-f]{64}\Z')
HEAD = re.compile(r'[0-9a-f]{40}\Z')
_CONTROL = re.compile(r'[\u0000-\u0008\u000b-\u001f\ud800-\udfff]')


def _utf16_length(value):
    return len(value.encode('utf-16-le', errors='surrogatepass')) // 2


def _limited_text(value, maximum):
    return (isinstance(value, str) and _utf16_length(value) <= maximum
            and not _CONTROL.search(value))


def validate_generic_review_note(note, source_sha, geometry_sha):
    """Preserved model statements, bound to the reviewed source, not attestation."""
    hashes = ('sourceSha256', 'geometrySha256', 'reportSha256',
              'receiptSha256', 'originalSha256')
    if (not isinstance(note, dict) or
            set(note) != set(hashes) | {'explanation', 'assumptions'} or
            any(not isinstance(note[k], str) or not SHA.fullmatch(note[k]) for k in hashes) or
            note['sourceSha256'] != source_sha or note['geometrySha256'] != geometry_sha or
            not _limited_text(note['explanation'], 800) or
            _utf16_length(note['explanation']) < 3 or
            not isinstance(note['assumptions'], list) or len(note['assumptions']) > 12 or
            not all(_limited_text(item, 250) for item in note['assumptions'])):
        raise ValueError('Generic review note or SOURCE identity mismatch')
    return {**note, 'assumptions': list(note['assumptions'])}


def _same_json(left, right):
    """JSON identity, preserving object order used by B143's JSON.stringify SHA.

    JSON numbers 1 and 1.0 have the same JavaScript value; booleans do not.
    The compiler remains responsible for shape validity and number bounds.
    """
    if isinstance(left, dict) and isinstance(right, dict):
        return list(left) == list(right) and all(_same_json(left[k], right[k]) for k in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_same_json(a, b) for a, b in zip(left, right))
    if type(left) in (int, float) and type(right) in (int, float):
        return left == right
    return type(left) is type(right) and left == right


def read_generic_json_object(raw):
    def pairs(items):
        value = {}
        for key, item in items:
            if key in value:
                raise ValueError('Duplicate JSON key: ' + key)
            value[key] = item
        return value
    def constant(value):
        raise ValueError('Invalid JSON constant: ' + value)
    def finite_float(value):
        number = float(value)
        if not math.isfinite(number):
            raise ValueError('Invalid JSON number: ' + value)
        return number
    value = json.loads(raw.decode('utf-8'), object_pairs_hook=pairs,
                       parse_constant=constant, parse_float=finite_float)
    if not isinstance(value, dict):
        raise ValueError('Expected generic JSON object')
    return value


def read_generic_run(directory, *, load_design, compile_design,
                     expected_prompt=None, expected_model=None,
                     expected_request_sha=None, bounds_limit=None,
                     expected_head=None, expected_previous_design=None):
    root = Path(directory)
    if root.is_symlink() or not root.is_dir():
        raise ValueError('Invalid generic run directory')
    root = root.resolve(strict=True)

    def read(name, limit):
        path = root / name
        if path.is_symlink() or not path.is_file() or path.resolve().parent != root:
            raise ValueError('Invalid generic file: ' + name)
        with path.open('rb') as stream:
            raw = stream.read(limit + 1)
        if not raw or len(raw) > limit:
            raise ValueError('Invalid generic file size: ' + name)
        return raw

    def sha(raw):
        return hashlib.sha256(raw).hexdigest()

    def require(ok, message):
        if not ok:
            raise ValueError(message)

    def matches(value, expected):
        return all(type(value.get(k)) is type(v) and value[k] == v
                   for k, v in expected.items())

    limits = {RECEIPT_NAME: 300_000, 'RUN_REPORT.json': 300_000,
              'REQUEST_ORIGINAL.txt': 40_000, 'MODEL_RESPONSE_ORIGINAL.txt': 300_000,
              'B143_SOURCE_REVIEW_ONLY.json': 1024 * 1024}
    files = {name: read(name, limit) for name, limit in limits.items()}
    receipt = read_generic_json_object(files[RECEIPT_NAME])
    report = read_generic_json_object(files['RUN_REPORT.json'])
    revision = receipt.get('mode') == 'generic-revision'
    previous_scene = None
    if revision:
        require(expected_previous_design is not None, 'Generic revision requires active original')
        limits['PREVIOUS_SOURCE.json'] = 1024 * 1024
        files['PREVIOUS_SOURCE.json'] = read('PREVIOUS_SOURCE.json', limits['PREVIOUS_SOURCE.json'])
        original_design = read_generic_json_object(files['PREVIOUS_SOURCE.json'])
        require(_same_json(original_design, expected_previous_design), 'Generic revision original mismatch')
        previous_scene = compile_design(original_design)
        for key, scene_key in [('previousSourceSha256', 'sourceSha256'),
                               ('previousGeometrySha256', 'geometrySha256')]:
            digest = previous_scene.get(scene_key)
            require(isinstance(digest, str) and SHA.fullmatch(digest) and
                    digest == receipt.get(key) == report.get(key), 'Generic revision original SHA mismatch')
        require(report.get('generationMode') == 'revision', 'Generic revision report mode mismatch')
    else:
        require(report.get('generationMode') in (None, 'creation'), 'Generic creation report mode mismatch')
        require(not any(key in value for value in (receipt, report)
                        for key in ('previousSourceSha256', 'previousGeometrySha256')),
                'Generic creation carries revision identity')
    common = dict(status='SOURCE_READY_REVIEW_ONLY', sourceVerified=True,
                  worldContacts=0, worldWrites=0, constructionApproved=False,
                  executionAllowed=False, artStatus='NOT_REVIEWED',
                  BuildPlan={'operations': []})
    require(matches(receipt, dict(common, schema='r125-studio-owned-result-v1',
                mode='generic-revision' if revision else 'generic-review', modelPostCount=1, automaticRetries=0,
                loadedModelObserved=True, unloadConfirmed=True,
                ownedServiceStopConfirmed=True, monitorStopConfirmed=True,
                projectLockReleased=True, gates=['BLOCKED'] * 9)) and
            receipt.get('reason') is None, 'Generic run is not settled')
    require(matches(report, dict(common, schema='mab-generic-review-run-v1')),
            'Generic report is not review-ready')
    reported = receipt.get('runPath')
    require(isinstance(reported, str) and bool(reported) and
            Path(reported).is_absolute() and not Path(reported).is_symlink() and
            Path(reported).resolve(strict=True) == root, 'Generic receipt path mismatch')
    prompt = files['REQUEST_ORIGINAL.txt'].decode('utf-8')
    model = report.get('model')
    require(isinstance(model, str) and bool(model.strip()) and
            model == receipt.get('model') and
            (expected_model is None or model == expected_model) and
            (expected_prompt is None or prompt == expected_prompt) and
            sha(files['REQUEST_ORIGINAL.txt']) == report.get('requestSha256') ==
            receipt.get('briefSha256'), 'Generic prompt/model mismatch')
    request_sha = receipt.get('requestSha256')
    require(isinstance(request_sha, str) and SHA.fullmatch(request_sha) and
            (expected_request_sha is None or request_sha == expected_request_sha),
            'Generic request identity mismatch')
    head = receipt.get('headSha')
    require(isinstance(head, str) and HEAD.fullmatch(head) and
            (expected_head is None or head == expected_head),
            'Generic engine HEAD mismatch')
    original = read_generic_json_object(files['MODEL_RESPONSE_ORIGINAL.txt'])
    source = read_generic_json_object(files['B143_SOURCE_REVIEW_ONLY.json'])
    require(set(original) == {'design', 'explanation', 'assumptions'} and
            isinstance(original['design'], dict) and _same_json(original['design'], source),
            'Generic original/source mismatch')
    explanation, assumptions = original['explanation'], original['assumptions']
    require(_limited_text(explanation, 800) and _utf16_length(explanation) >= 3 and
            isinstance(assumptions, list) and len(assumptions) <= 12 and
            all(_limited_text(item, 250) for item in assumptions),
            'Generic original proposal metadata mismatch')
    with tempfile.TemporaryDirectory(prefix='studio-generic-import-') as temp:
        filename = Path(temp) / 'B143_SOURCE_REVIEW_ONLY.json'
        filename.write_bytes(files['B143_SOURCE_REVIEW_ONLY.json'])
        design = load_design(filename)
    require(_same_json(design, source), 'Generic SOURCE loader changed design')
    if revision:
        require(design.get('id') == expected_previous_design.get('id'), 'Generic revision design ID changed')
    if bounds_limit is not None:
        require(set(bounds_limit) == {'width', 'height', 'depth'} and
                all(type(bounds_limit[k]) is int and bounds_limit[k] >= 8 and
                    type(design.get('bounds', {}).get(k)) is int and
                    design['bounds'][k] <= bounds_limit[k] for k in bounds_limit),
                'Generic XYZ bounds exceeded')
    scene = compile_design(design)
    for key in ('sourceSha256', 'geometrySha256'):
        digest = scene.get(key)
        require(isinstance(digest, str) and SHA.fullmatch(digest) and
                digest == report.get(key) == receipt.get(key), 'Generic B143 mismatch: ' + key)
    require(type(report.get('voxels')) is int and report['voxels'] > 0 and
            report['voxels'] == scene.get('stats', {}).get('voxels'),
            'Generic voxel count mismatch')
    require(all(read(name, limits[name]) == raw for name, raw in files.items()),
            'Generic run changed during import')
    note = validate_generic_review_note(dict(
        sourceSha256=scene['sourceSha256'], geometrySha256=scene['geometrySha256'],
        reportSha256=sha(files['RUN_REPORT.json']), receiptSha256=sha(files[RECEIPT_NAME]),
        originalSha256=sha(files['MODEL_RESPONSE_ORIGINAL.txt']),
        explanation=explanation, assumptions=assumptions),
        scene['sourceSha256'], scene['geometrySha256'])
    return dict(design=design, scene=scene, report=report, receipt=receipt,
                genericReview=note,
                kind='revision' if revision else 'new', previousScene=previous_scene,
                reportSha256=sha(files['RUN_REPORT.json']),
                receiptSha256=sha(files[RECEIPT_NAME]),
                originalSha256=sha(files['MODEL_RESPONSE_ORIGINAL.txt']),
                provenance='GENERIC_RECEIPT_NOT_INDEPENDENTLY_ATTESTED',
                artAdopted=False, constructionApproved=False)

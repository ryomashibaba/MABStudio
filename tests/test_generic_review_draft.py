"""Draft metadata round-trip using a fixture compiler; not real inference."""
import json
from app.core import SCHEMA, StudioError, V11_ENGINE_SHA
from app.project_io import save_unapproved_draft, read_unapproved_draft, restore_previous_draft
import pytest


def test_review_note_save_reload_and_undo(tmp_path):
    design = dict(schema=SCHEMA, id='reef')
    scene = dict(sourceSha256='a'*64, geometrySha256='b'*64, designOnly=True,
                 readiness='NOT_PREPARED', worldContacts=0, worldCoordinates=None,
                 stats=dict(constructionApproved=False), BuildPlan=dict(operations=[]))
    note = dict(sourceSha256='a'*64, geometrySha256='b'*64, reportSha256='c'*64,
                receiptSha256='d'*64, originalSha256='e'*64,
                explanation='岩礁の設計意図', assumptions=['水はガラスで表現'])
    metadata = dict(draftKind='new', origin='new-ai', engineSha=V11_ENGINE_SHA,
                    expectedHead=None, expectedHeadSnapshotSha256=None,
                    provider='GENERIC_OWNED_REVIEW', model='qwen3:14b',
                    genericReview=note, editScope=None)
    previous = dict(design=design, sourceSha256='a'*64, geometrySha256='b'*64,
                    provider='GENERIC_OWNED_REVIEW', model='qwen3:14b',
                    editScope=None, genericReview=note)
    metadata['previousDraft'] = previous
    compile_fixture = lambda d: scene
    def save(path, meta):
        return save_unapproved_draft(path, design, meta, 'a'*64, 'b'*64, compile_fixture)
    path = save(tmp_path/'note.json', metadata)
    loaded, meta = read_unapproved_draft(path)
    assert loaded == design
    assert meta['genericReview'] == note
    assert restore_previous_draft(meta, compile_fixture)['genericReview'] == note
    assert json.loads(path.read_text(encoding='utf-8'))['status'] == 'UNAPPROVED'
    old = {k:v for k,v in metadata.items() if k not in ('genericReview','previousDraft')}
    _, old_meta = read_unapproved_draft(save(tmp_path/'legacy.json', old))
    assert 'genericReview' not in old_meta
    for i, invalid in enumerate((
        dict(metadata, genericReview=dict(note, sourceSha256='f'*64)),
        dict(metadata, provider='OFFLINE_DETAIL_EDIT'),
        dict(metadata, previousDraft=dict(previous, genericReview=dict(note, geometrySha256='f'*64))),
    )):
        with pytest.raises(StudioError):
            save(tmp_path/f'invalid-{i}.json', invalid)


def test_draft_reader_rejects_duplicate_keys_and_invalid_json_values(tmp_path):
    for i, (raw, message) in enumerate((
        ('{"schema":"a","schema":"b"}', '重複'),
        ('{"nested":{"a":1,"a":2}}', '重複'),
        ('{"value":NaN}', '非標準'),
        ('{"value":Infinity}', '非標準'),
        ('{"value":-Infinity}', '非標準'),
    )):
        path = tmp_path / f'bad-{i}.json'
        path.write_text(raw, encoding='utf-8')
        with pytest.raises(StudioError, match=message):
            read_unapproved_draft(path)


def test_review_note_cannot_store_unpaired_surrogates(tmp_path):
    design = dict(schema=SCHEMA, id='reef')
    scene = dict(sourceSha256='a'*64, geometrySha256='b'*64, designOnly=True,
                 readiness='NOT_PREPARED', worldContacts=0, worldCoordinates=None,
                 stats=dict(constructionApproved=False), BuildPlan=dict(operations=[]))
    note = dict(sourceSha256='a'*64, geometrySha256='b'*64, reportSha256='c'*64,
                receiptSha256='d'*64, originalSha256='e'*64,
                explanation='invalid\ud800', assumptions=[])
    metadata = dict(draftKind='new', origin='new-ai', engineSha=V11_ENGINE_SHA,
                    expectedHead=None, expectedHeadSnapshotSha256=None,
                    provider='GENERIC_OWNED_REVIEW', model='qwen3:14b',
                    genericReview=note)
    path = tmp_path / 'invalid.json'
    with pytest.raises(StudioError, match='AI説明'):
        save_unapproved_draft(path, design, metadata, 'a'*64, 'b'*64, lambda d: scene)
    assert not path.exists()
    metadata['genericReview'] = dict(note, explanation='正常な説明🚀')
    metadata['extra'] = float('inf')
    with pytest.raises(StudioError, match='JSON'):
        save_unapproved_draft(path, design, metadata, 'a'*64, 'b'*64, lambda d: scene)
    assert not path.exists()

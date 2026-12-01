"""Attach a locally QA-accepted Windows runtime to the existing trusted feed.

Publisher-side only. Never build, start the app, download, or issue model requests.
The feed must already contain the source release; publish its manifest last.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile

HEX40 = re.compile(r'[0-9a-f]{40}\Z')
HEX64 = re.compile(r'[0-9a-f]{64}\Z')
QA_FIELDS = dict(schema='mab-studio-windows-native-acceptance-v1',
    outcome='PASS_WINDOWS_NATIVE_SOURCE_AND_TEST_DOUBLE_ONLY', stage='COMPLETE',
    portableZipNativeSelfCheck='PASS_EXTRACTED_EXE_SYNTHETIC_3128',
    portableZipSourceGui='PASS_EXTRACTED_EXE_PINNED_B143_NATIVE_GUI',
    thirdPartyLicenseFilesIncluded=True)


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def read_json(path, limit):
    with Path(path).open('rb') as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('JSON too large')
    result = json.loads(raw.decode('utf-8-sig'))
    if not isinstance(result, dict):
        raise ValueError('Invalid JSON')
    return result


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=True, indent=2) + '\n', encoding='utf-8')


def publish_portable_update(feed, qa_path):
    feed, qa_path = Path(feed).resolve(strict=True), Path(qa_path).resolve(strict=True)
    manifest = feed / 'STUDIO_RELEASE.json'
    release = read_json(manifest, 4096)
    original_bytes = manifest.read_bytes()
    sha = release.get('releaseSha', '')
    if (release.get('schema') != 'mab-studio-source-release-v1'
            or not isinstance(sha, str) or not HEX40.fullmatch(sha)
            or not re.fullmatch(r'[0-9]{10,15}', str(release.get('releaseSequence', '')))
            or release.get('archiveName') != f'MABStudio_v03_{sha[:7]}_Windows_Update_Once.zip'
            or not isinstance(release.get('archiveSha256'), str)
            or not HEX64.fullmatch(release['archiveSha256'])):
        raise ValueError('Invalid existing source release')
    source_zip = feed / release['archiveName']
    if not source_zip.is_file() or digest(source_zip) != release['archiveSha256']:
        raise ValueError('Source release archive mismatch')
    qa = read_json(qa_path, 128 * 1024)
    if any(type(qa.get(k)) is not type(v) or qa[k] != v for k, v in QA_FIELDS.items()):
        raise ValueError('Portable Windows QA not accepted')
    for key in ('sourceFingerprintSha256', 'previewZipSha256'):
        if not isinstance(qa.get(key), str) or not HEX64.fullmatch(qa[key]):
            raise ValueError('Invalid QA digest')
    archive = qa_path.parent / 'MABStudio-Windows-Native-Preview.zip'
    if (Path(qa.get('previewZip', '')).resolve() != archive.resolve()
            or not archive.is_file() or archive.is_symlink()
            or type(qa.get('previewZipBytes')) is not int
            or not 0 < qa['previewZipBytes'] <= 2 * 1024**3
            or archive.stat().st_size != qa['previewZipBytes']
            or digest(archive) != qa['previewZipSha256']):
        raise ValueError('Portable archive mismatch')
    # Keep only the publisher's non-personal evidence, not machine paths/logs.
    receipt = dict(QA_FIELDS, evidenceOrigin='PUBLISHER_WINDOWS_QA',
        sourceFingerprintSha256=qa['sourceFingerprintSha256'],
        previewZipSha256=qa['previewZipSha256'], previewZipBytes=qa['previewZipBytes'])
    prefix = f'MABStudio_v03_{sha[:7]}'
    archive_name = prefix + '_Portable_Windows.zip'
    receipt_name = prefix + '_Portable_QA.json'
    with tempfile.TemporaryDirectory(prefix='.portable-stage-', dir=feed) as temp:
        stage = Path(temp)
        shutil.copyfile(archive, stage / archive_name)
        if digest(stage / archive_name) != qa['previewZipSha256']:
            raise ValueError('Portable copy mismatch')
        write_json(stage / receipt_name, receipt)
        updated = dict(release, portableArchiveName=archive_name,
            portableArchiveSha256=qa['previewZipSha256'],
            portableQaName=receipt_name, portableQaSha256=digest(stage / receipt_name))
        write_json(stage / manifest.name, updated)
        if (stage / manifest.name).stat().st_size > 4096:
            raise ValueError('Updated manifest too large')
        for name in (archive_name, receipt_name):
            target = feed / name
            if target.is_symlink() or (target.exists() and
                    (not target.is_file() or digest(target) != digest(stage / name))):
                raise ValueError('Existing portable asset differs; publish a new source version')
        if manifest.read_bytes() != original_bytes:
            raise ValueError('Source manifest changed during export')
        for name in (archive_name, receipt_name):
            target = feed / name
            if not target.exists():
                (stage / name).replace(target)
        # A sync client can deliver files out of order; receiver verifies all.
        (stage / manifest.name).replace(manifest)
    return updated


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('feed', type=Path)
    parser.add_argument('qa_receipt', type=Path)
    args = parser.parse_args()
    result = publish_portable_update(args.feed, args.qa_receipt)
    print('Portable assets attached:', result['releaseSha'])


if __name__ == '__main__':
    main()

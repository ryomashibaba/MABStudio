import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.portable_publish import QA_FIELDS, digest, publish_portable_update, write_json


class PortablePublishTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.feed = root / 'feed'
        self.feed.mkdir()
        self.qa_dir = root / 'qa'
        self.qa_dir.mkdir()
        self.qa_path = self.qa_dir / 'WINDOWS_NATIVE_QA.json'
        self.zip = self.qa_dir / 'MABStudio-Windows-Native-Preview.zip'
        self.zip.write_bytes(b'fixture runtime; never an executable')
        self.source = self.feed / 'MABStudio_v03_aaaaaaa_Windows_Update_Once.zip'
        self.source.write_bytes(b'fixture source')
        self.manifest = self.feed / 'STUDIO_RELEASE.json'
        write_json(self.manifest, dict(schema='mab-studio-source-release-v1', releaseSha='a'*40,
            releaseSequence=202612010001, archiveName=self.source.name, archiveSha256=digest(self.source)))
        self.qa = dict(QA_FIELDS, sourceFingerprintSha256='b'*64, previewZip=str(self.zip),
            previewZipSha256=digest(self.zip), previewZipBytes=self.zip.stat().st_size,
            privateLog='should not leave the publisher machine')
        write_json(self.qa_path, self.qa)

    def publish(self):
        return publish_portable_update(self.feed, self.qa_path)

    def check_rejected(self):
        original = self.manifest.read_bytes()
        with self.assertRaises(ValueError):
            self.publish()
        self.assertEqual(original, self.manifest.read_bytes())
        self.assertFalse(list(self.feed.glob('*_Portable*')))

    def test_success_and_idempotency(self):
        result = self.publish()
        self.assertEqual(result, json.loads(self.manifest.read_text()))
        zip_path = self.feed / result['portableArchiveName']
        qa_path = self.feed / result['portableQaName']
        self.assertEqual(zip_path.read_bytes(), self.zip.read_bytes())
        self.assertEqual(digest(zip_path), result['portableArchiveSha256'])
        self.assertEqual(digest(qa_path), result['portableQaSha256'])
        receipt = json.loads(qa_path.read_text())
        self.assertEqual(receipt['evidenceOrigin'], 'PUBLISHER_WINDOWS_QA')
        self.assertNotIn('previewZip', receipt)
        self.assertNotIn('privateLog', receipt)
        self.assertEqual(self.publish(), result)

    def test_reject_failed_qa(self):
        self.qa['outcome'] = 'FAIL'
        write_json(self.qa_path, self.qa)
        self.check_rejected()

    def test_reject_missing_license_evidence(self):
        self.qa['thirdPartyLicenseFilesIncluded'] = 1
        write_json(self.qa_path, self.qa)
        self.check_rejected()

    def test_reject_wrong_source_archive(self):
        self.source.write_bytes(b'changed')
        self.check_rejected()

    def test_reject_wrong_runtime_archive(self):
        self.zip.write_bytes(b'changed')
        self.check_rejected()

    def test_reject_qa_path_mismatch(self):
        self.qa['previewZip'] = str(self.source)
        write_json(self.qa_path, self.qa)
        self.check_rejected()

    def test_reject_missing_portable_test(self):
        del self.qa['portableZipSourceGui']
        write_json(self.qa_path, self.qa)
        self.check_rejected()

    def test_existing_assets_unchanged(self):
        result = self.publish()
        target = self.feed / result['portableArchiveName']
        target.write_bytes(b'different existing asset')
        original = self.manifest.read_bytes()
        with self.assertRaises(ValueError):
            self.publish()
        self.assertEqual(target.read_bytes(), b'different existing asset')
        self.assertEqual(self.manifest.read_bytes(), original)

    def test_copy_damage_never_publishes(self):
        def corrupt(src, dst):
            Path(dst).write_bytes(b'copy error')
        with patch('app.portable_publish.shutil.copyfile', side_effect=corrupt):
            self.check_rejected()


if __name__ == '__main__':
    unittest.main()

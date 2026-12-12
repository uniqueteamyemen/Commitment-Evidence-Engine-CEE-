from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path

from cee.storage import LocalFilesystemArtifactStorage, StoragePathError


class LocalFilesystemArtifactStorageTests(unittest.TestCase):
    def test_put_open_and_delete_preserve_exact_bytes(self):
        expected = b"CEE local artifact storage test\x00with binary data"
        with tempfile.TemporaryDirectory(prefix="cee-storage-test-") as root:
            storage = LocalFilesystemArtifactStorage(root)
            storage.put("tenant/case/artifact.bin", io.BytesIO(expected))

            with storage.open("tenant/case/artifact.bin") as stored:
                self.assertEqual(stored.read(), expected)

            storage.delete("tenant/case/artifact.bin")
            self.assertFalse((Path(root) / "tenant/case/artifact.bin").exists())

    def test_path_traversal_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix="cee-storage-path-test-") as root:
            storage = LocalFilesystemArtifactStorage(root)
            with self.assertRaises(StoragePathError):
                storage.put("../escape.bin", io.BytesIO(b"no"))
            with self.assertRaises(StoragePathError):
                storage.open("../../etc/passwd")

    def test_failed_copy_does_not_publish_partial_destination(self):
        class BrokenStream:
            def read(self, size=-1):
                raise OSError("synthetic stream failure")

        with tempfile.TemporaryDirectory(prefix="cee-storage-failure-") as root:
            storage = LocalFilesystemArtifactStorage(root)
            with self.assertRaises(OSError):
                storage.put("tenant/case/incomplete.bin", BrokenStream())
            self.assertFalse((Path(root) / "tenant/case/incomplete.bin").exists())
            self.assertEqual(list(Path(root).rglob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()

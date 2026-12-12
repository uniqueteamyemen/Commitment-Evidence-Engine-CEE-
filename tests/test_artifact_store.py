from __future__ import annotations

import hashlib
import io
import tempfile
import unittest

from cee.artifacts.store import ArtifactIntegrityError, ArtifactStore
from cee.storage import LocalFilesystemArtifactStorage


class ArtifactStoreTests(unittest.TestCase):
    def test_put_and_open_verify_exact_bytes_length_and_sha256(self):
        expected = b"durable artifact bytes\x00with binary data"
        sha256 = hashlib.sha256(expected).hexdigest()
        with tempfile.TemporaryDirectory(prefix="cee-artifact-store-") as root:
            store = ArtifactStore(LocalFilesystemArtifactStorage(root))
            store.put_verified(
                "tenant/case/artifact.bin",
                io.BytesIO(expected),
                expected_sha256=sha256,
                expected_byte_length=len(expected),
            )
            with store.open_verified(
                "tenant/case/artifact.bin",
                expected_sha256=sha256,
                expected_byte_length=len(expected),
            ) as recovered:
                self.assertEqual(recovered.read(), expected)

    def test_put_verification_failure_removes_the_untrusted_object(self):
        actual = b"actual bytes"
        with tempfile.TemporaryDirectory(prefix="cee-artifact-store-fail-") as root:
            storage = LocalFilesystemArtifactStorage(root)
            store = ArtifactStore(storage)
            with self.assertRaises(ArtifactIntegrityError):
                store.put_verified(
                    "tenant/case/artifact.bin",
                    io.BytesIO(actual),
                    expected_sha256=hashlib.sha256(b"different bytes").hexdigest(),
                    expected_byte_length=len(actual),
                )
            self.assertFalse((storage.root / "tenant/case/artifact.bin").exists())

    def test_open_verification_detects_length_or_digest_mismatch(self):
        expected = b"captured file"
        with tempfile.TemporaryDirectory(prefix="cee-artifact-store-corrupt-") as root:
            store = ArtifactStore(LocalFilesystemArtifactStorage(root))
            store._storage.put("tenant/case/artifact.bin", io.BytesIO(b"tampered"))
            with self.assertRaises(ArtifactIntegrityError):
                store.open_verified(
                    "tenant/case/artifact.bin",
                    expected_sha256=hashlib.sha256(expected).hexdigest(),
                    expected_byte_length=len(expected),
                )


if __name__ == "__main__":
    unittest.main()

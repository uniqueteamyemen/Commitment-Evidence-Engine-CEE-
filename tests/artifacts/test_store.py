from __future__ import annotations

import hashlib
import io
import tempfile
import unittest
from pathlib import Path

from cee.artifacts.store import ArtifactIntegrityError, ArtifactStore
from cee.storage import LocalFilesystemArtifactStorage


class ArtifactStoreTests(unittest.TestCase):
    def test_put_and_open_verified_return_exact_captured_bytes(self):
        expected = b"artifact store verifies bytes before returning them\x00"
        digest = hashlib.sha256(expected).hexdigest()
        with tempfile.TemporaryDirectory(prefix="cee-artifact-store-") as root:
            store = ArtifactStore(LocalFilesystemArtifactStorage(root))
            captured = store.put(
                "tenant/case/object",
                io.BytesIO(expected),
                expected_sha256=digest,
                expected_byte_length=len(expected),
            )
            self.assertEqual(captured.sha256, digest)
            self.assertEqual(captured.byte_length, len(expected))
            with store.open_verified(
                "tenant/case/object",
                expected_sha256=digest,
                expected_byte_length=len(expected),
            ) as retrieved:
                self.assertEqual(retrieved.read(), expected)

    def test_put_rejects_backend_bytes_that_do_not_match_capture_metadata(self):
        expected = b"correct captured bytes"
        wrong = b"different bytes"

        class WrongBackend:
            def put(self, key, source):
                source.read()
                self.path = Path(root) / key
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_bytes(wrong)

            def open(self, key):
                return (Path(root) / key).open("rb")

            def delete(self, key):
                (Path(root) / key).unlink(missing_ok=True)

        with tempfile.TemporaryDirectory(prefix="cee-artifact-store-wrong-") as root:
            store = ArtifactStore(WrongBackend())
            with self.assertRaises(ArtifactIntegrityError):
                store.put(
                    "tenant/case/object",
                    io.BytesIO(expected),
                    expected_sha256=hashlib.sha256(expected).hexdigest(),
                    expected_byte_length=len(expected),
                )
            self.assertFalse((Path(root) / "tenant/case/object").exists())

    def test_open_verified_rejects_corruption_and_closes_untrusted_stream(self):
        original = b"original artifact bytes"
        corrupted = b"corrupt artifact bytes"

        class TrackingStream(io.BytesIO):
            was_closed = False

            def close(self):
                self.was_closed = True
                super().close()

        class TrackingBackend:
            def __init__(self):
                self.stream = TrackingStream(corrupted)

            def put(self, key, source):
                raise NotImplementedError

            def open(self, key):
                return self.stream

            def delete(self, key):
                return None

        backend = TrackingBackend()
        store = ArtifactStore(backend)
        with self.assertRaises(ArtifactIntegrityError):
            store.open_verified(
                "key",
                expected_sha256=hashlib.sha256(original).hexdigest(),
                expected_byte_length=len(original),
            )
        self.assertTrue(backend.stream.was_closed)


if __name__ == "__main__":
    unittest.main()

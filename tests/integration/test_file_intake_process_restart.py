from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from datetime import datetime, timezone
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from cee.persistence.database import build_engine, build_session_factory
from cee.persistence.models import CaseRow, TenantRow


DATABASE_URL = os.environ.get("CEE_DATABASE_URL")


@unittest.skipUnless(DATABASE_URL, "CEE_DATABASE_URL is required for process-restart durability test")
class FileIntakeProcessRestartIntegrationTests(unittest.TestCase):
    def _free_port(self) -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as candidate:
            candidate.bind(("127.0.0.1", 0))
            return int(candidate.getsockname()[1])

    def _start_server(self, *, root: str, tenant_id: str, port: int) -> subprocess.Popen:
        repository_root = Path(__file__).resolve().parents[2]
        env = os.environ.copy()
        source_path = str(repository_root / "src")
        existing_pythonpath = env.get("PYTHONPATH")
        env["PYTHONPATH"] = (
            source_path + os.pathsep + existing_pythonpath
            if existing_pythonpath
            else source_path
        )
        env.update(
            {
                "CEE_ENVIRONMENT": "development",
                "CEE_DATABASE_URL": DATABASE_URL,
                "CEE_DEV_TENANT_ID": tenant_id,
                "CEE_DEV_ACTOR_ID": "restart-durability-test",
                "CEE_ARTIFACT_ROOT": root,
            }
        )
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "cee.api.app:create_app_from_env",
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--log-level",
                "error",
            ],
            cwd=str(repository_root),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        self._wait_until_ready(process, port)
        return process

    def _wait_until_ready(self, process: subprocess.Popen, port: int) -> None:
        deadline = time.monotonic() + 30
        url = f"http://127.0.0.1:{port}/health"
        last_error = None
        while time.monotonic() < deadline:
            if process.poll() is not None:
                diagnostic = self._take_stderr(process)
                self.fail(
                    "CEE API process exited before readiness "
                    f"with code {process.returncode}. stderr:\\n{diagnostic}"
                )
            try:
                with urlopen(url, timeout=1) as response:
                    if response.status == 200:
                        return
            except (OSError, URLError) as exc:
                last_error = exc
            time.sleep(0.2)
        diagnostic = self._stop_server(process)
        self.fail(
            f"CEE API did not become ready; last error: {last_error!r}. "
            f"stderr:\\n{diagnostic}"
        )

    @staticmethod
    def _take_stderr(process: subprocess.Popen) -> str:
        if process.stderr is None:
            return ""
        try:
            return process.stderr.read()
        finally:
            process.stderr.close()

    @classmethod
    def _stop_server(cls, process: subprocess.Popen | None) -> str:
        if process is None:
            return ""
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
        return cls._take_stderr(process)

    @staticmethod
    def _json_request(url: str, method: str, payload: dict | None = None):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if data is not None else {}
        request = Request(url, data=data, headers=headers, method=method)
        with urlopen(request, timeout=15) as response:
            body = response.read()
            return json.loads(body.decode("utf-8")) if body else None

    @staticmethod
    def _upload_file(url: str, file_bytes: bytes, *, idempotency_key: str = "restart-proof") -> dict:
        boundary = "cee-" + uuid4().hex
        body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="restart-proof.bin"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode("ascii") + file_bytes + (
            f"\r\n--{boundary}\r\n"
            'Content-Disposition: form-data; name="idempotency_key"\r\n\r\n'
            f"{idempotency_key}\r\n"
            f"--{boundary}--\r\n"
        ).encode("ascii")
        request = Request(
            url,
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    def _seed_case(self, *, tenant_id: str, case_id: str) -> None:
        engine = build_engine(DATABASE_URL)
        session_factory = build_session_factory(engine)
        try:
            with session_factory() as session, session.begin():
                now = datetime.now(timezone.utc)
                session.add(
                    TenantRow(
                        tenant_id=tenant_id,
                        name="Process interruption recovery tenant",
                        created_at=now,
                    )
                )
                # Commit the referenced tenant row before inserting its case.
                session.flush()
                session.add(
                    CaseRow(
                        case_id=case_id,
                        tenant_id=tenant_id,
                        created_by="process-interruption-test",
                        title="Recover interrupted artifact intake",
                        profile_id="platform.file_intake",
                        profile_version="0.1",
                        state="draft",
                        created_at=now,
                    )
                )
        finally:
            engine.dispose()

    def test_upload_survives_full_api_process_restart_with_same_mysql_and_artifact_root(self):
        tenant_id = f"tenant-restart-{uuid4().hex}"
        payload = (
            b"CEE process restart durability proof\r\n"
            b"the original byte stream must survive process termination\x00"
        )
        expected_sha256 = hashlib.sha256(payload).hexdigest()
        process = None

        with tempfile.TemporaryDirectory(prefix="cee-restart-artifacts-") as root:
            port = self._free_port()
            base_url = f"http://127.0.0.1:{port}"
            try:
                process = self._start_server(root=root, tenant_id=tenant_id, port=port)
                case = self._json_request(
                    f"{base_url}/cases",
                    "POST",
                    {
                        "title": "Process restart durability",
                        "profile_id": "platform.file_intake",
                        "profile_version": "0.1",
                    },
                )
                uploaded = self._upload_file(
                    f"{base_url}/cases/{case['case_id']}/inputs",
                    payload,
                )
                self.assertEqual(uploaded["sha256"], expected_sha256)
                self.assertEqual(uploaded["byte_length"], len(payload))
                artifact_id = uploaded["artifact_id"]
                case_id = case["case_id"]

                self._stop_server(process)
                process = None

                stored_files = [path for path in Path(root).rglob("*") if path.is_file()]
                self.assertEqual(len(stored_files), 1)
                self.assertEqual(stored_files[0].read_bytes(), payload)

                # This is a new OS process, not a new TestClient or store object.
                process = self._start_server(root=root, tenant_id=tenant_id, port=port)
                metadata = self._json_request(
                    f"{base_url}/cases/{case_id}/artifacts/{artifact_id}",
                    "GET",
                )
                request = Request(
                    f"{base_url}/cases/{case_id}/artifacts/{artifact_id}/content",
                    method="GET",
                )
                with urlopen(request, timeout=20) as response:
                    retrieved = response.read()

                self.assertEqual(retrieved, payload)
                self.assertEqual(metadata["byte_length"], len(retrieved))
                self.assertEqual(metadata["sha256"], expected_sha256)
                self.assertEqual(hashlib.sha256(retrieved).hexdigest(), metadata["sha256"])
            finally:
                self._stop_server(process)

    def test_process_interruption_after_blob_write_before_mysql_commit_is_recovered_by_retry(self):
        tenant_id = f"tenant-interruption-{uuid4().hex}"
        case_id = f"case-{uuid4().hex}"
        payload = b"blob written before process exits without metadata commit\x00"
        digest = hashlib.sha256(payload).hexdigest()
        encoded_payload = base64.b64encode(payload).decode("ascii")
        self._seed_case(tenant_id=tenant_id, case_id=case_id)

        with tempfile.TemporaryDirectory(prefix="cee-interruption-artifacts-") as root:
            repository_root = Path(__file__).resolve().parents[2]
            env = os.environ.copy()
            source_path = str(repository_root / "src")
            existing_pythonpath = env.get("PYTHONPATH")
            env["PYTHONPATH"] = (
                source_path + os.pathsep + existing_pythonpath
                if existing_pythonpath
                else source_path
            )
            env.update(
                {
                    "CEE_DATABASE_URL": DATABASE_URL,
                    "CEE_ARTIFACT_ROOT": root,
                }
            )
            crash_script = textwrap.dedent(
                f"""
                import base64
                import io
                import os
                from cee.artifacts.repository import ArtifactRepository
                from cee.artifacts.service import ArtifactIntakeService
                from cee.artifacts.store import ArtifactStore
                from cee.persistence.database import build_engine, build_session_factory
                from cee.storage import LocalFilesystemArtifactStorage

                class StopBeforeMetadataCommit:
                    def __init__(self, delegate):
                        self.delegate = delegate

                    def __getattr__(self, name):
                        return getattr(self.delegate, name)

                    def create_artifact_with_input(self, **kwargs):
                        os._exit(73)

                engine = build_engine({DATABASE_URL!r})
                session_factory = build_session_factory(engine)
                repository = StopBeforeMetadataCommit(ArtifactRepository(session_factory))
                store = ArtifactStore(
                    LocalFilesystemArtifactStorage({root!r})
                )
                service = ArtifactIntakeService(repository, store)
                service.upload(
                    tenant_id={tenant_id!r},
                    actor_id="process-interruption-test",
                    case_id={case_id!r},
                    source=io.BytesIO(base64.b64decode({encoded_payload!r})),
                    original_name="interrupted.bin",
                    media_type="application/octet-stream",
                    idempotency_key="recover-after-process-exit",
                )
                raise SystemExit("the interruption hook should have terminated the process")
                """
            )
            interrupted = subprocess.run(
                [sys.executable, "-c", crash_script],
                cwd=str(repository_root),
                env=env,
                timeout=30,
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(interrupted.returncode, 73, interrupted.stderr)

            storage_files = [path for path in Path(root).rglob("*") if path.is_file()]
            self.assertEqual(len(storage_files), 1)
            self.assertEqual(storage_files[0].read_bytes(), payload)

            # The child process exited before the metadata transaction was started.
            engine = build_engine(DATABASE_URL)
            session_factory = build_session_factory(engine)
            try:
                from cee.artifacts.repository import ArtifactRepository

                repository = ArtifactRepository(session_factory)
                self.assertIsNone(
                    repository.find_artifact_by_digest(
                        tenant_id=tenant_id,
                        case_id=case_id,
                        sha256=digest,
                    )
                )
            finally:
                engine.dispose()

            port = self._free_port()
            base_url = f"http://127.0.0.1:{port}"
            process = None
            try:
                process = self._start_server(root=root, tenant_id=tenant_id, port=port)
                recovered = self._upload_file(
                    f"{base_url}/cases/{case_id}/inputs",
                    payload,
                    idempotency_key="recover-after-process-exit",
                )
                self.assertEqual(recovered["sha256"], digest)
                self.assertEqual(recovered["byte_length"], len(payload))
                metadata = self._json_request(
                    f"{base_url}/cases/{case_id}/artifacts/{recovered['artifact_id']}",
                    "GET",
                )
                with urlopen(
                    Request(
                        f"{base_url}/cases/{case_id}/artifacts/{recovered['artifact_id']}/content",
                        method="GET",
                    ),
                    timeout=20,
                ) as response:
                    retrieved = response.read()

                self.assertEqual(retrieved, payload)
                self.assertEqual(metadata["sha256"], digest)
                self.assertEqual(metadata["byte_length"], len(payload))
                self.assertEqual(hashlib.sha256(retrieved).hexdigest(), digest)
                self.assertEqual(
                    len([path for path in Path(root).rglob("*") if path.is_file()]),
                    1,
                )
            finally:
                self._stop_server(process)


if __name__ == "__main__":
    unittest.main()

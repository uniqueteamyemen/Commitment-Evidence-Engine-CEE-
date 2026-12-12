from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from uuid import uuid4

import httpx

from cee.artifacts.repository import ArtifactRepository
from cee.persistence.database import build_engine, build_session_factory


DATABASE_URL = os.environ.get("CEE_DATABASE_URL")


@unittest.skipUnless(DATABASE_URL, "CEE_DATABASE_URL is required for process restart tests")
class ApiProcessRestartIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tenant_id = f"tenant-{uuid4().hex}"
        self.actor_id = f"restart-test-{uuid4().hex}"
        engine = build_engine(DATABASE_URL)
        self.session_factory = build_session_factory(engine)
        try:
            ArtifactRepository(self.session_factory).ensure_tenant(
                self.tenant_id, "CEE process restart test tenant"
            )
        finally:
            engine.dispose()

        # A stable on-disk workspace path is shared by both independent API
        # processes. It is not a TemporaryDirectory owned by either process.
        self.storage_root = (
            Path.cwd() / ".cee-test-artifacts" / f"restart-{uuid4().hex}"
        )
        self.storage_root.mkdir(parents=True, exist_ok=False)
        self.processes: list[tuple[subprocess.Popen, object]] = []

    def tearDown(self):
        for process, log_file in self.processes:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)
            log_file.close()
        # Remove the persistent test root only after all child processes have
        # stopped and the fresh process has completed byte/digest assertions.
        shutil.rmtree(self.storage_root, ignore_errors=True)

    def _free_port(self) -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            return int(sock.getsockname()[1])

    def _start_api_process(self) -> tuple[subprocess.Popen, str]:
        port = self._free_port()
        base_url = f"http://127.0.0.1:{port}"
        script = Path(__file__).with_name("serve_test_api.py")
        repository_root = Path(__file__).resolve().parents[2]
        environment = os.environ.copy()
        environment.update(
            {
                "CEE_DATABASE_URL": DATABASE_URL,
                "CEE_RESTART_TENANT_ID": self.tenant_id,
                "CEE_RESTART_ACTOR_ID": self.actor_id,
                "CEE_ARTIFACT_ROOT": str(self.storage_root),
                "CEE_RESTART_PORT": str(port),
                "PYTHONPATH": os.pathsep.join(
                    [str(repository_root / "src"), environment.get("PYTHONPATH", "")]
                ),
            }
        )
        log_file = tempfile.TemporaryFile(mode="w+t")
        process = subprocess.Popen(
            [sys.executable, str(script)],
            cwd=repository_root,
            env=environment,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            text=True,
        )
        self.processes.append((process, log_file))

        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            if process.poll() is not None:
                log_file.seek(0)
                self.fail(f"CEE API process exited during startup:\n{log_file.read()}")
            try:
                response = httpx.get(f"{base_url}/health", timeout=1.0)
                if response.status_code == 200:
                    return process, base_url
            except httpx.HTTPError:
                pass
            time.sleep(0.2)

        process.terminate()
        process.wait(timeout=10)
        log_file.seek(0)
        self.fail(f"CEE API process did not become healthy:\n{log_file.read()}")

    def _stop_api_process(self, process: subprocess.Popen) -> None:
        process.terminate()
        process.wait(timeout=15)
        self.assertIsNotNone(process.poll())

    def test_uploaded_file_survives_a_real_api_process_restart(self):
        expected = (
            b"CEE restart durability proof\x00"
            b"same MySQL metadata, same persistent artifact root, new API process"
        )
        process_one, base_one = self._start_api_process()
        with httpx.Client(timeout=10.0) as client:
            case_response = client.post(
                f"{base_one}/cases",
                json={
                    "title": "Restart persistence case",
                    "profile_id": "shared.file_intake",
                    "profile_version": "0.1",
                },
            )
            self.assertEqual(case_response.status_code, 201, case_response.text)
            case_id = case_response.json()["case_id"]

            upload_response = client.post(
                f"{base_one}/cases/{case_id}/inputs",
                files={"file": ("restart-proof.bin", expected, "application/octet-stream")},
                data={"idempotency_key": "restart-proof-key"},
            )
            self.assertEqual(upload_response.status_code, 201, upload_response.text)
            upload = upload_response.json()
            expected_sha256 = hashlib.sha256(expected).hexdigest()
            self.assertEqual(upload["sha256"], expected_sha256)
            self.assertEqual(upload["byte_length"], len(expected))

        # Stop the first Uvicorn process entirely. The second process constructs
        # a fresh engine, session factory, API app, and storage adapter.
        self._stop_api_process(process_one)
        process_two, base_two = self._start_api_process()
        try:
            with httpx.Client(timeout=10.0) as client:
                metadata = client.get(
                    f"{base_two}/cases/{case_id}/artifacts/{upload['artifact_id']}"
                )
                self.assertEqual(metadata.status_code, 200, metadata.text)
                self.assertEqual(metadata.json()["sha256"], expected_sha256)
                self.assertEqual(metadata.json()["byte_length"], len(expected))

                downloaded = client.get(
                    f"{base_two}/cases/{case_id}/artifacts/{upload['artifact_id']}/content"
                )
                self.assertEqual(downloaded.status_code, 200, downloaded.text)
                self.assertEqual(downloaded.content, expected)
                self.assertEqual(len(downloaded.content), len(expected))
                self.assertEqual(
                    hashlib.sha256(downloaded.content).hexdigest(),
                    expected_sha256,
                )
        finally:
            self._stop_api_process(process_two)


if __name__ == "__main__":
    unittest.main()

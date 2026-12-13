from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from cee.runtime.contracts import (
    CaseDescriptor,
    CaseState,
    InputKind,
    InputRegistration,
    JobStage,
    JobState,
    PipelineJob,
    RunEvidenceRef,
    RunInputRef,
    RunManifest,
    RuntimeContractError,
    transition_job,
)

UTC = timezone.utc
T0 = datetime(2026, 12, 12, 8, 0, tzinfo=UTC)
HASH_A = "a" * 64
HASH_B = "b" * 64
COMMIT = "0123456789abcdef0123456789abcdef01234567"


class CaseAndInputContractTests(unittest.TestCase):
    def test_case_descriptor_normalizes_time_and_keeps_profile_version(self):
        case = CaseDescriptor(
            case_id="case-1",
            tenant_id="tenant-1",
            created_by="user-1",
            title="Evidence review",
            profile_id="research.claim_source_review",
            profile_version="0.1",
            created_at="2026-12-12T08:00:00+03:00",
        )
        self.assertEqual(case.created_at, T0.replace(hour=5))
        self.assertEqual(case.state, CaseState.DRAFT)
        self.assertEqual(case.to_dict()["profile_version"], "0.1")

    def test_case_rejects_naive_timestamp(self):
        with self.assertRaises(ValueError):
            CaseDescriptor(
                case_id="case-1",
                tenant_id="tenant-1",
                created_by="user-1",
                title="Case",
                profile_id="commitment.quantity_threshold",
                profile_version="0.1",
                created_at=datetime(2026, 12, 12, 8, 0),
            )

    def test_file_input_requires_original_name(self):
        with self.assertRaises(RuntimeContractError):
            InputRegistration(
                input_id="input-1",
                case_id="case-1",
                submitted_by="user-1",
                kind=InputKind.FILE,
                submitted_at=T0,
            )

    def test_sitemap_input_requires_absolute_http_uri_without_credentials(self):
        accepted = InputRegistration(
            input_id="input-1",
            case_id="case-1",
            submitted_by="user-1",
            kind=InputKind.SITEMAP,
            submitted_at=T0,
            source_uri="https://example.org/sitemap.xml",
        )
        self.assertEqual(accepted.source_uri, "https://example.org/sitemap.xml")

        for uri in ("ftp://example.org/sitemap.xml", "https://user:secret@example.org/map.xml", "/sitemap.xml"):
            with self.subTest(uri=uri):
                with self.assertRaises(RuntimeContractError):
                    InputRegistration(
                        input_id="input-invalid",
                        case_id="case-1",
                        submitted_by="user-1",
                        kind=InputKind.SITEMAP,
                        submitted_at=T0,
                        source_uri=uri,
                    )


class JobLifecycleTests(unittest.TestCase):
    def make_job(self, *, max_attempts=3):
        return PipelineJob(
            job_id="job-1",
            case_id="case-1",
            stage=JobStage.ACQUISITION,
            state=JobState.QUEUED,
            created_at=T0,
            updated_at=T0,
            max_attempts=max_attempts,
        )

    def test_running_requires_worker_and_unexpired_lease(self):
        with self.assertRaises(RuntimeContractError):
            transition_job(self.make_job(), JobState.RUNNING, T0 + timedelta(seconds=1))

        with self.assertRaises(RuntimeContractError):
            transition_job(
                self.make_job(),
                JobState.RUNNING,
                T0 + timedelta(seconds=1),
                worker_id="worker-1",
                lease_expires_at=T0 + timedelta(seconds=1),
            )

    def test_job_runs_to_success_and_completes_progress(self):
        job = self.make_job()
        running = transition_job(
            job,
            JobState.RUNNING,
            T0 + timedelta(seconds=1),
            worker_id="worker-1",
            lease_expires_at=T0 + timedelta(minutes=1),
            progress_permille=250,
        )
        self.assertEqual(running.attempt, 1)
        self.assertEqual(running.state, JobState.RUNNING)
        self.assertEqual(running.progress_permille, 250)

        done = transition_job(running, JobState.SUCCEEDED, T0 + timedelta(seconds=30))
        self.assertEqual(done.state, JobState.SUCCEEDED)
        self.assertEqual(done.progress_permille, 1000)
        self.assertIsNone(done.worker_id)
        self.assertIsNone(done.lease_expires_at)

    def test_failed_job_requires_code_and_can_be_retried(self):
        running = transition_job(
            self.make_job(),
            JobState.RUNNING,
            T0 + timedelta(seconds=1),
            worker_id="worker-1",
            lease_expires_at=T0 + timedelta(minutes=1),
        )
        with self.assertRaises(RuntimeContractError):
            transition_job(running, JobState.FAILED, T0 + timedelta(seconds=2))

        failed = transition_job(
            running,
            JobState.FAILED,
            T0 + timedelta(seconds=2),
            failure_code="SOURCE_TIMEOUT",
        )
        queued = transition_job(failed, JobState.QUEUED, T0 + timedelta(seconds=3))
        self.assertEqual(queued.state, JobState.QUEUED)
        self.assertIsNone(queued.failure_code)
        self.assertEqual(queued.progress_permille, 0)

        retried = transition_job(
            queued,
            JobState.RUNNING,
            T0 + timedelta(seconds=4),
            worker_id="worker-2",
            lease_expires_at=T0 + timedelta(minutes=2),
        )
        self.assertEqual(retried.attempt, 2)

    def test_retry_limit_is_enforced(self):
        job = self.make_job(max_attempts=1)
        running = transition_job(
            job,
            JobState.RUNNING,
            T0 + timedelta(seconds=1),
            worker_id="worker-1",
            lease_expires_at=T0 + timedelta(minutes=1),
        )
        failed = transition_job(
            running,
            JobState.FAILED,
            T0 + timedelta(seconds=2),
            failure_code="WORKER_CRASH",
        )
        with self.assertRaises(RuntimeContractError):
            transition_job(failed, JobState.QUEUED, T0 + timedelta(seconds=3))

    def test_running_and_succeeded_progress_invariants(self):
        job = self.make_job()
        with self.assertRaises(RuntimeContractError):
            transition_job(
                job,
                JobState.RUNNING,
                T0 + timedelta(seconds=1),
                worker_id="worker-1",
                lease_expires_at=T0 + timedelta(minutes=1),
                progress_permille=1000,
            )

        with self.assertRaises(RuntimeContractError):
            PipelineJob(
                job_id="job-invalid",
                case_id="case-1",
                stage=JobStage.ACQUISITION,
                state=JobState.SUCCEEDED,
                created_at=T0,
                updated_at=T0 + timedelta(seconds=1),
                attempt=1,
                progress_permille=999,
                started_at=T0,
                finished_at=T0 + timedelta(seconds=1),
            )

    def test_executed_job_cannot_have_zero_attempts(self):
        with self.assertRaises(RuntimeContractError):
            PipelineJob(
                job_id="job-invalid",
                case_id="case-1",
                stage=JobStage.ACQUISITION,
                state=JobState.FAILED,
                created_at=T0,
                updated_at=T0 + timedelta(seconds=1),
                failure_code="WORKER_CRASH",
                finished_at=T0 + timedelta(seconds=1),
            )

    def test_terminal_job_cannot_be_reopened(self):
        running = transition_job(
            self.make_job(),
            JobState.RUNNING,
            T0 + timedelta(seconds=1),
            worker_id="worker-1",
            lease_expires_at=T0 + timedelta(minutes=1),
        )
        done = transition_job(running, JobState.SUCCEEDED, T0 + timedelta(seconds=2))
        with self.assertRaises(RuntimeContractError):
            transition_job(done, JobState.QUEUED, T0 + timedelta(seconds=3))

    def test_job_time_cannot_move_backwards(self):
        with self.assertRaises(RuntimeContractError):
            transition_job(self.make_job(), JobState.RUNNING, T0 - timedelta(seconds=1))


class RunManifestTests(unittest.TestCase):
    def make_manifest(self, inputs):
        return RunManifest(
            run_id="run-1",
            case_id="case-1",
            profile_id="research.claim_source_review",
            profile_version="0.1",
            ruleset_version="research-matcher/0.1",
            as_of=T0,
            software_commit_sha=COMMIT,
            created_at=T0 + timedelta(seconds=1),
            inputs=tuple(inputs),
        )

    def test_manifest_hash_is_independent_of_input_order(self):
        a = RunInputRef("input-a", HASH_A, ("evidence-2", "evidence-1"))
        b = RunInputRef("input-b", HASH_B, ("evidence-3",))
        first = self.make_manifest([a, b])
        second = self.make_manifest([b, a])

        self.assertEqual(first.inputs, second.inputs)
        self.assertEqual(first.manifest_sha256, second.manifest_sha256)
        self.assertEqual(first.to_dict()["manifest_sha256"], first.manifest_sha256)

    def test_manifest_rejects_duplicate_input_ids(self):
        a = RunInputRef("input-a", HASH_A, ("evidence-1",))
        with self.assertRaises(RuntimeContractError):
            self.make_manifest([a, a])

    def test_input_reference_rejects_invalid_hash_and_duplicate_evidence(self):
        with self.assertRaises(RuntimeContractError):
            RunInputRef("input-a", "not-a-hash", ("evidence-1",))
        with self.assertRaises(RuntimeContractError):
            RunInputRef("input-a", HASH_A, ("evidence-1", "evidence-1"))

    def test_manifest_hash_binds_evidence_and_normalization_references(self):
        evidence_a = RunEvidenceRef(
            input_id="input-a",
            evidence_id="evidence-a",
            source_id="source-a",
            source_artifact_id="artifact-source-a",
            source_artifact_sha256=HASH_A,
            extraction_artifact_id="artifact-extraction-a",
            extraction_artifact_sha256=HASH_B,
            normalization_ids=("norm-b", "norm-a"),
            review_decision_id="review-a",
            review_state="accepted",
        )
        evidence_b = RunEvidenceRef(
            input_id="input-b",
            evidence_id="evidence-b",
            source_id="source-b",
            source_artifact_id="artifact-source-b",
            source_artifact_sha256=HASH_B,
            extraction_artifact_id="artifact-extraction-b",
            extraction_artifact_sha256=HASH_A,
        )
        first = RunManifest(
            run_id="run-1",
            case_id="case-1",
            profile_id="commitment.quantity_threshold",
            profile_version="0.1",
            ruleset_version="commitment-judge/0.1",
            as_of=T0,
            software_commit_sha=COMMIT,
            created_at=T0 + timedelta(seconds=1),
            inputs=(),
            evidence_refs=(evidence_b, evidence_a),
            profile_input_sha256=HASH_A,
        )
        second = RunManifest(
            run_id="run-1",
            case_id="case-1",
            profile_id="commitment.quantity_threshold",
            profile_version="0.1",
            ruleset_version="commitment-judge/0.1",
            as_of=T0,
            software_commit_sha=COMMIT,
            created_at=T0 + timedelta(seconds=1),
            inputs=(),
            evidence_refs=(evidence_a, evidence_b),
            profile_input_sha256=HASH_A,
        )
        self.assertEqual(first.manifest_sha256, second.manifest_sha256)
        self.assertEqual(
            first.to_dict()["evidence_refs"][0]["normalization_ids"],
            ["norm-a", "norm-b"],
        )
        changed = RunManifest(
            run_id="run-1",
            case_id="case-1",
            profile_id="commitment.quantity_threshold",
            profile_version="0.1",
            ruleset_version="commitment-judge/0.1",
            as_of=T0,
            software_commit_sha=COMMIT,
            created_at=T0 + timedelta(seconds=1),
            inputs=(),
            evidence_refs=(evidence_a, evidence_b),
            profile_input_sha256=HASH_B,
        )
        self.assertNotEqual(first.manifest_sha256, changed.manifest_sha256)

    def test_run_evidence_ref_rejects_duplicate_normalizations_and_bad_hashes(self):
        with self.assertRaises(RuntimeContractError):
            RunEvidenceRef(
                input_id="input-1",
                evidence_id="evidence-1",
                source_id="source-1",
                source_artifact_id="source-artifact",
                source_artifact_sha256="not-a-sha",
                extraction_artifact_id="extraction-artifact",
                extraction_artifact_sha256=HASH_A,
            )
        with self.assertRaises(RuntimeContractError):
            RunEvidenceRef(
                input_id="input-1",
                evidence_id="evidence-1",
                source_id="source-1",
                source_artifact_id="source-artifact",
                source_artifact_sha256=HASH_A,
                extraction_artifact_id="extraction-artifact",
                extraction_artifact_sha256=HASH_B,
                normalization_ids=("norm-1", "norm-1"),
            )

    def test_manifest_rejects_non_git_commit_reference(self):
        with self.assertRaises(RuntimeContractError):
            RunManifest(
                run_id="run-1",
                case_id="case-1",
                profile_id="research.claim_source_review",
                profile_version="0.1",
                ruleset_version="rules/1",
                as_of=T0,
                software_commit_sha="not-a-sha",
                created_at=T0,
                inputs=(),
            )


if __name__ == "__main__":
    unittest.main()

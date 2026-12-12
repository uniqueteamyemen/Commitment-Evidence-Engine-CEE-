# Phase A — Layered artifact intake implementation

**Status: OPEN — NOT CLOSED.**

The product file-intake slice is merged into main, but Phase A remains open until the implementation and evidence below pass on the current pull request.

## Product boundaries

| Layer | Responsibility | Product path |
|---|---|---|
| Storage adapter | Atomic local filesystem operations and path containment | src/cee/storage/ |
| Artifact store | Captured-byte metadata verification on write and complete verification before returning a stream | src/cee/artifacts/store.py |
| Artifact repository | Tenant/case-scoped MySQL queries and transactions for artifacts, inputs, and links | src/cee/artifacts/repository.py |
| Artifact intake service | Upload bounds, digest capture, content-addressed key generation, deduplication, idempotency, storage/persistence coordination | src/cee/artifacts/service.py |
| HTTP API | Authentication context, request parsing, status mapping, and response streaming | src/cee/api/app.py |

The public API paths remain unchanged. The API delegates artifact operations to the intake service rather than performing artifact SQL queries or storage orchestration itself.

## Content addressing and interruption recovery

The artifact key is derived from the trusted tenant namespace, case namespace, and captured SHA-256 digest. The original filename is metadata only and never participates in a storage path.

This produces a deterministic object key for a given byte sequence within the tenant/case scope. If a process exits after the physical byte write but before the MySQL transaction commits, an identical retry addresses the same object. The store verifies the object, and the service can complete the missing relational transaction without creating another blob.

A filesystem write and a MySQL transaction are not one distributed atomic transaction. An interruption can leave a content-addressed object without an artifact row. The retry path is recoverable and covered by an integration test; a background orphan garbage collector/reconciliation worker is not part of this increment.

## Integrity contract

- Upload computes SHA-256 and byte length from the incoming bytes.
- ArtifactStore.put verifies the stored object against both values before the repository persists its metadata.
- Retrieval opens one stream, checks the complete byte length and SHA-256, rewinds that same stream, and only then allows the API to send response bytes.
- An integrity mismatch closes the stream and fails the download.

SHA-256 here proves byte equality with the captured digest. It does not prove author identity, pre-capture authenticity, or semantic equivalence.

## Test evidence added

- tests/artifacts/test_store.py calls the product store directly for verified writes, verified reads, and corruption rejection.
- tests/integration/test_artifact_layers_mysql.py calls the product service, repository, and store directly against the MySQL integration database. It covers tenant/case scoping, one-artifact deduplication, submission history, idempotency replay/conflict, storage-write failure, and recovery after a relational commit failure.
- tests/integration/test_file_intake_process_restart.py launches separate Uvicorn OS processes using the same MySQL database and persistent artifact root. It verifies upload, process termination, fresh-process retrieval, exact bytes, size, and SHA-256. A second scenario terminates a child process after the blob write and before metadata persistence, then verifies that a fresh API process can retry and recover the same content-addressed object.
- Existing tests/integration/test_file_intake_api.py remains unchanged and continues to cover the public API and MySQL boundary: API upload, exact download, deduplication, idempotency, cross-tenant isolation, size limits, and corruption rejection.
- Existing tests/test_storage.py remains unchanged.

The GitHub Actions MySQL workflow runs direct artifact-store tests and the complete MySQL integration suite, including the process restart tests, then runs migration parity checks.

## Closure rule

Do not mark Phase A complete based on the merge of PR #7, the existence of these tests, or a workflow run from an older commit. Close the phase only after all required tests have passed on the exact corrective PR head SHA and the five product acceptance conditions in AGENTS.md have been assessed against the resulting implementation.

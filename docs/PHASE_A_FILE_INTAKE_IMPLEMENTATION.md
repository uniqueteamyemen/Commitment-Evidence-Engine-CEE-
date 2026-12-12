# Phase A — File Intake Product Implementation

**Status:** CLOSED on 2026-12-12 by explicit user authorization. PR #9 implementation and PR #11 storage-write-failure proof are merged into `main`; exact post-merge Kernel, MySQL/API, and Frontend workflows passed. The accepted scope and known boundaries are recorded below.

## Product architecture

The file-intake slice is split into explicit product boundaries:

- `src/cee/api/app.py` — FastAPI transport, trusted request context, HTTP status mapping, and response serialization.
- `src/cee/artifacts/store.py` — byte-level storage operations, write verification, read verification, and object enumeration.
- `src/cee/artifacts/repository.py` — tenant- and case-scoped MySQL queries and transactions for cases, inputs, links, and artifact metadata.
- `src/cee/services/artifact_intake.py` — application service coordinating digest calculation, idempotency, case-scoped deduplication, storage writes, database commits, verified retrieval, and orphan reconciliation.
- `src/cee/storage/local.py` — local filesystem adapter. It writes through a temporary file, flushes and fsyncs the file, atomically replaces the destination, then fsyncs the parent directory.

The API retains its existing routes and response fields. Tenant identity continues to come only from the server-side `RequestContext`; the client cannot select a tenant in the request body or query string.

## File intake and integrity

The service streams the request body into a bounded spooled buffer, calculates SHA-256 and byte length, and checks the idempotency key or same-case digest before saving a new object. Duplicate submissions retain separate input rows but link to the existing artifact row.

For a new artifact:

1. The store writes bytes under a server-generated tenant/case/artifact key.
2. The store opens the resulting object and checks its byte length and SHA-256 against the captured values.
3. The repository commits the artifact metadata, input row, and input/artifact link in one MySQL transaction.
4. The API returns the receipt only after the service has completed.

For retrieval, the store verifies the opened object against MySQL metadata before the API begins sending response bytes. The same opened stream is rewound and then streamed to the client.

A SHA-256 digest proves byte-level equality against the captured bytes. It does not prove who authored the file, whether a paper/web source was altered before capture, or whether two files are semantically equivalent.

## Failure handling and orphan recovery

If a storage write or database operation fails while the process is alive, the service removes the new storage object unless a database re-check proves that the commit actually succeeded. The MySQL integration suite also injects a real connection termination after the artifact/input/link INSERTs have been flushed and immediately before COMMIT; it verifies that MySQL rolls back the metadata transaction and that the service removes the already-written object.

A process can terminate after the filesystem write but before the MySQL commit. No filesystem/MySQL distributed transaction is claimed. On application startup, the service enumerates objects under the configured artifact root and removes only unreferenced objects older than the configured grace period (default: 300 seconds). The grace period prevents startup reconciliation from deleting an upload that another live process is still writing. This is eventual orphan cleanup, not a claim of cross-system atomicity.

The reconciliation path requires the configured storage adapter to enumerate objects. The current local adapter implements this contract. A future remote adapter must provide equivalent listing semantics before it can use startup reconciliation.

## Acceptance verification

The retained MySQL/API integration suite continues to exercise:

- case creation and tenant-scoped listing;
- upload, artifact metadata, and exact-byte download;
- same-case duplicate submission with separate input history and one artifact row;
- idempotency replay and conflict on different bytes;
- cross-tenant 404 behavior;
- upload size rejection before database/storage writes;
- refusal to deliver bytes after stored content is corrupted.

New direct product-layer integration tests call the repository, service, and store independently and cover tenant scoping, duplicate reuse, idempotency, storage integrity, Python-level compensation, a real MySQL connection loss immediately before COMMIT, and stale orphan reconciliation.

A separate process-restart integration test starts a real Uvicorn API process, uploads a file, terminates that process, starts a fresh Uvicorn process with the same MySQL database and artifact root, and checks the recovered metadata, exact bytes, length, and SHA-256.

## CI verification record

The following exact-head and post-merge runs supersede the earlier test counts (97 Kernel tests and 12 MySQL integration tests) recorded in the merge commit message. Git commit messages are immutable historical metadata; the authoritative verification counts are the workflow logs below.

### Before merge — PR #9 head

- Commit: `fd1fbd10d1ccbe61d9b22e8c47b46bb9093cdb50`.
- Kernel workflow `48916695628`: **100 tests passed**.
- MySQL workflow `48916695655`: **19 integration tests passed**, including real MySQL connection termination before COMMIT, real API process restart, and hard-process-exit orphan recovery. Alembic parity and revision checks passed.

### After merge — main

- Merge commit: `d544ef68eb77ce8e8b59ff1a0ded0538c9d2e80f`.
- Kernel workflow `48919319835`: **100 tests passed**.
- MySQL workflow `48919319988`: **19 integration tests passed**; the real commit-disconnect, process-restart, and hard-process-exit recovery tests all passed. Alembic parity and revision checks passed.
- Frontend workflow `48919319850`: production build passed.

These interim results documented the product slice before PR #11. The subsequent storage-write-failure test and explicit closure decision are recorded below; the results do not establish production authentication or an atomic transaction across MySQL and the filesystem.

## Final storage-write-failure acceptance proof — PR #11

PR: [#11](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/pull/11)

The additional integration test `test_storage_write_failure_leaves_no_object_or_database_metadata` injects an `OSError` through the configured storage adapter while exercising the real `ArtifactIntakeService` and MySQL repository. It verifies all three negative postconditions:

- no stored object remains;
- no artifact metadata row exists for the captured digest;
- no input/idempotency row exists for the failed submission.

### Exact code-commit CI evidence

- PR code commit: `a66292f8902d3fa62551646988baacf56c690e50`.
- Kernel workflow [48922484423](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/48922484423): success; **100 unit tests passed**, compilation and preserved archive checks passed.
- MySQL/API workflow [48922484371](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/48922484371): success; **20 integration tests passed**, including the new storage-write-failure test, the real MySQL pre-COMMIT disconnect, process restart, and hard-process-exit recovery. Alembic model/migration parity and revision checks passed.
- Frontend was not changed in PR #11. The latest main frontend build before this PR passed in run `48921195193` on main commit `1ec3a534844c71d5a49e7a3e201156a5c4cffa5d`.

The initial storage-write-failure evidence above is tied to the PR code commit. The follow-up documentation verification checkpoint `c265eda4b574c7b12df049f18f23f43369fb5a12` also passed on its exact head: Kernel workflow `48922661932` passed 100 unit tests, and MySQL/API workflow `48922661956` passed 20 integration tests with Alembic parity/revision checks. Any subsequent commit must be rechecked on its exact head before the acceptance record is treated as current.

### Remaining explicit boundaries

This acceptance evidence is for the local-file-system, same-host development slice. It does not prove production authentication or tenant membership, remote/multi-host object storage, recovery after host/volume loss, backup/restore, or a distributed atomic transaction across MySQL and the filesystem. Orphan cleanup remains grace-period-based and eventual, with no per-object in-flight lease.

**Phase A closure record — 2026-12-12:** the user explicitly authorized closure after PR #11 was merged and the post-merge Kernel, MySQL/API, and Frontend workflows passed. Closure applies to the local same-host file-intake slice and its documented acceptance boundaries; it does not assert production authentication, remote/multi-host storage, host-loss resilience, backups/restore, or distributed atomicity.

### Post-merge verification and closure

- Main merge commit: `789c67db9015a2bb1dc28a511c1ce310e024c03c`.
- MySQL/API run [48924527469](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/48924527469): success; 20 integration tests, including storage-write failure, hard-process-exit recovery, and Alembic parity.
- Kernel run [48924527540](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/48924527540): success; 100 tests.
- Frontend run [48924527470](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/48924527470): success; production build.
- Phase A was explicitly closed by the user on 2026-12-12.

## Local development

Install the backend dependencies and migrate the database:

```bash
python -m pip install -e ".[backend]"
alembic upgrade head
```

Configure the local development app:

```bash
export CEE_ENVIRONMENT=development
export CEE_DATABASE_URL='mysql+pymysql://user:password@127.0.0.1:3306/cee'
export CEE_DEV_TENANT_ID='local-tenant'
export CEE_DEV_ACTOR_ID='local-developer'
export CEE_ARTIFACT_ROOT='.cee-data/artifacts'
export CEE_ORPHAN_GRACE_PERIOD_SECONDS='300'
uvicorn cee.api.app:create_app_from_env --factory --reload
```

The development factory is not a production identity provider. Production must inject verified authentication and tenant-membership context into `create_app`.

## Known boundaries

- No production authentication/session or tenant-membership service is included.
- The current adapter is local filesystem storage; no object-storage vendor has been selected.
- Cleanup of interrupted uploads is eventual and grace-period-based; no distributed transaction spans MySQL and the filesystem.
- Multi-file intake, URL/Sitemap acquisition, extraction, and worker processing remain later platform work.

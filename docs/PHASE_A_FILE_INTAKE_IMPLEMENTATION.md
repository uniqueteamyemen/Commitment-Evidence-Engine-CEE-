# Phase A — File Intake Product Implementation

**Status:** implementation correction merged into `main` at `d544ef68eb77ce8e8b59ff1a0ded0538c9d2e80f`; Phase A remains OPEN / NOT CLOSED pending the explicit acceptance review.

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

These results verify the listed behaviors on the recorded commits. They do not close Phase A, establish production authentication, or claim an atomic transaction across MySQL and the filesystem. The execution-report checklist remains manually controlled and unchanged.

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

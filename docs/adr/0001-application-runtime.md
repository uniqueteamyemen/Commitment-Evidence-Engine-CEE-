# ADR 0001 — CEE Application Runtime

- **Status:** Accepted for the first integrated platform implementation.
- **Date:** 2026-12-12
- **Scope:** Application runtime, persistence, background execution, and web client.
- **Supersedes:** None.

## Context

CEE already has a Python deterministic kernel and shared profile contracts. The platform must acquire files and web sources, extract and preserve evidence, run long-lived jobs, persist traceable results, and expose one coherent user workflow. The deterministic kernel must remain independently testable and free of application infrastructure.

The first implementation should minimize operational components while preserving clear boundaries and a path to scale. Premature microservices and a separate queue broker would increase deployment and failure modes before actual workload measurements exist.

## Decisions

### 1. Deployment shape

Use a **modular monolith** with independently runnable API and worker processes from the same backend package. Keep the browser client as a separate frontend build. The API and worker share application/domain code, schemas, and database contracts; they do not create separate copies of the CEE kernel.

### 2. Backend

Use **Python 3.11+ and FastAPI** for the application API. Keep the existing CEE kernel as the only implementation of its deterministic rules. API request/response objects are transport contracts; they do not replace or weaken the immutable domain records.

### 3. Persistence

Use **MySQL with InnoDB transactions** for tenant-scoped case metadata, inputs, source observations, job state, evidence metadata, review events, run manifests, and result metadata. Use **SQLAlchemy 2.x** for the persistence adapter and **Alembic** for versioned schema migrations.

All tenant-owned rows carry an explicit tenant boundary. Access must be enforced in the application service and tested at the API/data-access boundary; a client-supplied tenant ID is never treated as authorization.

### 4. Artifact storage

Define a provider-neutral artifact storage interface. Use a local filesystem adapter for development and tests. Production object storage must be selected through configuration behind the same interface; the first implementation does not hard-code a paid storage vendor.

Original uploads and acquired web snapshots are immutable. Derived extraction artifacts are stored separately and linked to their parent artifact. Metadata and artifact bytes must not be conflated.

### 5. Background jobs

Start with a **database-backed durable job queue** and a separately runnable worker. Job claims must be atomic, leased, idempotent, and recoverable after worker termination. Use bounded retries with stable failure codes and preserve completed stage artifacts.

Do not add Redis, Celery, RabbitMQ, or a second job platform to the initial runtime. Reconsider a broker only if measured concurrency, queue latency, or throughput proves the database-backed worker insufficient.

### 6. Frontend

Use **React 19, TypeScript, Vite, and Tailwind CSS** for the web application. Consume the versioned API contract rather than accessing persistence or profile evaluators directly. Generate or validate client types from the API schema once the API surface is implemented.

### 7. Test strategy

Keep the existing standard-library kernel regression suite intact. Add unit tests for application contracts and state machines; add integration tests for the actual MySQL, artifact storage, worker, and API boundaries as those adapters land. Browser end-to-end and load tests become required before the complete-system gate.

### 8. Deployment

Provide a Docker-based local development environment with one documented startup path. The initial deployment target is a single-host environment with persistent database and artifact volumes. Kubernetes and multi-region deployment are explicitly out of scope until measured operational requirements justify them.

## Consequences

- The kernel remains pure and reusable without FastAPI, MySQL, or worker dependencies.
- The first operational system can run with a small number of components.
- MySQL is the durable source of truth for job and case state; worker execution is recoverable through leases and persisted stage outcomes.
- Artifact storage can move from local development storage to an S3-compatible backend without changing application contracts.
- The web client depends only on the API and is not allowed to bypass review, authorization, or provenance rules.
- If the database-backed queue becomes a measured bottleneck, its adapter can be replaced without changing the case/job contracts.

## Rejected alternatives

- **Microservices from day one:** rejected due to avoidable deployment and consistency complexity.
- **Redis/broker-backed jobs in the first increment:** deferred until workload evidence justifies another stateful service.
- **A TypeScript reimplementation of the judge:** rejected because it would create two decision engines.
- **Direct browser-to-database or browser-to-object-store authority:** rejected because it bypasses server-side authorization and audit controls.

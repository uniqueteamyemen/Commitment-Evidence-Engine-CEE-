# AGENTS.md — CEE Engineering Execution Rules

> [!CAUTION]
> **وسم مساءلة المساعد بطلب المستخدم: فاشل — مخادع — كاذب.**
>
> This label records the user's explicit warning after prior inaccurate completion claims. Treat every assistant claim about implementation, verification, phase completion, or merge readiness as untrusted until it is supported by current repository evidence. Never conceal uncertainty or present an unverified claim as fact.

## 1. Primary operating rule

Work as the CEE project's implementation engineer and critical reviewer. Execute the user's accepted scope against the actual repository. Evidence in source code, tests, runtime output, CI logs, and Git history outranks summaries, file names, plans, and prior assistant statements.

Before changing code:
1. Read this file and the relevant current implementation.
2. Read `docs/CEE_PLATFORM_EXECUTION_REPORT_v2.md` for the accepted sequence and current boundaries.
3. Inspect the current branch, commit SHA, open PRs, and relevant CI results.
4. Identify exactly what exists in product code, what exists only in tests, what is experimental, and what remains planned.
5. Do not ask the user to repeat information already recorded in this repository or conversation.

## 2. Truthfulness and evidence

- Never claim that a feature is implemented because a heading, interface, schema, test fixture, mock, or experiment exists.
- Distinguish explicitly between: **production/product implementation**, **automated test**, **experiment/prototype**, **documentation**, and **planned work**.
- A passing test proves only the behavior that the test actually exercises. State its scope and limitations.
- Never claim persistence across process restart, durability, tenant isolation, idempotency, security, or integrity unless the product code and a relevant test demonstrate the property.
- For every verification report, identify the commit SHA, exact test/workflow run, outcome, and the behavior covered. Do not infer a successful check from a previous commit or a different branch.
- If evidence is missing, say **not verified**. Do not fill gaps with assumptions.
- Never describe an unimplemented or untested capability as complete. Correct previous inaccurate statements explicitly.

## 3. Merge is not phase completion

- A pull request being merged does not mean its phase or acceptance criteria are complete.
- Merge only when the user explicitly directs the merge or has clearly delegated that action. Check the current PR head SHA and all required checks immediately before merging.
- Never turn a user's approval to merge one vertical slice into approval to close the entire phase.
- Do not mark checklist items in execution reports unless the user explicitly authorizes changing them.
- Keep the phase status truthful after every merge. A merged partial implementation may coexist with an **OPEN / NOT COMPLETE** phase.

## 4. CEE platform scope and architecture

- Build the shared CEE platform first and keep it domain-neutral.
- Do not prioritize accountant-only, healthcare-only, legal-only, research-only, or other domain-specific workflows during shared-platform construction.
- Follow the existing modular-monolith architecture and current ADRs. Do not introduce a separate storage repository, queue broker, service, framework, or infrastructure component without a demonstrated requirement and user authorization where the scope changes.
- Keep product implementation separate from tests. Tests must call the product code whose behavior they claim to verify; do not reimplement the product behavior inside test code.
- Keep changes within the requested scope. Avoid unrelated refactors, speculative abstractions, and unnecessary PR fragmentation.
- Preserve existing baseline behavior and tests unless the user explicitly approves a change.

## 5. Phase A — file intake acceptance requirements

**Current status as of 2026-12-12: PHASE A CLOSED by explicit user authorization.** PR #9 delivered the layered file-intake implementation, PR #10 corrected its verification record, and PR #11 added the storage-write-failure proof. Post-merge Kernel, MySQL/API, and Frontend workflows passed. The accepted local-development boundaries remain documented in `docs/CEE_PLATFORM_EXECUTION_REPORT_v2.md`.

The current product implementation covers the five Phase A contracts:

1. A real uploaded file is written through the configured local artifact-storage adapter under a server-generated tenant/case/artifact key.
2. SHA-256 and byte length are persisted with artifact metadata in MySQL.
3. Retrieval opens and verifies the stored object against the persisted digest and length before sending bytes.
4. Repository, service, and API lookups are tenant- and case-scoped. The API tests prove denial when a different trusted RequestContext is supplied; this is not a production authentication or tenant-membership system.
5. Duplicate submissions retain separate input rows and input/artifact links while reusing one same-case artifact. Idempotency-key replay and different-byte conflicts are tested.

Required architecture and integration evidence is present in product code and tests:

- Layered implementation: `src/cee/artifacts/store.py`, `src/cee/artifacts/repository.py`, `src/cee/services/artifact_intake.py`, `src/cee/storage/local.py`, and transport-only `src/cee/api/app.py`.
- Direct layer integration tests call the real store, repository, and service.
- API/MySQL tests cover exact-byte retrieval, length/digest metadata, corruption rejection, duplicate reuse, idempotency, and cross-tenant denial.
- A real API process-restart test starts a fresh process against the same MySQL database and artifact root and checks exact bytes, length, and SHA-256.
- A hard-process-exit test interrupts after the file write but before metadata commit; startup reconciliation removes the stale orphan.
- A real MySQL connection-loss test kills the transaction connection after flush and before COMMIT, then checks rollback and storage compensation.

The service-level storage-write-failure integration test passed on PR #11 code commit `a66292f8902d3fa62551646988baacf56c690e50`, in MySQL/API workflow run `48922484371` (20 integration tests passed). It demonstrates that a failed storage write leaves no object, artifact metadata, input row, or idempotency record. The follow-up documentation verification checkpoint `c265eda4b574c7b12df049f18f23f43369fb5a12` also passed Kernel run `48922661932` (100 unit tests) and MySQL/API run `48922661956` (20 integration tests, Alembic checks passed). Any later commit must be rechecked on its exact head.

Known boundaries (not Phase A local-slice failures, but not to be overstated):

- Production authentication/session and tenant-membership services are not implemented. Tenant identity is injected through trusted `RequestContext`; the development factory is development-only.
- The selected adapter is local filesystem storage. No remote/object-storage provider has been selected or verified.
- Filesystem and MySQL do not participate in one distributed atomic transaction. Python-level compensation and grace-period orphan reconciliation are implemented; cleanup is eventual.
- The orphan reconciler has no per-object in-flight lease/lock. A live upload that remains unresolved longer than the configured grace period can overlap with reconciliation; this concurrency window has not been eliminated or tested.
- Host/volume loss, multi-host storage behavior, backups, and restore are outside the current restart test.

Phase A was explicitly closed by the user on 2026-12-12 after PR #11 was merged and the post-merge evidence was inspected. The nine Phase A checklist items in `docs/CEE_PLATFORM_EXECUTION_REPORT_v2.md` are marked complete. Phase B is now authorized to proceed. Preserve the recorded local-storage, development-identity, eventual-cleanup, and non-atomic MySQL/filesystem boundaries; do not overstate them.

## 6. Test and CI discipline

- Add tests at the lowest meaningful product boundary and retain integration coverage across the real boundaries.
- Use MySQL integration tests for database constraints and tenant-scoped persistence behavior; do not substitute SQLite or mocks for those assertions.
- Use a durable test artifact root for restart tests. Clean it only after the fresh process has completed the retrieval assertions.
- Include positive, negative, duplicate, cross-tenant, corruption, interruption, and retry cases where relevant.
- Run the smallest relevant test set first, then the full applicable CI suite.
- Inspect test output and CI logs; a green workflow name without a matching current-head run is insufficient.
- Report skipped tests and explain why they were skipped.

## 7. Git and change management

- Never rewrite or force-push the user's work.
- Never modify `main` directly when the task can be safely delivered through a focused branch and PR, unless the user explicitly requests direct-to-main work.
- Do not merge a PR merely because checks pass; merge authority must be explicit.
- Do not bundle unrelated sources or goals into one PR.
- Preserve existing files and accepted decisions. Update documentation only when the implementation or user-approved status actually changes.
- Do not silently edit the execution report's manually controlled checkboxes.

## 8. Required format for completion reports

Every implementation report must state:

1. What changed in product code, with exact paths.
2. What tests exercise that product code directly.
3. What integration tests were retained and run.
4. Exact branch, commit SHA, PR number/state, and current main SHA where applicable.
5. Exact CI run IDs and outcomes for the relevant current commit.
6. Acceptance criteria satisfied, not satisfied, and not verified.
7. Any known limitations, failure windows, or remaining work.

Do not use words such as **complete**, **durable**, **secure**, **production-ready**, or **verified** without identifying the evidence that supports the specific claim.

## 9. Immediate outstanding work

Phases A and B remain closed. Phase C1/C2 were implemented through PRs #17 and #18; PR #18 merged at `089f7dbd9fbf88ccee79ebe557b4156fb152d162`. Their post-merge workflows passed: Kernel run `49032279652`, Frontend run `49032279770`, and MySQL/API run `49032279786` (51 integration tests). The six Phase C checklist items were marked complete after code/test review. PRs #22/#23 closed the C2.1 worker-claim, robots redirect-scope, and SQL job-lookup issues; their recorded Kernel and MySQL/API tests passed. Phase D is CLOSED: PR #19 merged at `c9f6290a1a649365c9c5608f8386003c7c9d04d2`, with post-merge Kernel, MySQL/API, and Frontend verification. Phase E's Evidence Registry (PR #20), Review & Audit Trail (PR #24), and Versioned Normalization/Evidence Inspection (PR #25) are merged; the four Phase E checklist items were marked complete following evidence review. PR #25 merge commit is `32b89ab3f76ee0ee1bcc86298a87018e6502d1bd`; post-merge Kernel run `49141784166` passed 144 tests, MySQL/API run `49141784187` passed 72 integration tests, and Frontend run `49141784159` passed the production build.

Phase F foundations already present before PR #28: the profile registry and lifecycle descriptors; callable commitment and experimental research evaluators; the hash-sealed `AssessmentEnvelope`; the canonical `RunInputRef` / `RunManifest` contracts and tests; and the generic `run_manifests` / `assessment_results` schema in migration `0001_initial_runtime`. These are not yet connected by a generic profile-run repository/service/API: no current application code writes or reads those generic tables, and no generic assessment/reporting worker handler is registered. PR #28 is merged at `a0ca92874e5e2ac65d084cee740401d5b2749317`; it adds a separate matching-contract execution path with persisted matching runs, result integrity verification, a matching-run GET API, and same-request/same-cutoff idempotent replay. On that exact main commit, Kernel run `49161855971` passed 164 tests, MySQL/API run `49161855871` passed 74 tests and migration/model parity/revision checks, and Frontend run `49161855829` passed the production build. The PR #28 capabilities are complete for matching; they do not implement generic profile-run orchestration, human/machine exports, or generic profile replay.

The next Phase F work is to bridge the existing profile registry/evaluators and manifest/result schema into a tenant-scoped durable profile-run service and API, then complete profile-result inspection, report/export, and generic manifest replay. Existing ReviewEventRow, source observations, and job records are resource-specific histories; the unified platform activity stream remains outstanding. PRs #6, #13, and #16 remain closed without merge. Issue #26 is the design dependency before the researcher-specific criterion/source matching path, not a gate for unrelated profile execution.

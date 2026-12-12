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

**Current status as of 2026-12-12: OPEN — NOT CLOSED.** PR #7 is merged at `adeb0ea4c3343505d47765f7c073a624229137c1`, but that merge is not evidence that Phase A is complete.

Phase A may be declared complete only after all five product contracts below are implemented and verified against production code:

1. A real uploaded file is written to the configured persistent artifact store.
2. Its SHA-256 fingerprint and byte length are persisted with the artifact metadata.
3. Retrieval returns exactly the originally stored bytes; the retrieved length and digest are checked against the stored metadata before delivery.
4. A different tenant cannot retrieve or link to that tenant's artifact through the product API and service boundaries.
5. Duplicate submissions are handled deterministically: submission/input history is retained while identical bytes reuse one artifact rather than being stored and counted repeatedly within the defined deduplication scope.

The following are also mandatory Phase A closure evidence, not optional follow-up assumptions:

- **Restart durability test:** upload a file, stop the application process, start a fresh process using the same MySQL database and the same persistent artifact root, retrieve the artifact, and prove byte-for-byte equality plus matching length and SHA-256. A temporary directory deleted by test teardown is not a restart-durability proof.
- **Layered product implementation:** storage/store, repository, and service responsibilities must be independently testable product code. The API is the transport boundary, not the place where all persistence and workflow orchestration logic is embedded. Implement the agreed artifact layer under `src/cee/artifacts/store.py` and `src/cee/artifacts/repository.py`, with a focused service layer coordinating the operations; keep naming consistent with the actual repository structure and explain any necessary deviation before implementing it.
- **Direct layer tests:** tests must call the actual store, repository, and service implementation. Retain the existing API and MySQL integration tests; do not replace them with unit-only tests.
- **Failure and recovery behavior:** verify cleanup/consistency for storage-write failure, database-commit failure, and process interruption between file write and metadata commit. Do not claim atomicity across filesystem and MySQL unless the implementation actually provides it.

The existing PR #6 remains an experiment/proof. Do not rewrite it or treat its passing result as product implementation. PR #7 is the product implementation path, but it does not by itself satisfy the restart and layered-architecture closure requirements above.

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

The first implementation task after this instruction file is to complete the missing Phase A layered implementation and restart-durability proof described in Section 5. Do not start Phase B until the Phase A closure evidence has actually been produced, unless the user explicitly changes the sequence.

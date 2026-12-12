# CEE Platform Execution Report v2

**Updated:** 2026-12-12  
**Repository:** uniqueteamyemen/Commitment-Evidence-Engine-CEE-  
**Verified starting commit:** 13e073d29c91d0a01d36c2f1bacbbe67b8ca5b3f  
**Purpose:** One accurate status report, an updated implementation order, and a manually controlled execution checklist.

## 1. How this report is used

This is the active working report for platform implementation. It replaces the execution order in END_TO_END_PLATFORM_BUILD_BLUEPRINT_v1.md. The older blueprint remains a feature and architecture reference; it is not an approval framework and its phase gates do not stop implementation.

The platform is to be built end-to-end before domain campaigns. During platform construction:

- No governance review layer, agent permission framework, AGENTS.md restrictions, council approval mechanism, or experiment-policy gate is to be introduced as a condition for continuing implementation.
- Those governance and agent-control items are scheduled **after the platform works end-to-end and before broad domain testing and automated experiments**.
- Ordinary engineering work such as input validation, data integrity, authentication, secure storage, URL-fetch protection, and operational reliability remains part of building a usable platform. These are product capabilities, not additional approval gates.
- The build is platform-first and domain-neutral. No accountant-only, hospital-only, legal-only, or researcher-only workflow takes implementation priority during the shared-platform phase.

### Checklist ownership

Every task box in this report is intentionally empty. The user may mark an item directly. The assistant may change an item from [ ] to [x] only after receiving the user's explicit permission. A code change, passing CI run, or inferred completion does not silently change a box.

## 2. Verified repository baseline

The following facts were checked against the repository and GitHub Actions at the starting commit above.

| Item | Verified state |
|---|---|
| Pull requests | PRs #1–#5 merged; no open PRs |
| Main commit | 13e073d29c91d0a01d36c2f1bacbbe67b8ca5b3f |
| Kernel workflow | Run 48898542843 — success |
| MySQL workflow | Run 48898542831 — success |
| Unit tests | 94 passed: 39 judge + 10 schema + 29 profile + 16 runtime-contract tests |
| MySQL integration tests | 7 passed |
| Database used by CI | Temporary MySQL 8.4 service in GitHub Actions; not a deployed production database |

### What the test counts do and do not prove

The 94 tests verify the current Python kernel, schema, profile behavior, and runtime data contracts. They do not mean that 94 platform features have been completed.

The seven MySQL tests verify migration creation and database-level constraints: tenant/case linkage, UTC timestamp round-trip, input idempotency, duplicate artifact digest handling, and references between evidence, artifacts, sources, manifests, and results. They do **not** exercise a running API, repository/service layer, file upload, file retrieval, or a worker processing a real job.

No production database or deployed CEE application has been provisioned.

## 3. Corrections to earlier descriptions

### 3.1 Source archive gate and PR #3

PR #3 did not restore a blanket directory-equality rule. It changed the check so that:

1. The two preserved v0.1 archives still have fixed SHA-256 checks.
2. Every file found inside the extracted baseline under src, tests, and examples must still exist in the live repository.
3. Each such file must remain byte-for-byte identical to its archived version.
4. New platform files may be added; they are not required to exist in the historical archives.

This is a relaxation of the old whole-directory comparison while preserving the archived baseline. Calling it a general "core protection repair" is imprecise.

The current workflow verifies the baseline dynamically but did not print a readable per-file inventory. The workflow is being updated with this report to publish the effective protected-file paths and their SHA-256 values in the Actions summary and job log. That gives reviewers the actual list from the extracted archives instead of an assumed or manually reconstructed list.

### 3.2 Multi-tenancy

The current persistence schema contains 11 relational tables, including tenants, cases, inputs, jobs, artifacts, source observations, evidence, review events, run manifests, and assessment results. Tenant identifiers and composite foreign keys are already present. The database integration suite includes a cross-tenant case/input linkage test. ADR 0001 records tenant-scoped persistence as part of the initial platform architecture.

That is a database foundation, not a completed multi-tenant product. There is not yet a running identity/session system, tenant membership service, API authorization layer, or complete tenant context propagation through real requests and workers. The report therefore describes multi-tenancy as **partially represented in the schema**, not as a finished capability.

The existing schema is retained for now. Completing user identity and access flows is normal platform work; it is not a prerequisite for the first local single-file storage proof.

### 3.3 Archive and database language

The accurate description is "MySQL schema and migration integration tests passed", not "the full database application has been tested". Likewise, PR #3 is described as a baseline-check adjustment, not as a functional kernel repair.

## 4. What exists now

| Area | Current implementation |
|---|---|
| Deterministic kernel | Implemented; the judge is a pure Python evaluation path |
| Commitment profile | Executable; existing behavior remains the regression baseline |
| Research profile | Experimental lexical and numeric-anchor matching; not semantic entailment or a full research audit |
| Shared profile envelope | Implemented for current profile adapters |
| Runtime contracts | Case, input, job, and run-manifest contracts exist |
| Persistence | SQLAlchemy models, Alembic migration, database factory, and MySQL CI exist |
| Persistence tables | 11 tables are defined in the current schema |
| File storage | No storage adapter is implemented |
| File upload/download | No working upload or retrieval API exists |
| Application services | No complete case/input/artifact CRUD service layer exists |
| API | No running FastAPI application surface is implemented |
| Worker | Job schema/contracts exist; no durable worker process is implemented |
| Acquisition | Input contracts exist; URL acquisition and Sitemap discovery/crawling are not implemented |
| Extraction | PDF, DOCX, XLSX, CSV, HTML, TXT, JSON extraction adapters are not implemented |
| Evidence workflow | No complete extraction-to-evidence registration and review service exists |
| Profile execution | Registry/envelope foundation exists; no full durable case-to-run orchestrator exists |
| Audit history | Review-event and run-manifest tables exist; a general platform activity/audit service does not |
| Frontend | No integrated React application exists |
| Operations | No production deployment or complete operational environment exists |

### Existing database tables

The current migration defines: tenants, cases, case_inputs, pipeline_jobs, artifacts, input_artifacts, source_observations, evidence_records, review_events, run_manifests, and assessment_results.

The presence of these tables should not be confused with completed service behavior. For example, a pipeline_jobs table is not a running worker, and an artifacts table is not a file storage adapter.

## 5. Commitment truth-table test traceability

The v0.1 judgment truth table has **13 ordered decision rows** and **12 distinct primary-status values**. INSUFFICIENT appears twice: once for missing or inadmissible required inputs, and again as the final fallback when the necessary timing or execution state cannot be determined.

The table below maps each priority row to current test methods. "Gap" means there is no direct positive test for that row in the current judge suite; it does not mean that the existing behavior has been changed.

| Priority | Truth-table outcome | Existing direct test evidence | Coverage observation |
|---:|---|---|---|
| 1 | DISPUTED | test_conflicting_duplicate_execution_key_is_disputed; test_source_evidence_dispute_blocks_judgment; test_unlinked_successor_c0_is_disputed | Directly exercised |
| 2 | INSUFFICIENT — missing or unverified required input | test_missing_due_date_is_insufficient_when_no_execution_proof; test_source_evidence_recorded_after_freeze_invalidates_c0; test_unverified_commitment_cannot_be_judged_as_fulfilled | Directly exercised |
| 3 | FULFILLED | test_full_completion_before_due_is_fulfilled; test_completion_before_withdrawal_remains_fulfilled; test_fulfillment_before_successor_remains_fulfilled | Directly exercised |
| 4 | WITHDRAWN | test_withdrawal_before_later_execution_closes_obligation; test_post_withdrawal_execution_and_its_reversal_do_not_reopen_obligation | Directly exercised |
| 5 | SUPERSEDED | test_supersession_requires_a_visible_verified_successor_c0; test_visible_successor_uses_approval_valid_time_without_lookahead | Directly exercised |
| 6 | SUSPENDED | test_suspension_then_resume; test_resume_only_closes_matching_suspension | Directly exercised |
| 7 | PARTIALLY_FULFILLED | test_partial_execution_and_blocker_remain_separate; test_duplicate_execution_event_is_idempotent | Directly exercised |
| 8 | BLOCKED | test_verified_active_blocker_without_progress_is_blocked | Directly exercised; negative causal-link cases also exist |
| 9 | IN_PROGRESS | test_out_of_scope_execution_start_does_not_make_commitment_in_progress | Negative boundary only; no direct positive IN_PROGRESS test found |
| 10 | NOT_DUE | test_full_completion_before_due_is_fulfilled checks timing_state=not_due, not primary_status=NOT_DUE | No direct primary-status test found |
| 11 | OPEN | test_deadline_instant_is_open_and_strictly_after_is_overdue | Directly exercised |
| 12 | OVERDUE_UNVERIFIED | test_no_execution_after_due_is_overdue_not_not_started; test_reversal_removes_original_quantity_without_erasing_history; test_rejected_execution_evidence_cannot_fulfill | Directly exercised |
| 13 | INSUFFICIENT — final unknown-state fallback | Missing-due and unverified-input tests cover other INSUFFICIENT causes | No dedicated test found for the final unknown-timing/unknown-execution fallback |

This mapping is deliberately honest: 94 total unit tests are not the same thing as full coverage of every judgment row. The current identified direct-coverage gaps are the positive IN_PROGRESS case, primary NOT_DUE, and the final INSUFFICIENT fallback. They can be filled without changing the existing judgment contract.

## 6. Revised implementation order

The main sequencing change is intentional: **prove one real file can be uploaded, stored, and retrieved before building the durable worker.** The initial file cycle is a small vertical slice across the API, storage, and database. It exposes integration problems early.

### Phase A — First real file, end to end

Start with the smallest useful path:

1. Create or retrieve a case and register one file input using the existing persistence model.
2. Implement a local filesystem artifact-storage adapter behind a small storage interface.
3. Add one upload endpoint that streams a file to storage, computes SHA-256 and byte length, and persists artifact metadata plus the input/artifact link in MySQL.
4. Add an artifact metadata endpoint and a content retrieval endpoint.
5. Retrieve the file and verify that the bytes, byte length, and SHA-256 match the uploaded file.
6. Exercise the complete path using the real MySQL integration database and a real temporary filesystem in tests.

This first vertical slice can use a simple development identity/context. A full account, role, membership, or agent-permission system is not needed to prove upload and retrieval.

**The durable worker is deliberately not part of Phase A.** The initial upload can run synchronously. The worker follows after the one-file save-and-retrieve path works.

### Phase B — Durable worker and job execution

After Phase A, implement the existing database-backed job model as a runnable worker:

- atomic job claim and lease handling;
- progress updates and stage checkpoints;
- retry and recovery after process interruption;
- idempotent stage execution;
- cancellation and clear failure outcomes.

Keep the first implementation simple and measured. Add a separate queue broker only if actual throughput or concurrency demonstrates the need.

### Phase C — Full input and source acquisition

Expand intake to the complete platform input surface:

- single and multiple file uploads;
- structured CSV, XLSX, and JSON data;
- direct URL registration and acquisition;
- Sitemap URL or domain-root registration;
- Sitemap index and nested Sitemap parsing;
- automated collection of permitted discovered pages, with per-source results and retained discovery lineage;
- clear handling of empty, unavailable, failed, partial, unsupported, and unreadable sources.

Sitemap acquisition is a core platform capability, not a special domain profile.

### Phase D — Extraction

Add format-specific extractors, each returning content with a locator back to its original source:

- PDF: page-level text and available table regions;
- DOCX: paragraphs, headings, and tables;
- XLSX: workbook, sheet, cell/range, formula/value data;
- CSV: rows, columns, encoding, and delimiter;
- HTML: page title, headings, text, tables, links, and source locator;
- TXT and JSON: stable character positions or JSON paths;
- OCR as an additional adapter where required, labeled as OCR-derived.

The extractor should preserve the distinction between no content, unreadable content, unsupported format, partial extraction, and an actual acquisition failure.

### Phase E — Evidence, lineage, and normalization

Build the common services that connect acquired material to useful evidence:

- artifact and evidence registration;
- exact source locators and parent/child derivation links;
- source lineage, including records that share an upstream source;
- duplicate handling that avoids double-counting without deleting submission history;
- normalized dates, quantities, units, currencies, identifiers, parties, and event records;
- user-facing inspection and correction/review screens.

The idea of an upstream source group is useful provenance metadata. Its effect on a domain judgment belongs to the selected profile; a universal max/sum rule should not be imposed on the shared platform.

### Phase F — Profile execution and results

Connect the completed evidence flow to the existing profile registry:

- select and invoke an installed profile;
- assemble a persisted run manifest from the chosen inputs and evidence;
- preserve the explicit as_of value, profile/ruleset version, software revision, and hashes;
- persist the result and its source references;
- display missing items, conflicts, warnings, and limitations;
- create human-readable and machine-readable exports;
- replay an earlier run from its recorded manifest.

The shared platform carries source and execution traceability. Each profile retains its own domain semantics.

### Phase G — Frontend, built alongside API growth

Start the React application as soon as the first API contract is usable. Expand it incrementally rather than waiting for every backend service:

- case list and case creation;
- one-file upload and retrieval;
- multiple-input and Sitemap configuration;
- acquisition/extraction progress;
- evidence browser and source previews;
- normalization/review screens;
- profile selection and run execution;
- result inspection, history, comparison, replay, and export.

The API remains the frontend's service boundary. The exact screen layout can evolve with real endpoint behavior.

### Phase H — Platform activity history

CEE needs its own activity history; GitHub is only the development-history store.

The platform activity history should record meaningful operations such as case creation, input registration, uploads, source acquisition, extraction, evidence changes, review actions, run creation, result export, and corrections. Each event should identify its actor, target, time, action, and related object/run.

An append-only event history is a record of what happened, not a blanket prohibition on editing the current working data. Users may correct current data through the application; the history records the correction and its relationship to prior state. The existing review_events table is a starting point, not a completed general audit service.

### Phase I — Operational completion

Complete the normal product operations needed to run the platform:

- one documented local startup path;
- database and artifact persistence across restart;
- configuration and secrets outside source code;
- useful logs and health endpoints;
- backup and restore procedure;
- basic resource and concurrency visibility;
- deployment packaging and a documented upgrade path.

These are implementation work items, not separate governance approval layers.

## 7. What "platform complete" means

The shared platform is functionally complete when a user can use the application to:

1. Create a case and register inputs.
2. Upload one or many files and retrieve the originals.
3. Register structured inputs, direct URLs, and Sitemap sources.
4. Run bounded automated source acquisition from the Sitemap input.
5. Extract supported formats and inspect source locators.
6. Inspect, correct, and review evidence and normalized records.
7. Select an available profile and execute a run.
8. Inspect results, missing information, conflicts, and source references.
9. View prior activity and run history.
10. Export a result bundle and replay a previous run.
11. Operate the system through the documented startup/deployment path.

A schema, endpoint stub, or isolated passing unit test does not by itself complete one of these user-facing flows. Conversely, the checklist is a progress record, not a mechanism that blocks implementation.

## 8. Deferred work after platform completion

Once the platform works end-to-end, and before broad domain validation:

1. Add the governance and agent-control layer requested by the user, including the applicable AGENTS.md instructions and agent operating boundaries.
2. Prepare separate domain test packs for researchers, hospitals/healthcare workflows, accounting, legal workflows, and other relevant areas.
3. Run repeatable domain-level validation and compare results across profiles and input types.
4. Build the automated experiment laboratory: generated and mutated inputs, controlled parameter variation, repeated runs, saved artifacts, and comparative results.
5. Enable scheduled/nightly experiments only after the platform can reliably preserve and replay each experiment.

Existing kernel regression tests continue throughout. This sequence defers broad domain trials and automated campaigns; it does not freeze ordinary platform engineering.

## 9. Execution checklist

All boxes are intentionally unchecked. The assistant will only mark a task complete after evidence exists and the user has explicitly authorized that update.

### A. First real file

- [ ] Minimal case and input service for a development case.
- [ ] Local filesystem artifact storage adapter.
- [ ] Single-file upload endpoint.
- [ ] Artifact metadata and SHA-256 persisted in MySQL.
- [ ] Input-to-artifact relationship persisted.
- [ ] Metadata and content retrieval endpoints.
- [ ] Byte-for-byte, size, and hash round-trip test.
- [ ] Failure, duplicate, and partial-write recovery tests.
- [ ] Minimal web screen for one-file upload and retrieval.

### B. Worker

- [ ] Runnable database-backed worker process.
- [ ] Atomic claim, leases, and recovery.
- [ ] Retry, idempotency, and checkpoints.
- [ ] Progress, cancellation, and failure reporting.

### C. Inputs and acquisition

- [ ] Multiple-file upload.
- [ ] CSV, XLSX, and JSON structured input registration.
- [ ] Direct URL acquisition.
- [ ] Sitemap discovery and nested Sitemap parsing.
- [ ] Automated Sitemap-based page acquisition.
- [ ] Per-source acquisition outcomes and lineage.

### D. Extraction and evidence

- [ ] PDF and DOCX extraction with locators.
- [ ] XLSX and CSV extraction with cell/row locators.
- [ ] HTML, TXT, and JSON extraction with locators.
- [ ] OCR adapter where required.
- [ ] Evidence registry and source lineage.
- [ ] Duplicate handling that preserves provenance.
- [ ] Normalization of common typed values.
- [ ] Evidence inspection and review/correction screens.

### E. Profiles, reports, and history

- [ ] Durable profile execution service.
- [ ] Run manifest and result persistence.
- [ ] Result and exception inspection.
- [ ] Human-readable and machine-readable export.
- [ ] Historical run replay.
- [ ] General platform activity history.

### F. Frontend and operations

- [ ] Complete React user workflow connected to the API.
- [ ] Documented local startup and deployment package.
- [ ] Persistent database and artifact storage across restart.
- [ ] Logs, health checks, backup, and restore.
- [ ] End-to-end test from case creation to export and replay.

### G. After the platform is complete

- [ ] Governance and agent-control layer.
- [ ] AGENTS.md and agent operating instructions.
- [ ] Multi-domain test packs: research, healthcare, accounting, legal, and other selected workflows.
- [ ] Automated experiment runner with generated/mutated inputs.
- [ ] Saved experiment history and comparison reports.
- [ ] Scheduled/nightly experiment campaigns.

## 10. Immediate next implementation task

Implement Phase A only: one case, one registered file, upload to local storage, metadata persisted in MySQL, and successful retrieval with exact byte/hash verification.

Do not build the durable worker first. Do not start accountant-specific or other domain-specific workflows. Do not start the governance/AGENTS.md layer or overnight experiment campaigns now. The first practical proof is one real file completing the storage round trip through the platform.

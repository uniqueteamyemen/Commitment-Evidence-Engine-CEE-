# CEE Platform Execution Report v2

**Updated:** 2026-12-14  
**Repository:** uniqueteamyemen/Commitment-Evidence-Engine-CEE-  
**Verified current main commit:** 5d474060c4b2190219a4e7940588b8f9f699a5bf  
**Purpose:** One accurate status report, an updated implementation order, and a manually controlled execution checklist.

## 1. How this report is used

This is the active working report for platform implementation. It replaces the execution order in END_TO_END_PLATFORM_BUILD_BLUEPRINT_v1.md. The older blueprint remains a feature and architecture reference; it is not an approval framework and its phase gates do not stop implementation.

The platform is to be built end-to-end before domain campaigns. During platform construction:

- No governance review layer, agent permission framework, AGENTS.md restrictions, council approval mechanism, or experiment-policy gate is to be introduced as a condition for continuing implementation.
- Those governance and agent-control items are scheduled **after the platform works end-to-end and before broad domain testing and automated experiments**.
- Ordinary engineering work such as input validation, data integrity, authentication, secure storage, URL-fetch protection, and operational reliability remains part of building a usable platform. These are product capabilities, not additional approval gates.
- The build is platform-first and domain-neutral. No accountant-only, hospital-only, legal-only, or researcher-only workflow takes implementation priority during the shared-platform phase.

### Checklist ownership

Task boxes are manually controlled. Phase A was closed on 2026-12-12 and Phase D on 2026-12-13 by explicit user direction after their respective verification. On 2026-12-13, the user explicitly authorized reconciling completed Phase C and Phase E checklist items against merged implementation and verification evidence; the six Phase C items and four Phase E items are marked complete in this update. All other unchecked boxes remain unchanged. Code changes or CI alone do not silently change a box.

## 2. Verified repository baseline

The current baseline was checked against GitHub at `main` commit `5d474060c4b2190219a4e7940588b8f9f699a5bf` after PR #30 merged.

| Item | Verified state |
|---|---|
| Pull requests | PRs #28 and #30 merged; Phase C/E implementation PRs #17–25 (except PR #13, closed without merge) and documentation PR #27 merged; PR #29 remains open for this execution-report reconciliation; PRs #6, #13, and #16 remain closed without merge |
| Current main commit | `5d474060c4b2190219a4e7940588b8f9f699a5bf` (PR #30 merge commit; PR #28 remains its first-parent baseline) |
| Phase D merge commit | `c9f6290a1a649365c9c5608f8386003c7c9d04d2` |
| Phase D Kernel workflow | Run `49054696097` — success; 132 unit tests passed |
| Phase D MySQL/API workflow | Run `49054696075` — success; 58 integration tests passed; no new Alembic upgrade operations |
| Phase D Frontend workflow | Run `49054696077` — success; React/TypeScript production build passed |
| PR #28 post-merge Kernel | Run `49161855971` — success; 164 unit tests passed |
| PR #28 post-merge MySQL/API | Run `49161855871` — success; 74 integration tests; migration `0006_deterministic_matching`, model/migration parity, and revision checks passed |
| PR #28 post-merge Frontend | Run `49161855829` — success; React/TypeScript production build passed |
| PR #30 post-merge Kernel | Run `49169232277` — success; 171 unit tests passed |
| PR #30 post-merge MySQL/API | Run `49169232161` — success; 76 integration tests, migrations through `0006_deterministic_matching`, `alembic check`, and current revision verification passed |
| PR #30 post-merge Frontend | Run `49169232216` — success; React/TypeScript production build passed |
| Database used by CI | Temporary MySQL 8.4 service in GitHub Actions; not a deployed production database |
| Phase A status | CLOSED on 2026-12-12 by explicit user authorization after post-merge Kernel, MySQL/API, and Frontend verification |
| Phase D status | CLOSED on 2026-12-13 after PR #19 merge and successful post-merge verification |

PR #6 remains an experiment/proof and is not the production file-intake path. The implementation path is PR #9, its verification record was corrected by PR #10, and PR #11 added the storage-write-failure integration test plus reconciled the implementation records.

### What the current evidence does and does not prove

Phase D post-merge verification ran against merge commit `c9f6290a1a649365c9c5608f8386003c7c9d04d2`: 132 Kernel tests passed, 58 MySQL/API integration tests passed with no new Alembic upgrade operations, and the Frontend production build passed. These checks exercise the merged Phase D code; the current `main` head `5d474060c4b2190219a4e7940588b8f9f699a5bf` additionally includes the merged Phase E implementation, PR #28 matching contracts, and PR #30 commitment-profile execution integration. The earlier 116/51 counts belong to the preceding C1/C2 baseline, not the Phase D merge. The frontend workflow verifies the React/TypeScript production build; it does not establish full user-flow coverage.

These results do not establish production authentication, multi-host/object-storage durability, a distributed transaction across MySQL and the filesystem, a running durable worker, or a deployed production service. PR #11's service-level storage-write-failure test is now merged and passed in the post-merge MySQL/API workflow on the current main commit.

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

The persistence schema contains tenant identifiers and composite foreign keys. The current file-intake repository and service scope case, input, and artifact operations by the trusted tenant ID. The API integration test supplies separate trusted RequestContext values and verifies that the other tenant receives no case listing and 404 for foreign-case metadata, content, and upload operations.

This is evidence for the current service/API boundary only. There is still no production identity/session provider, tenant-membership service, or production authentication middleware. The development factory injects a fixed tenant and actor; it is explicitly development-only. Do not describe the product as having production-ready multi-tenancy or authentication.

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
| File storage | Local filesystem adapter implemented with atomic file replacement, fsync, object enumeration, and path containment checks |
| File upload/download | Single-file upload, artifact metadata, and verified content download API implemented |
| Artifact application layers | Store, MySQL repository, and intake service implemented as separate product modules |
| File-intake safeguards | SHA-256/length verification, tenant/case scoping, case-level digest deduplication, idempotency, write/commit compensation, and orphan reconciliation implemented and integration-tested |
| API | FastAPI case and file-intake surface implemented; request identity is injected through a trusted context |
| Worker | Database-backed worker implemented: `cee-worker` CLI, explicit handler registry, atomic MySQL claims, lease fencing/renewal, progress, checkpoints, retry/recovery, cancellation, and failure reporting; acquisition and extraction handlers are on main (PR #19 merged) |
| Acquisition | C1/C2 merged in PRs #17 and #18: multiple-file and structured intake, extensible URL/Sitemap adapters, bounded HTTP acquisition, per-host request ledger, per-resource provenance, and Sitemap retry/resume |
| Extraction | Format-aware PDF, DOCX, XLSX, CSV, HTML, TXT, and JSON adapters plus optional OCR are merged in PR #19 and passed post-merge CI |
| Evidence workflow | Evidence Registry (PR #20), Review & Audit Trail (PR #24), and Versioned Normalization/Evidence Inspection (PR #25) are merged; profile-specific use of normalized values remains in Phase F |
| Profile execution | Commitment-profile run service, manifest/result persistence, and tenant-scoped list/detail APIs are integrated on `main` through PR #30; generic profile dispatch, exports, historical profile replay, and unified activity history remain open |
| Audit history | Review-event and run-manifest tables exist; a general platform activity/audit service does not |
| Frontend | React development workspace supports case creation, batch file intake, source registration, extraction queue/list/segments, evidence registration and source-verified inspection, review outcomes, and normalization history; commitment-profile execution is available through the backend API, while the complete profile workflow, exports, and end-to-end journey remain |
| Production identity | Authentication/session and tenant-membership services are not implemented |
| Operations | No production deployment, remote object storage, or complete operational environment exists |

### Existing database tables

The current migration defines: tenants, cases, case_inputs, pipeline_jobs, artifacts, input_artifacts, source_observations, evidence_records, review_events, run_manifests, and assessment_results.

The presence of these tables should not be confused with completed service behavior. The `pipeline_jobs` table is now backed by the runnable worker implementation in `src/cee/jobs/worker.py` and the `cee-worker` CLI in `src/cee/worker.py`; the artifact path is backed by the file-intake service, repository, API, storage adapter, and integration tests.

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

This mapping is deliberately honest: 100 total unit tests are not the same thing as full coverage of every judgment row. The current identified direct-coverage gaps are the positive IN_PROGRESS case, primary NOT_DUE, and the final INSUFFICIENT fallback. They can be filled without changing the existing judgment contract.

## 6. Revised implementation order

The main sequencing change is intentional: **prove one real file can be uploaded, stored, and retrieved before building the durable worker.** The initial file cycle is a small vertical slice across the API, storage, and database. It exposes integration problems early.

### Phase A — First real file, end to end

**Implementation status:** The one-file product slice has been implemented in PR #9 and verified on main through PR #10's verification record. It includes the API, local storage adapter, Store/Repository/Service layers, MySQL metadata and links, exact-byte verified retrieval, same-case deduplication, idempotency, tenant-scoped product queries, and startup/periodic orphan reconciliation. A real API process restart test and hard-process-exit recovery test are present.

**Formal phase status: CLOSED — 2026-12-12 (explicit user authorization).** The nine Phase A checklist items above are marked complete based on the merged product implementation and exact post-merge evidence. PR #11 is merged at `789c67db9015a2bb1dc28a511c1ce310e024c03c`. The storage-write-failure integration test passed after merge in MySQL/API workflow `48924527469` (**20 integration tests passed**); Kernel workflow `48924527540` passed (**100 unit tests**); Frontend workflow `48924527470` passed the React/TypeScript production build; and the MySQL workflow reported no new Alembic upgrade operations. Closure applies to the documented local same-host development slice and does not imply production identity, remote storage, host-loss recovery, backup/restore, or distributed atomicity.

**Boundaries:** the current proof is local-filesystem/same-host and uses a trusted development RequestContext. There is no production identity provider, remote object-storage adapter, or distributed transaction across the filesystem and MySQL. Orphan cleanup is grace-period-based and eventual.

The durable worker remains outside Phase A. The initial upload path is synchronous; the worker follows only after Phase A is explicitly closed.

### Phase B — Durable worker and job execution

**Formal phase status: CLOSED — 2026-12-12.** The database-backed worker is implemented and merged in PR #12 (`fc03e387a9f19fba0bbf7a3f4d1c2cfe898bbc0b`); the recovery edge-case fixes are merged in PR #14 (`9225b93e6a9bf3668bbbfbfdbec46dbeb701b054`).

The implementation includes the `cee-worker` command, explicit stage-handler registration, atomic MySQL claims with `FOR UPDATE SKIP LOCKED`, per-claim lease fencing, automatic lease renewal, progress and heartbeat updates, durable checkpoints with stable downstream idempotency keys, bounded retry/recovery, cooperative cancellation, and explicit failure reporting. PR #14 additionally fixed terminalization batching beyond 100 expired jobs and attempt-local progress resets while preserving checkpoints.

**Post-merge evidence on main commit `9225b93e6a9bf3668bbbfbfdbec46dbeb701b054`:** Kernel run `48937493557` passed (100 unit tests); MySQL/API run `48937493533` passed (34 integration tests, including worker claim/recovery, checkpoint, retry, cancellation, and automatic lease-renewal coverage); Frontend run `48937493539` passed the React/TypeScript production build. The MySQL workflow applied migration `0002_pipeline_job_runtime`; `alembic check` reported no new upgrade operations. PR #14's exact-head runs also passed: Kernel `48936871137` and MySQL/API `48936871167`.

**Acceptance:** all four Phase B worker checklist items below are satisfied by merged product code and the cited tests.

**Boundaries:** execution is at-least-once across external side effects, not exactly-once. Handlers must pass the stable idempotency key to downstream systems that support it. Cancellation is cooperative for running handlers. CPU-bound handlers may limit thread-based lease renewal through Python's GIL; isolate CPU-bound extraction work or validate lease margins before enabling such handlers. Phase B introduced the worker framework; source acquisition is registered in Phase C, and extraction-stage handling is proposed in Phase D. The CLI requires an explicit `CEE_JOB_HANDLERS_MODULE` registration module and does not install implicit handlers. No separate queue broker was introduced.

### Phase C — Full input and source acquisition

**Product implementation status on main:** PR #17 and PR #18 are merged. PR #17 adds C1 multi-file/structured intake and C2 URL/Sitemap acquisition; PR #18 hardens per-host request budgets and retry/resume behavior. Post-merge workflows on main commit `089f7dbd9fbf88ccee79ebe557b4156fb152d162` passed: Kernel `49032279652` (116 tests), MySQL/API `49032279786` (51 integration tests), and Frontend `49032279770`.

In-task Sitemap resume is present: completed pages are skipped, and verified Sitemap artifacts are reused on retry. Direct URL idempotency and capture deduplication are also implemented. The C2.1 observations about robots redirect scope and `_matching_job` query cost are closed by PR #23; their implementation and verification evidence is recorded below. Following the user's 2026-12-13 instruction to update completed work, all six Phase C checklist items are now marked complete: batch/multiple-file intake, structured CSV/XLSX/JSON registration, direct URL acquisition, Sitemap and nested Sitemap parsing, permitted discovered-page acquisition, and per-source outcomes/lineage.

#### C2.1 result — intermittent concurrent worker claims (closed 2026-12-13)

- [x] Correct the concurrency test to verify the no-double-claim invariant rather than requiring every worker's first call to return a job.
- The old one-shot test failed when one `claim_next` call returned `None`; it did not fail on duplicate `job_id` or duplicate `lease_token`. A `None` result is compatible with `SKIP LOCKED` while another transaction holds a candidate row.
- The replacement test, `tests/integration/test_pipeline_jobs.py::PipelineJobIntegrationTests::test_concurrent_workers_never_claim_same_job_twice`, synchronizes the two claimers, retries `None` for a bounded 2-second window (10ms interval), and checks that successful claims contain no repeated `job_id` and no repeated `lease_token`. It does not require every first attempt to succeed or change `claim_next`.
- Verification on PR #22 head `ca043e593c4d921e774bbe3ca20468b81869e524`: MySQL/API run [49058603795](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49058603795) passed all 62 integration tests, including the replacement concurrency test; `alembic check` reported no new upgrade operations. Kernel run [49058603790](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49058603790) passed all 132 tests.
- Conclusion: the observed failure was a test-contract error around transient no-claim results; no duplicate claim was observed. No worker product code, SQL, or index was changed. This closes the worker-claim investigation only.


#### C2.1 result — robots redirect scope and source-job lookup (closed 2026-12-13)

- Robots redirect behavior was checked against RFC 9309 §2.3.1.2: follow up to the configured redirect limit (default five), including cross-authority redirects, when every redirect target remains inside the explicitly configured `allowed_domains`. The rules from a successfully fetched redirected robots file remain scoped to the initial authority.
- A redirect target outside `allowed_domains` is rejected before DNS resolution or a second connection. The allowlisted cross-authority case is tested at the SafeHTTPFetcher boundary; the Sitemap integration test verifies that redirected rules block `/private` on the original host, permit `/public`, and preserve requested URI, final URI, and redirect chain in the robots observation.
- `SourceRepository._matching_job` now filters `payload_json.input_id` in SQL and returns at most one newest matching acquisition job, preserving tenant, case, stage, and ordering constraints. The integration regression inserts a newer unrelated acquisition job in the same case and confirms idempotent replay still returns the original input's job.
- No schema migration or new index was needed. The SQL predicate removes the previous full-row materialization and Python loop; it does not claim a new JSON index or a measured query-plan improvement.
- Verification on PR #23 head `da654bfb04b27800484ff56cd1a5c14656c5ee76`: MySQL/API run [49059613652](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49059613652) passed all 63 integration tests and `alembic check` reported no new upgrade operations. Kernel run [49059613668](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49059613668) passed all 134 tests.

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

**Implementation status: MERGED — 2026-12-13.** PR #19 was merged into main at `c9f6290a1a649365c9c5608f8386003c7c9d04d2`. Post-merge verification on that merge commit passed: Kernel run `49054696097` (132 unit tests), MySQL/API run `49054696075` (58 integration tests; no new Alembic upgrade operations), and Frontend run `49054696077` (React/TypeScript production build).

The merged implementation reuses the existing `JobStage.EXTRACTION`, worker, artifact store, and MySQL tables. It stores canonical extraction results as child artifacts and records source-observation lineage. Its Phase E anchor components are separate: upstream Phase C `source_id`, deterministic `extraction_id`, composite `extractor_version` with actual parser/runtime versions, explicit `locator_type`, and locator value.

Built-in adapters cover all planned formats:
- PDF: page-level text and table regions with bounding boxes;
- DOCX: paragraphs, headings, and table cells;
- XLSX: workbook/sheet/cell, formula text, and cached values;
- CSV: ordered rows, columns, encoding, delimiter, and physical line spans;
- HTML: title, headings, text, tables, links, canonical URL, and selectors against the original DOM;
- TXT and JSON: line/character offsets and JSONPath;
- optional OCR for image/scanned-page sources, with separate OCR provenance, per-page/frame Tesseract confidence diagnostics, and engine version.

The common result contract is extensible: new adapter kinds must supply a locator_type, and declare parser dependencies so the result can fingerprint the runtime. No change is made to C0 judgment semantics, normalization, evidence admission/review, or profile execution.

The PDF implementation uses pdfplumber/pdfminer.six and does not include PyMuPDF. The branch includes a focused parser/OCR license review; an exact release-image SBOM and license scan remain required before commercial distribution.

To align upstream source identity with Phase E, this PR also creates a C1 file_upload source observation atomically with new local upload metadata and lazily backfills historical C1 uploads without altering original artifact bytes. Separate Phase C source observations that share one deduplicated artifact receive separate extraction identities; their provenance is not collapsed.

PR #19 is merged. Following the user's explicit direction to close Phase D, the four extraction-only checklist items in section 9 are marked complete. Phase E evidence, lineage, normalization, and review are tracked separately below and were delivered through PRs #20, #24, and #25.

### Phase E — Evidence, lineage, and normalization

**Status: IMPLEMENTATION MERGED — Evidence Registry (PR #20), Review & Audit Trail (PR #24), and Versioned Normalization/Evidence Inspection (PR #25) are on `main`. Following the user's 2026-12-13 instruction, the four Phase E checklist items are now marked complete against the merged code, API/UI, integration tests, and provenance checks. Profile-specific use of normalized values belongs to Phase F.** The Phase E implementation baseline is merge commit `32b89ab3f76ee0ee1bcc86298a87018e6502d1bd`; the current platform main now includes the later PR #28 merge. PR #20 registered immutable evidence records with Phase C source and Phase D extraction lineage. PR #24 merged the review decision and append-only audit history contract. PR #25 merged source-bound versioned normalization, verified evidence inspection, and the React workspace over the same evidence identity. The existing Phase A–D foundations are reused rather than rebuilt:

- `artifacts`, `input_artifacts`, and immutable parent/child artifact links preserve original and derived bytes and their hashes;
- `source_observations` preserves C1 upload, C2 acquisition, and Phase D extraction identities;
- Phase D extraction packages expose `source_id`, `extraction_id`, `extractor_version`, `locator_type`, and `locator`;
- `EvidenceRecordRow` and `ReviewEventRow` are reused from the existing persistence model. Evidence registration stays `pending` until an explicit decision. PR #24 records only `accept` or `reject`: these classify what the evidence establishes, not the submitter. Partial support is recorded as the measured result and gap; no correction or resubmission state exists. Review decisions use trusted `RequestContext.actor_id`, are atomic with their `ReviewEventRow`, support exact-request replay, and are tenant/case scoped.
- PR #25 adds `EvidenceNormalizationRow` as an immutable, tenant/case/evidence-linked record. Its input is not accepted from a caller: the service reloads and verifies the source and extraction artifacts, resolves the exact segment from the extraction package, verifies the segment locator and extractor provenance, then normalizes that segment's actual extracted value. Raw value, normalized value, normalizer identity/version, input/output hashes, original locator, and full evidence provenance are retained separately.

Implement Phase E in connected increments:

1. **Evidence registration and exact anchors — merged in PR #20.** Convert a selected Phase D segment into an immutable evidence record. Store the extraction-result artifact as the evidence artifact; keep the upstream Phase C `source_id` in the evidence record's source FK; preserve `extraction_id`, `segment_id`, `extractor_version`, source SHA-256, `locator_type`, and locator value in its provenance/locator payload. This preserves both source identities without conflating the original source observation with the extraction observation. Registration is tenant/case scoped and idempotent.
2. **Lineage and duplicate semantics — implemented in PR #20.** Preserve parent/child artifact lineage and multiple source observations that point to identical bytes. A duplicate may be recognized or linked, but submission/source history and evidence provenance are not deleted or collapsed. Avoid double-counting at the evidence/profile layer without imposing a universal max/sum rule.
3. **Review and audit trail — merged in PR #24.** A pending evidence record receives one `accept` or `reject` outcome. The outcome records whether the evidence establishes the required result; it does not assess the person who submitted it. A partial result is recorded as-is, including supported amount and shortfall (for example: required `500`, supported `420`, gap `80`). The `decision_payload` stores the factual assessment; domain-specific calculation remains with the selected profile. The record is final for this evidence item: no correction request, evidence editing, or resubmission loop. State projection and append-only `ReviewEventRow` are written atomically. Exact request replay does not duplicate the event. Registration alone never accepts evidence.
4. **Versioned normalization — implemented in PR #25.** Deterministically normalize dates, datetimes, quantities, currencies, identifiers, parties, and events using named normalizers with fixed versions. Preserve the value taken directly from the verified extraction segment, its normalized representation, input/output SHA-256, transformation list, exact source locator, and full evidence provenance. Reject ambiguous dates, timezone-naive datetimes, binary floating-point values, and unsupported structures. Do not infer values from prose, convert units or currencies, or merge party identities. Structured normalizers require the selected extracted segment itself to have the declared structure; the service does not combine neighboring segments or infer CSV columns.
5. **Evidence inspection and result views — implemented in PR #25.** `GET /cases/{case_id}/evidence/{evidence_id}/inspection` reloads and verifies the original source and extraction artifacts, matches the exact segment, and returns the segment value, locator, source identity, extraction identity, and artifact hashes. The React workspace can list inputs, queue extraction jobs, load extraction results and segments, register a selected segment, inspect its source and extraction lineage, download the original/source package, view review and normalization histories, record one evidence outcome, and request normalization without sending a replacement raw value. It shows evidence support and gaps; it does not create a correction/resubmission loop.

**Delivered Phase E increment — PR #20:** [Merged pull request](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/pull/20), merge commit `d6b0e8b687a8cda320cf6256b96605eeafa63ef7`. It implements the Evidence Registry repository/service/API for one selected segment → one immutable pending evidence record → exact source and extraction lineage → idempotent replay. Its final PR head passed Kernel and 62 MySQL integration tests; Alembic reported no new upgrade operations.

**Review & Audit Trail — merged PR #24:** [Merged pull request](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/pull/24), merge commit `5f270318b4dfe8fba37a3324f9a0eb6dda4ba912`. It adds `POST /cases/{case_id}/evidence/{evidence_id}/review` and `GET /cases/{case_id}/evidence/{evidence_id}/review-events`. Only `accept` and `reject` are supported, producing `accepted` and `rejected`. Reject means the evidence does not establish the required result; it is not a judgment of the person. The evidence-state update and audit-event insert are atomic; exact retries return the same event and distinct second decisions return 409. The application exposes no review-event update/delete operation. Post-merge verification passed: Kernel run [49064217473](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49064217473), MySQL/API run [49064217466](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49064217466), and Frontend run [49064217516](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49064217516).

**Versioned Normalization and Evidence Inspection — merged PR #25:** [Merged pull request](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/pull/25), branch `feat/phase-e-versioned-normalization-v1`, implementation code/UI commit `53f179cdd071ddde53a4a374be2d33d28a0039c7`, squash merge commit `32b89ab3f76ee0ee1bcc86298a87018e6502d1bd`. It adds migration `0005_evidence_normalizations`, `EvidenceNormalizationRow`, seven typed normalizers at version `1.0.0`, tenant-scoped POST/list APIs, deterministic identities, exact replay, immutable normalization history, the source-verified inspection endpoint, and the React evidence workspace. A client cannot submit or substitute the raw value: the service verifies the stored source and extraction artifacts with SHA-256/length checks, resolves the exact segment by its stored ID and locator, and only then normalizes that segment's actual extracted value. Records retain raw/normalized values, input/output hashes, normalizer/version, locator, transformation detail, and complete evidence provenance. Four new MySQL integration tests cover source-bound normalization, exact replay, tenant isolation, invalid type/value, refusal to normalize tampered extraction, and verified inspection lineage; ten unit tests cover normalizer contracts. Pre-merge verification on the exact PR head passed Kernel run [49067452428](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49067452428) (144 unit tests), MySQL/API run [49067452468](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49067452468) (72 integration tests; migration `0005`, model/migration parity and revision checks passed), and Frontend run [49067452429](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49067452429). Post-merge verification on `main` merge commit `32b89ab3f76ee0ee1bcc86298a87018e6502d1bd` passed Kernel run [49141784166](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49141784166), MySQL/API run [49141784187](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49141784187) (72 integration tests and migration parity/revision checks), and Frontend run [49141784159](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49141784159).

**Deterministic matching contracts and execution — merged PR #28:** [Merged pull request](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/pull/28), merge commit `a0ca92874e5e2ac65d084cee740401d5b2749317`. Adds the versioned draft/approve/revise contract lifecycle, SHA-256 approval seal, side-specific left/right source bindings across CSV/XLSX/DOCX-table/HTML-table/JSON-path extraction, exact all-keys one-to-one matching, explicit matched/unmatched/ambiguous/incomplete outcomes, tenant/case-scoped matching-run persistence, explicit `as_of`, source/extraction re-verification, and deterministic result/input hashes and replay. The academic-thesis and legal-accountant templates are illustrative mappings only. Post-merge verification on this exact `main` commit passed Kernel run [49161855971](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49161855971) (**164 unit tests**), MySQL/API run [49161855871](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49161855871) (**74 integration tests**, migration `0006_deterministic_matching`, model/migration parity and revision checks passed), and Frontend run [49161855829](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49161855829) (React/TypeScript production build passed). This is a deterministic matching vertical slice; it does not implement the separate profile-registry execution workflow, semantic/AI matching, multi-source record assembly, or the contract-builder UI.

**Phase E → Phase F boundary:** Phase E supplies source-verified evidence, review decisions, immutable normalization records, and inspection. Normalization does not automatically create or approve a domain `NormalizedSignal`, calculate a profile verdict, or mark evidence accepted. The Phase E React workspace supports the evidence workflow but is not yet an end-to-end profile execution and export journey. Structured quantity/currency/party/event normalization is available only when the selected extracted segment itself has the declared structure; the system does not infer composite values by joining separate segments.

**Deferred source-matching specification:** PR #13 is closed without merge, so its `criterion-source-match` draft is not an approved contract on `main`. The preserved draft defines a five-field comparison payload, source/extraction anchor, ordered-token coverage, separate scope-term measurements, and `unicode-nfc-casefold-v1`; it explicitly labels itself pre-registration and does not authorize executable matching by itself. Before the Phase F researcher/source-matching path is implemented, revisit the draft and decide to adopt, amend, or replace it, including review of Arabic/multilingual normalization (diacritics, hamza variants, token boundaries, and case-fold behavior). This dependency is tracked in [Issue #26](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/issues/26), linked to [closed PR #13](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/pull/13). PR #28 subsequently added deterministic exact record matching, but it does not implement the criterion/source semantic or lexical measurement draft; Issue #26 remains a required design dependency before that researcher-specific path.

The idea of an upstream source group is useful provenance metadata. Its effect on a domain judgment belongs to the selected profile; a universal max/sum rule should not be imposed on the shared platform.
### Phase F — Profile execution and results

The following foundations were already present before PR #28 and must be reused rather than rebuilt:

- **Profile registry and lifecycle — implemented.** `src/cee/platform.py` defines the shared registry, `list_profiles`, `get_profile`, and executable-profile checks. The commitment profile is marked implemented; the research profile is experimental; the historical reference profile is not executable.
- **Profile evaluator adapters — implemented as callable functions.** `src/cee/profiles/commitment.py::assess_commitment` invokes the unchanged deterministic judge and returns an `AssessmentEnvelope`. `src/cee/profiles/research.py::assess_research_claim_source` returns the same envelope for the experimental lexical/numeric-anchor workflow. Unit tests exercise both adapters, the lifecycle boundaries, no-lookahead, and result sealing.
- **Common result contract — implemented.** `AssessmentEnvelope` carries profile identity/version, run status, `as_of`, input/output hashes, evidence references, warnings, and limitations. Its canonical output is hash-sealed and validated.
- **Generic manifest contract — implemented as a contract, not a connected service.** `RunInputRef` and immutable `RunManifest` record input hashes, evidence IDs, profile/ruleset versions, explicit `as_of`, software commit, and a canonical `manifest_sha256`. `tests/test_runtime_contracts.py::RunManifestTests` covers deterministic hashing and key validation.
- **Generic run/result database schema — already migrated.** `RunManifestRow` and `AssessmentResultRow` exist in `src/cee/persistence/models.py`; `run_manifests` and `assessment_results` are created by migration `0001_initial_runtime.py`. These are schema foundations only: the current application repositories, services, and API do not write/read these generic profile-run rows.
- **Matching-specific execution — implemented in PR #28.** The separate matching service persists `MatchingRunRow` with frozen contract identity, input/source snapshot, `as_of`, software/engine versions, result hash, and replay request. It exposes `POST .../matching-contracts/.../runs` and `GET /cases/{case_id}/matching-runs/{run_id}`; the GET path verifies stored result and run identity. The integration test replays the same request and cutoff and confirms the same run ID and result hash. This is a completed matching-run path, not the generic profile-registry run service.
**Phase F commitment-run integration — merged PR #30:** [Merged pull request](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/pull/30), reconciliation branch `feat/phase-f-normalized-signals-commitment-run-reconciled-v1`, exact reconciled head `ab39dfe1c49c41466973b0dc6fb02952d19be25f`, and merge commit `5d474060c4b2190219a4e7940588b8f9f699a5bf`. The two-parent reconciliation preserves current `main` `a0ca92874e5e2ac65d084cee740401d5b2749317` together with the existing implementation history from `feat/phase-f-normalized-signals-commitment-run-v1` (original head `7a4a79a14d6915a9548a90c657f180a289057482`). The original feature branch remains preserved; its implementation was integrated rather than rebuilt.

The branch contains a real **commitment-profile vertical slice**:
- `src/cee/profiles/commitment_bindings.py` maps only versioned `cee.event` normalizations into typed `NormalizedSignal` records, preserves evidence/review references, and rejects future events through a no-lookahead check.
- `src/cee/profiles/execution.py::CommitmentProfileRunService` loads tenant/case evidence and selected normalizations; re-inspects source/extraction artifacts; verifies raw/normalized hashes and locators; requires the frozen C0 statement to match the exact source-located text; constructs evidence/signals; and invokes the existing commitment evaluator.
- `src/cee/runtime/repository.py::ProfileRunRepository` persists manifest/result atomically and provides tenant/case-scoped list/get; get verifies manifest, profile-input, and result hashes.
- `src/cee/profiles/routes.py` provides `POST /cases/{case_id}/runs`, `GET /cases/{case_id}/runs`, and `GET /cases/{case_id}/runs/{run_id}`; FastAPI composition wires the service.
- `test_verified_event_normalization_runs_commitment_profile_and_persists_result` exercises source-backed commitment, extraction, evidence review, event normalization, signal binding, assessment, persistence, list, and detail. A second integration test checks cross-tenant isolation. `tests/test_commitment_bindings.py` covers accepted/pending evidence, unsupported event types, and no-lookahead.

**PR #30 exact-head verification:** Kernel run [49168985537](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49168985537) passed **171 unit tests**, archive checks, compilation, and commitment/research example execution on exact reconciled head `ab39dfe1c49c41466973b0dc6fb02952d19be25f`. MySQL/API run [49168985536](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49168985536) passed **76 integration tests**, applied migrations through `0006_deterministic_matching`, reported no new upgrade operations with `alembic check`, and verified the current revision. Post-merge verification on `main` commit `5d474060c4b2190219a4e7940588b8f9f699a5bf` passed Kernel [49169232277](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49169232277), MySQL/API [49169232161](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49169232161) (76 integration tests and migration parity/revision checks), and Frontend [49169232216](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49169232216).

**Stored CI history and replay evidence — branch attribution matters:**
- **Phase C2:** [MySQL run 49031940459](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49031940459), branch `fix/c2-acquisition-scope-v1`, SHA `5e2b4c2e53ced1e7545c17383e9ba9d0cfc62ebd`: first MySQL attempt failed; second attempt succeeded.
- **Phase D:** [MySQL run 49050954237](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49050954237), branch `feat/phase-d-format-aware-extraction-v1`, SHA `a1efeb1a2ddeadf22e929a66ce724fcfae1877d1`: first MySQL attempt failed; second attempt succeeded.
- **Phase E Evidence Registry:** [MySQL run 49056423344](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49056423344), branch `feat/phase-e-evidence-registry-v1`, SHA `e474ffc62e3bc38ee4a65143647851da86cd67a0`: first MySQL attempt failed; second attempt succeeded.
- **PR #28 matching engine:** 14 saved Actions run records across seven branch commit heads (seven successes and seven failures during iteration). The final exact PR head `ebf32ac205cdf18587be1a9be7d241ef6cbc5c0f` passed Kernel run [49160675138](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49160675138) (164 tests) and MySQL/API run [49160675140](https://github.com/uniqueteamyemen/Commitment-Evidence-Engine-CEE-/actions/runs/49160675140) (74 integration tests). The MySQL run includes `test_csv_source_to_frozen_contract_to_deterministic_match_and_replay`, which repeats the request at the same `as_of` and verifies the same run ID and result hash.

These failures, successes, retries, and replay checks are preserved evidence, but belong to the named C2, D, E, and PR #28 refs. PR #30's exact-head and post-merge checks are linked separately above. Do not transfer one branch's CI evidence to another.

**Repository-wide Actions evidence:** aggregate workflow totals are intentionally not recorded because the Actions history changes as new runs and retries are created. The three explicit C2, D, and E MySQL reruns are linked above by their exact run IDs; each first attempt failed and its second attempt succeeded. PR #30's exact reconciled-head and post-merge runs are recorded separately above.

**Replay distinctions:** (1) CI rerun repeats a failed workflow/job; (2) PR #28's matching idempotent replay repeats the same matching request and `as_of`, returning the same matching `run_id` and result hash; (3) the Phase F branch's GET list/detail endpoints retrieve previously persisted profile-run records, but it does not yet rerun a prior profile assessment from its stored manifest.

**Current `main` state after PR #30:** the commitment-specific `ProfileRunRepository`, `CommitmentProfileRunService`, normalization-to-signal binding, and POST/list/detail routes are connected to the existing `run_manifests` / `assessment_results` tables and verified on `main`. Do not recreate this work. Remaining platform-level gaps are generic registry dispatch beyond Commitment, profile-level exports, historical profile-run replay from a stored manifest, and a unified activity timeline.

After that branch is integrated, remaining platform-level gaps are: generic profile-registry dispatch beyond the commitment-only implementation; human-readable and machine-readable exports; re-execution of a historical profile run from its stored manifest; and a unified activity timeline. The current branch runs profile assessment synchronously in the HTTP request. That is an implementation characteristic, not an extra acceptance condition in the existing Phase F plan. Matching-run replay remains specific to the matching engine; the commitment-run branch has list/detail retrieval but no historical profile-run replay.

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

The platform activity history should record meaningful operations such as case creation, input registration, uploads, source acquisition, extraction, evidence registration, review outcomes, normalization records, run creation, and result export. Each event should identify its actor, target, time, action, and related object/run.

An append-only event history is a record of what happened, not a blanket prohibition on editing the current working data. Users may update permitted working records through the application; the history records the change and its relationship to prior state. Immutable evidence is not edited or resubmitted. The existing review_events table is a starting point, not a completed general audit service.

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

Phase A's nine acceptance items, Phase B's four worker items, and Phase D's four extraction items are checked. Following the user's 2026-12-13 instruction to update completed implementation work, all six Phase C input/acquisition items and all four Phase E evidence/lineage/normalization/inspection items are also checked against merged product code and verification evidence. Phase F still has open end-to-end profile-run, export, generic replay, and unified activity-history acceptance rows; its delivered foundation sub-items are recorded in the detailed Phase F checklist. Phase G operations and post-platform governance/experiments remain unchecked.

### A. First real file

- [x] Minimal case and input service for a development case.
- [x] Local filesystem artifact storage adapter.
- [x] Single-file upload endpoint.
- [x] Artifact metadata and SHA-256 persisted in MySQL.
- [x] Input-to-artifact relationship persisted.
- [x] Metadata and content retrieval endpoints.
- [x] Byte-for-byte, size, and hash round-trip test.
- [x] Failure, duplicate, and partial-write recovery tests.
- [x] Minimal web screen for one-file upload and retrieval.

### B. Worker

- [x] Runnable database-backed worker process (`cee-worker` CLI and `JobWorker`).
- [x] Atomic claim, leases, and recovery (including lease fencing and expired-job batching).
- [x] Retry, idempotency, and checkpoints (bounded retries, stable idempotency keys, replay, and recovery).
- [x] Progress, cancellation, and failure reporting (heartbeat, automatic renewal, attempt-local progress, cooperative cancellation, terminal failure).

### C. Inputs and acquisition

- [x] Multiple-file upload.
- [x] CSV, XLSX, and JSON structured input registration.
- [x] Direct URL acquisition.
- [x] Sitemap discovery and nested Sitemap parsing.
- [x] Automated Sitemap-based page acquisition.
- [x] Per-source acquisition outcomes and lineage.

### D. Extraction

- [x] PDF and DOCX extraction with locators.
- [x] XLSX and CSV extraction with cell/row locators.
- [x] HTML, TXT, and JSON extraction with locators.
- [x] OCR adapter where required.

### E. Evidence, lineage, and normalization

- [x] Evidence registry and source lineage.
- [x] Duplicate handling that preserves provenance.
- [x] Normalization of common typed values.
- [x] Evidence inspection and review-result screens.

### F. Profiles, reports, and history

Phase F remains partly implemented. PR #30 has integrated and verified the commitment-only durable run slice on `main`. The high-level acceptance rows remain open where generic profile dispatch, exports, historical profile replay, or unified activity history are still missing; the sub-items below record the integrated work separately.

- [ ] Durable profile execution service — overall acceptance remains open.
  - [x] Shared profile registry with implemented / experimental / reference-only lifecycle (`main`).
  - [x] Callable commitment and research profile evaluators with a common sealed `AssessmentEnvelope` (`main`).
  - [x] Commitment-specific orchestration, evidence/normalization-to-signal binding, assessment invocation, and run persistence/list/detail API are integrated on `main` through PR #30; exact-head Kernel/MySQL and post-merge Kernel/MySQL/Frontend checks passed (the service currently executes synchronously through HTTP).
  - [ ] Generic registry-to-evaluator dispatch beyond `commitment.quantity_threshold/0.1`.

- [x] Run manifest and result persistence — commitment-profile manifest/result persistence is integrated on `main` through PR #30; generic profile dispatch remains covered under the durable execution item above.
  - [x] Immutable `RunInputRef` / `RunManifest` contract and canonical manifest hash (`main`).
  - [x] Generic `run_manifests` and `assessment_results` tables in migration `0001_initial_runtime` (`main`).
  - [x] Separate matching-run persistence with input/source snapshot, result hash, and replay request (PR #28, `main`).
  - [x] Commitment `ProfileRunRepository` atomic manifest/result write, list, and get implementation is integrated on `main` through PR #30.
  - [x] Reconcile, CI-verify, and integrate the commitment profile-run repository/service into current `main`; exact-head and post-merge CI references are recorded in section 6.

- [ ] Result and exception inspection — partial implementation exists.
  - [x] Hash-sealed `AssessmentEnvelope` carries run status, evidence IDs, warnings, limitations, and output hash (`main`).
  - [x] Matching-run GET API verifies stored result/run identity (PR #28, `main`).
  - [x] Commitment profile-run list/detail endpoints and persisted digest checks are integrated on `main` through PR #30.
  - [ ] Generic profile result/exception inspection and source drill-down on current `main`.

- [ ] Human-readable and machine-readable export.
  - [ ] Human-readable report generation/export.
  - [ ] Machine-readable profile result and evidence-reference bundle export.

- [ ] Historical run replay — matching-specific idempotent replay is implemented; generic profile replay remains open.
  - [x] Matching run repeats the same request and `as_of` to the same run ID/result hash; verified by `test_csv_source_to_frozen_contract_to_deterministic_match_and_replay` (PR #28).
  - [ ] Re-executable profile run from its stored manifest and frozen input/evidence references. The Phase F branch currently generates a fresh UUID on each execution and has no manifest-replay endpoint.

- [ ] General platform activity history — current records are resource-specific, not one platform-wide activity stream.
  - [x] Append-only evidence review events and separate source-observation / job histories (`main`).
  - [ ] Unified case activity timeline covering intake, acquisition, extraction, evidence, normalization, review, profile runs, and exports.
### G. Frontend and operations

- [ ] Complete React user workflow connected to the API.
- [ ] Documented local startup and deployment package.
- [ ] Persistent database and artifact storage across restart.
- [ ] Logs, health checks, backup, and restore.
- [ ] End-to-end test from case creation to export and replay.

### H. After the platform is complete

- [ ] Governance and agent-control layer.
- [ ] AGENTS.md and agent operating instructions.
- [ ] Multi-domain test packs: research, healthcare, accounting, legal, and other selected workflows.
- [ ] Automated experiment runner with generated/mutated inputs.
- [ ] Saved experiment history and comparison reports.
- [ ] Scheduled/nightly experiment campaigns.

## 10. Immediate next implementation task

**Verified main baseline:** `5d474060c4b2190219a4e7940588b8f9f699a5bf`. Phases A, B, and D remain closed. Phase C's six input/acquisition checklist items and Phase E's four evidence/lineage/normalization/inspection checklist items remain complete based on their merged implementations and recorded tests. PR #28 is merged and adds the deterministic matching-contract vertical slice; PR #30 is merged and integrates the existing commitment-profile run service. Their verification evidence is recorded above. PR #29 remains open as this documentation reconciliation.

**Next implementation task from the existing Phase F checklist:** implement generic registry-to-evaluator dispatch beyond `commitment.quantity_threshold/0.1`. The commitment-specific service is already integrated and verified through PR #30; do not rebuild or reopen it. Preserve the existing synchronous HTTP implementation mode unless a demonstrated requirement calls for a change.

After generic dispatch, continue the remaining Phase F checklist items in their recorded scope: human/machine profile exports, historical profile-run replay from the stored manifest, and unified activity history. The matching engine's idempotent replay from PR #28 is separate and already tested. Issue #26 remains a dependency only for the separate researcher/source-matching path, not for generic profile dispatch or other Phase F work.
**Researcher/source-matching dependency:** before implementing that specific researcher path, return to open Issue #26 and the unmerged PR #13 draft, decide whether to adopt, amend, or replace it, and review Arabic/multilingual tokenization and normalization. This is a dependency for that path, not a new global gate for unrelated Phase F profile execution.

The worker-claim, robots-redirect-scope, and `_matching_job` query-cost C2.1 items are closed by PRs #22 and #23. PR #23's MySQL run `49059613652` passed 63 integration tests with no new migration operations; Kernel run `49059613668` passed 134 tests. PRs #6, #13, and #16 remain closed without merge; Issue #26 remains open as the recorded researcher/source-matching dependency. The existing modular-monolith architecture remains in place.

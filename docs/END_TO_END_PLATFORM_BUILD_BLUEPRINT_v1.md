# CEE End-to-End Platform Build Blueprint v1

> **Execution update — 2026-12-12:** This v1 document is retained as a historical feature and architecture reference. Its implementation order and phase gates are superseded by [CEE Platform Execution Report v2](CEE_PLATFORM_EXECUTION_REPORT_v2.md). Governance, agent-control, and AGENTS.md rules described or implied here are deferred until the shared platform is complete and immediately before broad domain testing and experiments. They must not be treated as approval requirements that pause ordinary platform implementation.

**Status:** Historical architecture and feature reference; execution sequencing superseded by the v2 report.
**Baseline:** CEE v0.1 deterministic kernel, merged on `main`.
**Purpose:** Preserve the end-to-end product scope and architecture notes for the shared CEE platform.

## 1. Product objective

CEE is an integrated evidence-processing service. A user supplies files, structured records, URLs, or a bounded website source. CEE acquires and preserves the inputs, extracts source-located content, records provenance, prepares reviewable evidence, invokes a versioned domain profile, and returns a traceable result that can be inspected, exported, and replayed.

The platform is not complete when the deterministic judge returns a verdict. It is complete only when the user can take a case from intake through acquisition, extraction, review, execution, result inspection, and durable audit history.

The initial implementation is **platform-first and profile-neutral**. Existing commitment and experimental research profiles remain regression targets. Domain-specific workflows and validation campaigns are expanded after the common platform is operational. The previously recorded accountant-first commercial hypothesis remains a market priority, not a reason to build an accountant-only application before the shared platform exists.

## 2. Architecture notes for reference

1. Keep the deterministic kernel pure. It receives validated, explicit inputs and returns deterministic outputs. It must not acquire sources, access storage, use a model, consult the system clock, or mutate records.
2. Keep one platform and one shared evidence/run architecture. Domains are versioned profiles behind a stable contract, not independent products or separate orchestration stacks.
3. Preserve profile-specific decision semantics. The platform must not translate all profiles into one universal verdict vocabulary.
4. Preserve raw inputs immutably. Extracted text, normalized values, reviewer decisions, and derived records are separate artifacts linked to their source.
5. Missing, empty, unavailable, failed, partially acquired, and not-checked sources remain distinct states.
6. Every material derived value must retain source identity and a precise locator where the format supports one.
7. A model may propose extraction, classification, or candidate links. It cannot admit evidence, approve a commitment, alter a source, or issue the deterministic assessment.
8. Never represent a hash as encryption, proof of authorship, proof of source authority, or proof that content is true.
9. Every run must be reproducible from a versioned input manifest, profile/ruleset, explicit time boundary, and recorded software revision.
10. Long-running work belongs in durable jobs with checkpoints, retry policy, idempotency, cancellation, and visible progress; not in a single synchronous HTTP request.

## 3. Logical platform architecture

Build as a modular application with explicit service boundaries. Avoid splitting the first release into independently deployed microservices without measured operational need.

| Layer | Responsibility |
|---|---|
| Web application | Case creation, source configuration, upload, progress, review, results, audit history, exports, administration |
| API and access control | Authenticated user actions, tenant/workspace boundaries, request validation, authorization |
| Case and workflow service | Case lifecycle, selected profile, scope, source set, reviewer assignments, state transitions |
| Job orchestrator | Durable jobs, ordered stages, checkpoints, retries, idempotency, cancellation, run manifests |
| Acquisition adapters | File upload, direct URL fetch, sitemap discovery, bounded web crawling, later authorized connectors |
| Artifact store | Immutable originals, captured web snapshots, extracted artifacts, generated reports |
| Extraction adapters | PDF, DOCX, XLSX, CSV, TXT, JSON, and HTML parsing with source locators |
| Evidence registry | Evidence identity, hashes, provenance, source lineage, timestamps, review state |
| Normalization and review | Typed values, units, dates, currency, candidate facts/relations, reviewer admission or rejection |
| Profile runtime | Profile selection, input-contract validation, deterministic profile execution |
| Result and audit service | Versioned run envelopes, exception records, hashes, replay manifests, result history |
| Reporting and export | Human-readable reports and machine-readable result bundles |
| Operations | Logs, metrics, traces, health checks, backups, retention, security controls |

The first release should use a modular monolith and a separately runnable worker process where long-running acquisition or extraction requires it. Database and object-storage implementations are selected through explicit architecture decisions before their first production dependency is added.

## 4. End-to-end case pipeline

Each case moves through explicit, persisted stages. A later stage cannot silently overwrite or erase an earlier stage's result.

### Stage 0 — Case intake

Create a case with:
- case ID and owning tenant/workspace;
- selected profile ID and exact profile version;
- user-defined purpose, scope, and time boundary;
- source/input configuration;
- authorized participants and reviewer roles;
- retention and access policy;
- creation actor and timestamp.

The case may be saved before any evidence is supplied. A case is not an assessment run.

### Stage 1 — Input registration

Support distinct input methods:
- manual upload of individual files and multiple files;
- folder or archive intake where safely supported;
- structured CSV, XLSX, and JSON datasets;
- direct URL registration;
- sitemap URL or domain-root registration for bounded source discovery;
- later, explicitly authorized external connectors.

Register the declared input before processing. Return a stable input ID and visible intake state. Reject unsupported or unsafe files without losing the audit record of the rejected intake.

### Stage 2 — Acquisition and source discovery

For each file or web source, record:
- submitted-by identity and submission time;
- original filename or submitted URL;
- canonical URL and redirect chain where applicable;
- source domain and configured scope;
- fetch/capture time and acquisition method;
- HTTP response metadata where applicable;
- media type and byte length;
- raw artifact SHA-256;
- source observation outcome and stable failure code.

For sitemap-driven discovery:
1. Accept a sitemap URL or a domain root from an authorized user.
2. Resolve and record `robots.txt` and sitemap discovery observations separately.
3. Parse sitemap indexes and sitemap URL sets, including bounded nested sitemap references.
4. Normalize and deduplicate candidate URLs without discarding their discovery lineage.
5. Apply an explicit allowlist, denylist, URL-count ceiling, depth ceiling, content-type policy, and per-host request policy.
6. Capture each permitted URL as a separate source observation and immutable artifact.
7. Preserve redirects, fetch errors, unavailable pages, empty responses, partial acquisition, and extraction failures as distinct outcomes.
8. Stop at the configured crawl boundary. Never imply that a bounded crawl found every source on a domain.

Crawler execution must be polite, bounded, auditable, and testable offline. It must not bypass authentication, access controls, paywalls, or disallowed paths. Robots policy and legal authorization are separate controls; neither is a substitute for the other.

### Stage 3 — Extraction

Use format-specific adapters. Initial target formats:
- PDF: text, page boundaries, table regions where feasible;
- DOCX: paragraphs, headings, tables, and document structure;
- XLSX: workbook, sheet, cell, range, formula/value distinction;
- CSV: row and column coordinates plus encoding/delimiter metadata;
- HTML: title, headings, text blocks, tables, links, canonical URL, and DOM/source locator;
- TXT and JSON: stable character/JSON-path locators.

Every extracted segment must point back to the original artifact and a precise locator, such as page and bounding region, sheet and cell range, CSV row/column, HTML selector/URL, or JSON path.

OCR is a separately versioned extraction adapter and must be explicitly identified as OCR-derived. Extraction quality limitations, encrypted files, unsupported formats, corruption, truncation, and partial extraction must be visible. Never silently replace a failed parse with an empty source.

### Stage 4 — Evidence registration and lineage

Create immutable evidence records for original artifacts and derived extraction artifacts. Preserve:
- evidence ID and artifact hash;
- media type and storage reference;
- source and submitting-party identity;
- source authority metadata where known;
- capture, publication, occurrence, recording, and review times as distinct fields;
- parent/child artifact relationships;
- exact source locators;
- extraction tool/version and warnings;
- review/admission state.

Deduplicate byte-identical artifacts by hash without deleting separate submission records or their lineage. Records that originate from one common source must not be counted as independent corroboration merely because they appear in multiple files or submissions.

### Stage 5 — Normalization and candidate preparation

Convert extracted content into explicit typed records without changing the originals:
- dates and time zones;
- quantities and canonical units;
- currency and numeric precision;
- identifiers and references;
- parties and roles;
- claims, events, line items, and candidate relationships.

Every normalized value retains its original value, normalized value, normalization rule/version, and source locator. No implicit unit or currency conversion is permitted. Ambiguous values remain unresolved instead of being guessed.

Models may propose structured candidates with source quotation, locator, model identifier, prompt hash, and raw-output hash. Proposed items remain pending until an authorized reviewer accepts, edits, or rejects them. Reviewer actions are append-only and attributed.

### Stage 6 — Evidence and relationship review

Provide a review queue for:
- source identity and provenance;
- extraction quality and locator correctness;
- normalized values;
- candidate claim/evidence relationships;
- duplicate/source-lineage groups;
- conflicting or incomplete records;
- reviewer disposition and reason.

The review layer must distinguish document presence from source authority, extraction correctness, admissibility, and domain relevance. A user may approve a bounded input set without asserting that it is universally complete.

### Stage 7 — Profile execution

The orchestrator:
1. Resolves the exact executable profile ID and version.
2. Validates the profile's input contract.
3. Freezes an immutable run manifest referencing all included input and evidence versions.
4. Supplies an explicit `as_of` boundary and ruleset/version identifiers.
5. Invokes only the selected profile evaluator.
6. Rejects profile outputs that do not satisfy the registered output schema.
7. Stores the exact input manifest and canonical output.

The shared platform supplies provenance, source references, hashes, warnings, limitations, and replay metadata. A profile owns its domain-specific assessment semantics and result vocabulary.

### Stage 8 — Results, exceptions, and explanations

Every displayed outcome must link to:
- the source artifact and exact locator;
- the compared fields or claim;
- the normalization and matching rule/version;
- the input values and calculated difference where applicable;
- the profile result code and explanation;
- missing, conflicting, unavailable, and unresolved evidence;
- reviewer disposition, if any.

A result is not presented as a legal, medical, audit, fraud, or intent determination unless a separate authorized professional process explicitly owns that determination.

### Stage 9 — Run closure, export, and replay

Persist a sealed run record containing at minimum:
- run ID and case ID;
- profile ID/version and ruleset version;
- software commit SHA;
- explicit `as_of`;
- canonical input-manifest hash;
- all relevant raw and derived artifact SHA-256 values;
- source observations and stage outcomes;
- canonical output hash;
- warnings and limitations;
- replay command or replay specification;
- actor, timestamps, and run status.

Users can inspect prior runs, compare versions, export results and evidence references, and replay an earlier run without mutating its original record. A new input, review decision, profile version, or ruleset produces a new run.

## 5. Job and state model

A case, input, source observation, extraction task, and assessment run have separate state machines. Do not reuse one generic status field for all of them.

Every asynchronous job needs:
- stable job ID and idempotency key;
- queued, running, succeeded, partial, blocked, failed, or cancelled state;
- stage and bounded progress information;
- attempt count and next retry eligibility;
- start/end timestamps;
- stable failure code and safe diagnostic detail;
- checkpoint or resumable cursor where possible;
- correlation to case, input, source, and run;
- worker/software version.

Retries must not create duplicate evidence, duplicate normalized events, or duplicate assessment outputs. A failed stage must preserve its already captured evidence and explain what can safely resume.

## 6. Persistence and integrity requirements

Use durable relational persistence for case metadata, authorization, job state, evidence metadata, review events, profile registrations, run manifests, and results. Use separate object storage for immutable original and derived artifacts.

Required properties:
- transactional state transitions;
- uniqueness and idempotency constraints;
- append-only review/audit events at the application contract level;
- immutable run manifests and historical results;
- content-addressed artifact integrity checks;
- backup and tested restore procedure;
- retention and deletion rules that preserve lawful audit requirements;
- explicit privileged-writer threat model.

An append-only application design or hash chain alone does not make the system tamper-proof against a privileged administrator. Stronger guarantees require separately reviewed access controls, external anchoring, backups, and operational controls.

## 7. API and frontend scope

The API is the stable boundary between the web application, workers, and platform services. It must expose versioned operations for:
- identity/session and tenant-scoped access;
- cases and workflow configuration;
- uploads and input registration;
- sitemap/URL source discovery configuration;
- acquisition and extraction job status;
- evidence search, inspection, and review;
- profile listing and profile-specific configuration schemas;
- assessment run creation, status, results, and replay;
- exports and audit history.

The web application must support the complete path:
1. Workspace and case list.
2. New case and profile/workflow selection.
3. Scope and source-input configuration.
4. File upload, direct URL, and sitemap setup.
5. Acquisition/extraction progress with per-source outcomes.
6. Evidence browser with source previews and exact locators.
7. Review and admission queue.
8. Run configuration and execution.
9. Results/exception tables with evidence drill-down.
10. Run history, comparison, replay, and export.
11. Tenant/user/role and operational settings.

The interface must show partial failure and unresolved work rather than presenting a single green success state for a mixed result.

## 8. Security and operational readiness

Before external production use, implement and test:
- tenant isolation on every API, job, object, and search path;
- role-based authorization and reviewer separation;
- secure upload validation, archive path traversal protection, decompression limits, and malware scanning integration;
- encryption in transit and at rest;
- protected secret storage for future connectors;
- signed, expiring artifact download links;
- rate limits and resource quotas for crawl and extraction jobs;
- SSRF protection and private/link-local network address blocking for URL acquisition;
- audit logs for sensitive access and reviewer decisions;
- dependency and container scanning;
- backup, restore, retention, incident, and key-rotation procedures.

The source crawler must be treated as an SSRF boundary. DNS resolution, redirects, alternate IP representations, private networks, metadata endpoints, and rebinding must be considered before enabling arbitrary URL intake.

## 9. Engineering verification pipeline

The current GitHub Actions workflow is only the kernel baseline. Expand CI as real subsystems are implemented; do not add artificial delays merely to make runs longer.

The target CI pipeline is staged:

1. **Static quality:** formatting, lint, type checks, dependency policy, secret scan.
2. **Kernel regression:** all existing 78 tests, source/archive integrity, deterministic examples.
3. **Contract tests:** API schemas, profile contracts, persistence models, migration compatibility.
4. **Unit tests:** each acquisition, parser, normalizer, evidence, job, and report adapter.
5. **Adversarial fixtures:** malformed, duplicate, oversized, truncated, encrypted, misleading, and conflicting inputs.
6. **Acquisition tests:** sitemap indexes, invalid XML, redirects, loops, disallowed paths, rate limits, DNS changes, SSRF attempts, timeouts, and partial capture using controlled test servers.
7. **Integration tests:** real database transactions, object storage, worker retries, cancellation, idempotency, and failure recovery.
8. **Security tests:** cross-tenant access denial, role boundaries, malicious archives, unsafe URLs, and artifact access controls.
9. **End-to-end tests:** case creation to source intake, evidence review, profile execution, result drill-down, export, and replay.
10. **Deterministic replay tests:** byte-identical results for identical frozen inputs, profile/ruleset, and time boundary.
11. **Performance tests:** concurrent cases, many files, large documents, crawl ceilings, memory, queue latency, and worker recovery.
12. **Nightly extended campaigns:** long-running stress and generated-input variation after the platform's normal CI gates are stable.

Each job must publish structured results and artifacts. Failures should identify the stage and reproducible input, not only report that the overall workflow failed.

## 10. Build sequence and exit gates

### Phase 0 — Kernel baseline
**State:** complete at the merged v0.1 baseline.
- Pure deterministic kernel and current profile contracts.
- Visible source and 78-test regression baseline.
- Existing archives retained and integrity-checked.

### Phase 1 — Platform runtime contract
- Define versioned case, input, source, artifact, evidence, job, review, run, and result records.
- Define API boundaries and state machines.
- Select database, object storage, API framework, and worker execution model through recorded architecture decisions.
**Exit gate:** schemas, lifecycle transitions, authorization boundaries, and replay manifest are covered by contract tests.

### Phase 2 — Durable backend foundation
- API application, migrations, persistence, object-storage adapter, tenant-scoped authorization, durable worker/job orchestration.
**Exit gate:** a case and its jobs survive process restart; isolation and idempotency tests pass.

### Phase 3 — Input and acquisition
- Multi-file upload, structured input registration, direct URL acquisition, sitemap discovery, bounded crawler, immutable capture.
**Exit gate:** each intake is traceable; failure/partial/empty/unavailable states are distinct; SSRF and crawl-boundary tests pass.

### Phase 4 — Extraction and evidence registry
- File parsers, HTML extraction, source locators, artifact lineage, hash verification, extraction error states.
**Exit gate:** golden fixtures preserve exact source locators and reproducible extraction metadata.

### Phase 5 — Normalization and review
- Typed normalized records, candidate extraction boundary, review queue, append-only reviewer decisions, provenance links.
**Exit gate:** no unreviewed proposal can become admitted evidence or a judge input.

### Phase 6 — Profile runtime and result lifecycle
- Profile contracts, run manifests, evaluator execution, result persistence, report/export, history and replay.
**Exit gate:** an end-to-end run can be recreated from the stored manifest with byte-identical canonical output.

### Phase 7 — Frontend completion
- Complete case workflow, input methods, progress, evidence review, execution, result drill-down, exports, audit and replay UI.
**Exit gate:** browser end-to-end tests cover the full user journey and mixed/partial failure states.

### Phase 8 — Production hardening
- Security, tenant isolation, monitoring, backups/restores, quotas, retention, deployment, operational runbooks.
**Exit gate:** security and operational acceptance checks pass; deployment and restore are demonstrated.

### Phase 9 — Experiment laboratory
This phase begins only after Phases 0–8 provide a stable platform and persisted results.
- Versioned synthetic input generators and mutation operators.
- Repeated campaigns with controlled parameter/input variations.
- Scheduled long-running/nightly execution with worker limits and cancellation.
- Cohort manifests, seeds, run IDs, software revisions, artifact hashes, replay specifications, and stored results.
- Dashboards for regressions, failure classes, runtime, and profile-specific metrics.

Experiment automation is not allowed to mutate production cases or mix synthetic results with real-source evidence.

## 11. Definition of platform completion

CEE is not declared complete based on a successful CI run, a passing synthetic example, or the existence of a frontend shell.

The platform reaches its first complete-system gate only when a user can:
1. Create and configure a tenant-scoped case.
2. Upload multiple files and register structured or web sources.
3. Discover and acquire a bounded sitemap source set.
4. Track each source's acquisition and extraction outcome.
5. Inspect immutable artifacts and source-located extracted content.
6. Review and admit or reject proposed normalized evidence.
7. Execute a versioned profile through a durable job.
8. Inspect every result with its evidence, rule, and calculation trace.
9. Export the result and audit bundle.
10. Reopen, compare, and replay prior runs.
11. Do all of the above without cross-tenant data leakage and with recoverable worker/process failures.

Only after this system gate is met should broad domain campaigns and the scheduled experiment laboratory become the primary validation activity.

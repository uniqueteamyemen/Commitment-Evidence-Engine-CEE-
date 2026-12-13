# Commitment Evidence Engine

**Status:** v0.2 development platform: deterministic commitment kernel, experimental multi-profile contracts, FastAPI case/input API, local artifact storage, MySQL artifact metadata, verified original-file retrieval, and the MySQL-backed worker. Phase C1/C2 provide multi-file intake, structured inputs, extensible URL/Sitemap acquisition, bounded HTTP requests, nested Sitemap discovery, source-level provenance, and retry/resume behavior. Phase D provides source-located extraction for PDF, DOCX, XLSX, CSV, HTML, TXT, and JSON, with optional provenance-aware OCR and parser-runtime fingerprints. Evidence review/admission, normalization, full profile execution, production identity, and production deployment remain under construction.  
**Working name:** Commitment Evidence Engine (CEE)

CEE is a deterministic evidence and assessment platform. It helps professionals and organizations reconcile claims with the records and evidence that support them, identify discrepancies and missing support, and preserve the source and calculation behind each result.

> Freeze the commitment. Preserve the evidence. Normalize events explicitly. Judge deterministically. Make uncertainty visible.

## Product direction

CEE is being built as a **domain-neutral evidence platform first**. Its shared intake, storage, acquisition, extraction, evidence, profile execution, reporting, and replay capabilities come before domain-specific workflows. Later test and profile areas may include research, healthcare, accounting, legal work, multi-party projects, and procurement. No single domain receives implementation priority during the common-platform build.

These are future product directions, not current capabilities. CEE is not a ledger, ERP, autonomous audit opinion, or automatic legal, medical, or fraud determination.

See [Product Portfolio and Roadmap](docs/PRODUCT_PORTFOLIO_AND_ROADMAP_v0.1.md) for target customers, example workflows, scope boundaries, exclusions, and the roadmap.

## Current scope

This repository contains the v0.1 commitment contract and a dependency-free Python kernel, plus the first shared contracts for a multi-profile platform. A project chooses a versioned domain profile; profiles share provenance, source-state, canonical hashing, result envelopes, and reporting while retaining separate decision semantics. The commitment profile remains unchanged. The experimental research profile currently performs lexical and numeric-anchor comparison only. This is not a production release: profile-specific domain review, ingestion, source verification, and broader acceptance checks remain open.

## Reviewable source code

The implementation is checked in as ordinary Python files and is directly inspectable:

- [src/cee/schema.py](src/cee/schema.py) — immutable domain records, validation, canonical serialization, and hashes.
- [src/cee/judge.py](src/cee/judge.py) — pure deterministic C0/E/S/V assessment.
- [src/cee/platform.py](src/cee/platform.py) — shared assessment envelope, profile registry, and source outcomes.
- [src/cee/api/app.py](src/cee/api/app.py) — FastAPI case and file-intake transport boundary.
- [src/cee/artifacts/](src/cee/artifacts/) and [src/cee/services/artifact_intake.py](src/cee/services/artifact_intake.py) — artifact integrity, tenant-scoped persistence, deduplication, and upload orchestration.
- [src/cee/storage/local.py](src/cee/storage/local.py) — local filesystem artifact adapter.
- [src/cee/profiles/](src/cee/profiles/) — commitment and experimental research adapters.
- [tests/](tests/) — the executable regression suite.
- [examples/](examples/) — commitment and research example runs.

The two preserved source archives remain in artifacts/ as integrity-checked v0.1 snapshots, not as the whitelist of all future source files. CI verifies that every source, test, and example file contained in those snapshots remains present and byte-for-byte unchanged, while allowing new platform modules and tests to be added. Tests run against the visible files.

## Source acquisition (Phase C2)

The API registers a source and its durable acquisition job in one database transaction:

- `POST /cases/{case_id}/sources` accepts a `source_type`, `source_uri`, optional JSON `options`, and an optional idempotency key.
- `GET /cases/{case_id}/inputs/{input_id}/observations` returns per-resource acquisition outcomes, HTTP metadata, and artifact lineage.
- `GET /cases/{case_id}/inputs` includes registered source URLs and their current states.

The initial built-in adapters are `url` and `sitemap`. They are initial implementations, not a closed list: `SourceAdapterRegistry` accepts additional source types and supports replacing an adapter without changing the source-registration API or persistence model. HTTP URL normalization is attached to these built-in adapters; an extension can retain an opaque non-HTTP source reference or register its own `source_uri_normalizer`.

Network work runs in the database-backed worker, not in the API request. Configure the worker with `CEE_JOB_HANDLERS_MODULE=cee.acquisition.handlers:register_handlers`, `CEE_DATABASE_URL`, and the same `CEE_ARTIFACT_ROOT` used by the API. Optional extension modules can be loaded in both processes through `CEE_ACQUISITION_ADAPTER_MODULES` (comma-separated Python modules exposing `register_adapters(registry, service)`). The worker continues to use the existing lease, retry, and cancellation behavior; no additional queue service is required.

Runtime network settings are configurable through `CEE_ACQUISITION_TIMEOUT_SECONDS`, `CEE_ACQUISITION_MAX_REDIRECTS`, `CEE_ACQUISITION_ALLOWED_PORTS`, and `CEE_ACQUISITION_MAX_ATTEMPTS_CEILING` (default ports are HTTP 80 and HTTPS 443; additional ports and retry ceilings can be explicitly configured). The default and maximum page, Sitemap, nesting, resource-byte, and per-host request limits are configurable with the `CEE_ACQUISITION_*` environment variables. The per-source `max_requests_per_host` value is stored with the registered source options and counts redirect hops as requests; completed page acquisitions are checkpointed in source observations and skipped on retries of the same source input. Callers can tune each registered source through its `options` object within those server ceilings.

For Sitemap sources, a domain-root URL discovers declared Sitemap locations from `robots.txt`; the platform does not guess an alternate Sitemap URL when none is advertised. Explicit Sitemap URLs and nested Sitemap indexes are supported. Sitemap-discovered pages observe robots rules by default. A directly submitted URL is fetched as the user's explicit request and is not treated as a crawl.

The acquisition client resolves hosts before connecting, rejects non-public IP destinations, pins the validated address for the connection, revalidates every redirect, enforces configured byte and traversal limits, and does not use ambient HTTP proxies. Domain scope, page/Sitemap counts, nesting depth, robots handling, and per-resource byte limits are provided as source options subject to server-configured ceilings. Failed or blocked resources remain visible as observations; a failed source is not silently replaced with another source.

Fetched bytes are stored unchanged with SHA-256, source URI, redirect metadata, and parent-artifact lineage. Acquisition and extraction remain separate stages: C2 preserves the captured bytes; Phase D reads a verified source artifact and writes a separately hashed, source-located extraction result.

## Source-located extraction (Phase D)

Phase D runs format-aware extraction as a durable worker stage over each original/acquired source observation. The original artifact remains unchanged. The extraction result is stored as a separately hashed child artifact whose parent points to the original source artifact.

Built-in adapters cover PDF, DOCX, XLSX, CSV, HTML, TXT, and JSON, plus optional Tesseract OCR. Every segment has an explicit locator_type and locator. OCR output is separately labeled with text_provenance=ocr and per-page/frame confidence diagnostics; the confidence value is an engine diagnostic, not a calibrated probability.

Every result records:
- extraction_id: identity of this extraction result;
- source_id: Phase C upload/acquisition observation that identifies where the source came from;
- source artifact ID and SHA-256;
- extractor code version, composite extractor_version, and actual parser/runtime dependency versions.

Two Phase C source observations that resolve to identical bytes retain separate source IDs and extraction identities. Local file uploads create file_upload source observations in the same database transaction as the artifact/input link. Historical uploads receive a deterministic source-observation backfill when first queued for extraction.

- POST /cases/{case_id}/inputs/{input_id}/extractions — enqueue jobs.
- GET /cases/{case_id}/inputs/{input_id}/extractions — inspect outcomes, Phase C source_id, extraction_id, parser versions, and artifact lineage.
- GET /cases/{case_id}/artifacts/{artifact_id}/content — retrieve the verified result package.

Install the backend parsers with:

~~~bash
python -m pip install -e ".[backend,extraction]"
~~~

For OCR, install:

~~~bash
python -m pip install -e ".[backend,extraction,ocr]"
~~~

The Tesseract executable and language data must also be installed on the worker host. The actual engine version is saved in each OCR result.

See [Phase D Extraction Implementation](docs/PHASE_D_EXTRACTION_IMPLEMENTATION.md) for the result contract and runtime behavior, and [Extraction Dependency and License Review](docs/EXTRACTION_DEPENDENCY_LICENSES.md) for the parser/OCR license review. The current PDF path uses pdfplumber and pdfminer.six, not PyMuPDF. A complete SBOM/license scan from the exact release image remains a commercial-release task.

Extraction does not normalize values, admit/review evidence, approve relationships, adjudicate claims, or execute a profile; those remain later platform stages.

## Core records

- **C0 — Frozen Commitment:** the approved, immutable version of what is required.
- **E[] — Evidence Registry:** immutable source artifacts and their provenance.
- **S[] — Normalized Signals:** append-only, reviewed event records derived from evidence.
- **V — Deterministic Assessment:** a reproducible result for one C0 version and one explicit as_of cutoff.

## Multi-profile structure

- commitment.quantity_threshold: implemented commitment evaluator.
- research.claim_source_review: experimental research claim-to-source matcher.
- historical.juncture_attention: reference-only profile metadata for the frozen Obama-juncture case study; not executable product code.
- accounting.audit_reconciliation, organization.project_evidence_review, and procurement.supplier_delivery_ratio: planned profiles / capabilities; not implemented in v0.1.

All executable profiles emit a common hash-sealed assessment envelope; reference-only profiles remain non-executable. Profile-specific result vocabularies are not collapsed into one generic verdict. See [Platform Architecture](docs/PLATFORM_ARCHITECTURE_v0.1.md) and [Research Profile](docs/RESEARCH_PROFILE_v0.1.md).

## Deterministic matching contracts

The shared backend also contains a versioned exact-record matching contract engine. Contracts support a draft/edit/approve/freeze lifecycle, immutable revisions, explicit source-field bindings, exact keys, one-to-one ambiguity handling, tenant-scoped runs, and replayable result hashes. The initial academic-thesis and legally certified accountant templates are illustrative data mappings, not official university or professional-register standards. The engine compares supplied records; it does not certify awards, licences, identities, or professional fitness. See [Deterministic Matching Contract Engine v1](docs/MATCHING_CONTRACT_ENGINE_V1.md).

## Non-negotiable invariants

1. judge() has no model, network, system-clock, filesystem, or mutation access.
2. The model may propose a CommitmentDraft; a human must approve it before it becomes C0.
3. No missing event is interpreted as non-execution without an explicitly approved Evidence Coverage Contract.
4. A blocker is not accepted without evidence of occurrence, criterion relevance, and a supported causal link.
5. An amendment creates a new C0 version; the prior version is never overwritten.
6. Every accepted and rejected item, including INSUFFICIENT, is auditable and reproducible.
7. A hash chain detects some forms of alteration but is not, by itself, proof against an administrator who can rewrite the whole store.
8. Obama-juncture remains a separate frozen case study; its results are not proof of commercial generalization.
9. A hash is not encryption, authorship proof, or proof that the document's claims are true.
10. A discrepancy is an item for review, not an automatic fraud, legal, medical, or audit conclusion.

## Normative documents

- [Product Contract](docs/PRODUCT_CONTRACT_v0.1.md)
- [Domain Model](docs/DOMAIN_MODEL_v0.1.md)
- [Judgment Truth Table](docs/JUDGMENT_TRUTH_TABLE_v0.1.md)
- [Decision Log](docs/DECISION_LOG.md)
- [Acceptance Matrix](docs/ACCEPTANCE_MATRIX_v0.1.md)
- [Product Portfolio and Roadmap](docs/PRODUCT_PORTFOLIO_AND_ROADMAP_v0.1.md)
- [Implementation Status](docs/IMPLEMENTATION_STATUS_v0.1.md)
- [Current Platform Execution Report and Checklist](docs/CEE_PLATFORM_EXECUTION_REPORT_v2.md)
- [Platform Architecture](docs/PLATFORM_ARCHITECTURE_v0.1.md)
- [Research Profile](docs/RESEARCH_PROFILE_v0.1.md)
- [Deterministic Matching Contract Engine v1](docs/MATCHING_CONTRACT_ENGINE_V1.md)

The Decision Log and Judgment Truth Table are the canonical v0.1 contract files. CI verifies the packaged source snapshot and the visible Python implementation; any contract change must update its normative source intentionally, with a matching ruleset/test review.

## Run locally

~~~bash
python -m venv .venv
. .venv/bin/activate
python -m pip install -e .
PYTHONPATH=src:tests python -m unittest discover -s tests -v
PYTHONPATH=src python examples/minimal_assessment.py
PYTHONPATH=src python examples/research_source_review.py
~~~

The main baseline at commit `1ec3a534844c71d5a49e7a3e201156a5c4cffa5d` passed **100 automated unit tests** and **19 MySQL/API integration tests**; the React/TypeScript production build also passed. PR #11 adds the service-level storage-write-failure test; its code commit `a66292f8902d3fa62551646988baacf56c690e50` passed **100 unit tests** and **20 MySQL/API integration tests** (MySQL workflow `48922484371`). The follow-up documentation verification checkpoint `c265eda4b574c7b12df049f18f23f43369fb5a12` also passed **100 unit tests** (Kernel workflow `48922661932`) and **20 MySQL/API integration tests** (workflow `48922661956`). The MySQL workflow uses an ephemeral MySQL 8.4 service; it is not a deployed production database. The sample commitment example prints a deterministic assessment including primary_status and verdict_hash. Example data is synthetic, not a benchmark or customer verification result.

## Percentage semantics

A lexical coverage percentage is not a confidence probability or a truth score. Obama-juncture reported one record at 0.692 (69.2%) lexical overlap; its v2 detector metrics were separate. The research profile records lexical coverage as an integer permille value, preserves missing terms/numeric anchors, and explicitly leaves semantic entailment unresolved.

## Release gate

The current file-intake path is a development-only vertical slice, not a production release. Production authentication and tenant membership, remote object storage, multi-file and structured intake, URL/Sitemap acquisition, document parsing, extraction, evidence review, durable worker/job execution, complete profile orchestration, result export/replay, operational backup/restore, and independent adjudication remain future work. Tenant-scoped file API behavior is tested using an injected trusted RequestContext; this is not proof of a production identity provider. The research profile remains experimental, and each future domain profile requires separate review. Obama-juncture remains frozen; only explicitly reviewed generic patterns may be reused.

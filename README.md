# Commitment Evidence Engine

**Status:** v0.1 commitment kernel plus experimental multi-profile platform foundation  
**Working name:** Commitment Evidence Engine (CEE)

CEE is a deterministic evidence and assessment platform. It helps professionals and organizations reconcile claims with the records and evidence that support them, identify discrepancies and missing support, and preserve the source and calculation behind each result.

> Freeze the commitment. Preserve the evidence. Normalize events explicitly. Judge deterministically. Make uncertainty visible.

## Product direction

The first commercial validation target is an **Accounting Evidence Reconciliation Workbench** for legally recognized accountants, statutory auditors, forensic accountants, and audit firms. Its first scope is structured reconciliation across contracts / purchase orders, invoices, delivery and acceptance records, supplier statements, credit notes, payments, and accounting entries. It produces traceable exceptions for professional review; it is not a ledger, ERP, autonomous audit opinion, or fraud verdict.

Other product directions include experimental research source review, multi-party evidence review for civil-society projects, and a narrow supplier delivery/acceptance ratio. CEE will not build warehouse or inventory management software. Credential verification, legal archive search, healthcare/insurance claim review, and advanced origin-controlled cryptographic evidence packages are recorded as future opportunities, not current capabilities.

See [Product Portfolio and Roadmap](docs/PRODUCT_PORTFOLIO_AND_ROADMAP_v0.1.md) for target customers, example workflows, scope boundaries, exclusions, and the roadmap.

## Current scope

This repository contains the v0.1 commitment contract and a dependency-free Python kernel, plus the first shared contracts for a multi-profile platform. A project chooses a versioned domain profile; profiles share provenance, source-state, canonical hashing, result envelopes, and reporting while retaining separate decision semantics. The commitment profile remains unchanged. The experimental research profile currently performs lexical and numeric-anchor comparison only. This is not a production release: profile-specific domain review, ingestion, source verification, and broader acceptance checks remain open.

## Reviewable source code

The implementation is checked in as ordinary Python files and is directly inspectable:

- [src/cee/schema.py](src/cee/schema.py) — immutable domain records, validation, canonical serialization, and hashes.
- [src/cee/judge.py](src/cee/judge.py) — pure deterministic C0/E/S/V assessment.
- [src/cee/platform.py](src/cee/platform.py) — shared assessment envelope, profile registry, and source outcomes.
- [src/cee/profiles/](src/cee/profiles/) — commitment and experimental research adapters.
- [tests/](tests/) — the executable regression suite.
- [examples/](examples/) — commitment and research example runs.

The two preserved source archives remain in artifacts/ as integrity-checked v0.1 snapshots, not as the whitelist of all future source files. CI verifies that every source, test, and example file contained in those snapshots remains present and byte-for-byte unchanged, while allowing new platform modules and tests to be added. Tests run against the visible files.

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
- [Platform Architecture](docs/PLATFORM_ARCHITECTURE_v0.1.md)
- [Research Profile](docs/RESEARCH_PROFILE_v0.1.md)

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

The suite contains **78 automated unit tests**. The sample commitment example prints a full deterministic assessment including primary_status and verdict_hash. Example data is synthetic; it is not a benchmark or a customer verification result.

## Percentage semantics

A lexical coverage percentage is not a confidence probability or a truth score. Obama-juncture reported one record at 0.692 (69.2%) lexical overlap; its v2 detector metrics were separate. The research profile records lexical coverage as an integer permille value, preserves missing terms/numeric anchors, and explicitly leaves semantic entailment unresolved.

## Release gate

The prototype and experimental research profile are not ready for production or commercial use. Source ingestion, citation metadata checks, document parsing, dataset integrity, reproducible statistical reruns, method review, API/UI, tenant isolation, durable ledger, and independent adjudication remain future work. The v0.1 commitment truth table and each future domain profile require separate review. Obama-juncture remains frozen; only explicitly reviewed generic patterns may be reused.

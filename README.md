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

## Reading order

1. [Product Portfolio and Roadmap](docs/PRODUCT_PORTFOLIO_AND_ROADMAP_v0.1.md)
2. [Product Contract](docs/PRODUCT_CONTRACT_v0.1.md)
3. [Domain Model](docs/DOMAIN_MODEL_v0.1.md)
4. [Judgment Truth Table](docs/JUDGMENT_TRUTH_TABLE_v0.1.md)
5. [Acceptance Matrix](docs/ACCEPTANCE_MATRIX_v0.1.md)
6. [Decision Log](docs/DECISION_LOG.md)
7. [Implementation Status](docs/IMPLEMENTATION_STATUS_v0.1.md)
8. [Platform Architecture](docs/PLATFORM_ARCHITECTURE_v0.1.md)
9. [Research Profile](docs/RESEARCH_PROFILE_v0.1.md)

## Source packages

The executable snapshot is distributed as a verified core archive plus a verified multi-profile overlay. Extract them in this order:

~~~bash
mkdir -p .cee-source
tar -xJf artifacts/cee-kernel-source.tar.xz -C .cee-source
tar -xJf artifacts/cee-multiprofile-overlay.tar.xz -C .cee-source
~~~

- Core archive SHA-256: 3ce1f773eef0993d13e565d84723789c4006214981a169e16f1eea292b3142c0
- Multi-profile overlay SHA-256: 4c0e642bba27189711d86b8cae272d9bf42a022b2f96b67c29165ca5b9df3b79

Run both profile examples:

~~~bash
PYTHONPATH=.cee-source/src python .cee-source/examples/minimal_assessment.py
PYTHONPATH=.cee-source/src python .cee-source/examples/research_source_review.py
~~~

Run the tests:

~~~bash
PYTHONPATH=.cee-source/src:.cee-source/tests python -m unittest discover -s .cee-source/tests -v
~~~

The combined snapshot contains 78 automated unit tests. The separate commitment acceptance matrix defines 35 broader release checks; not all are implemented yet. The experimental research matcher has its own focused contract tests and does not claim thesis validation.

## Percentage semantics

A lexical coverage percentage is not a confidence probability or a truth score. Obama-juncture reported one record at 0.692 (69.2%) lexical overlap; its v2 detector metrics were separate. The research profile records lexical coverage as an integer permille value, preserves missing terms/numeric anchors, and explicitly leaves semantic entailment unresolved.

## Release gate

The prototype and experimental research profile are not ready for production or commercial use. Source ingestion, citation metadata checks, document parsing, dataset integrity, reproducible statistical reruns, method review, API/UI, tenant isolation, durable ledger, and independent adjudication remain future work. The v0.1 commitment truth table and each future domain profile require separate review. Obama-juncture remains frozen; only explicitly reviewed generic patterns may be reused.

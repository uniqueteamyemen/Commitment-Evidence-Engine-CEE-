# Commitment Evidence Engine

**Status:** v0.1 specification plus executable kernel prototype — pending domain sign-off
**Working name:** Commitment Evidence Engine (CEE)

CEE is a deterministic assurance kernel that evaluates a frozen commitment against admitted, time-bounded evidence. It preserves the distinction between the commitment, raw evidence, normalized events, and the resulting assessment.

> Freeze the commitment. Preserve the evidence. Normalize events explicitly. Judge deterministically. Make uncertainty visible.

## Current scope

This repository contains the v0.1 contract set and a dependency-free Python kernel prototype. The prototype implements strict domain records, one precisely defined `quantity_threshold` criterion, canonical hashing, and a pure deterministic `judge()` function. It is not a production release: the product contract, truth table, and unimplemented acceptance checks still require domain review. Other criterion families remain disabled until separately specified and versioned. Document ingestion, general-purpose commitment extraction, external evidence discovery, a user interface, database deployment, and multi-agent orchestration are out of scope for this phase.

## Core records

- **C0 — Frozen Commitment:** the approved, immutable version of what is required.
- **E[] — Evidence Registry:** immutable source artifacts and their provenance.
- **S[] — Normalized Signals:** append-only, reviewed event records derived from evidence.
- **V — Deterministic Assessment:** a reproducible result for one C0 version and one explicit `as_of` cutoff.

## Non-negotiable invariants

1. `judge()` has no model, network, system-clock, filesystem, or mutation access.
2. The model may propose a `CommitmentDraft`; a human must approve it before it becomes C0.
3. No missing event is interpreted as non-execution without an explicitly approved Evidence Coverage Contract.
4. A blocker is not accepted without evidence of occurrence, criterion relevance, and a supported causal link.
5. An amendment creates a new C0 version; the prior version is never overwritten.
6. Every accepted and rejected item, including `INSUFFICIENT`, is auditable and reproducible.
7. A hash chain detects some forms of alteration but is not, by itself, proof against an administrator who can rewrite the whole store.
8. Obama-juncture data is regression material only, not proof of commercial generalization.

## Reading order

1. [`docs/PRODUCT_CONTRACT_v0.1.md`](docs/PRODUCT_CONTRACT_v0.1.md)
2. [`docs/DOMAIN_MODEL_v0.1.md`](docs/DOMAIN_MODEL_v0.1.md)
3. [`docs/JUDGMENT_TRUTH_TABLE_v0.1.md``](docs/JUDGEMENT_TRUTH_TABLE_v0.1.md)
4. [`docs/ACCEPTANCE_MATRIX_v0.1.md``](docs/ACCEPTANCE_MATRIX_v0.1.md)
5. [`docs/DECISION_LOG.md`](docs/DECISION_LOG.md)
6. [`docs/IMPLEMENTATION_STATUS_v0.1.md`](docs/IMPLEMENTATION_STATUS_v0.1.md)

## Run the kernel

Run a synthetic end-to-end assessment:

```bash
PYTHONPATH=src python examples/minimal_assessment.py
```

Run the automated tests:

```bash
PYTHONPATH=src:tests python -m unittest discover -s tests -v
```

The current prototype contains 49 automated unit tests. The separate acceptance matrix defines 35 broader release checks; not all of these checks are implemented yet, notably the privileged-writer threat-model and the real Obama-juncture fixture boundary checks.

## Release gate

The prototype is not ready for production or merge approval until the v0.1 contract and truth table are reviewed for domain correctness, unresolved acceptance checks are mapped to tests, and the historical regression fixture boundary is enforced. The first commercial validation dataset must be synthetic or de-identified and independently reviewed. Obama historic fixtures remain regression-only.


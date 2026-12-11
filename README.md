# Commitment Evidence Engine (CEE)

**Version:** v0.1 foundation and deterministic kernel prototype  
**Status:** prototype; domain and production sign-off remain open.

CEE is an evidence-first, deterministic engine for assessing whether a frozen commitment is supported by admitted evidence at an explicit point in time.

> Freeze the commitment. Preserve raw evidence. Normalize signals separately. Judge deterministically. Make uncertainty visible.

## Domain separation

- **C0 — Frozen Commitment:** an approved, immutable, versioned commitment.
- **E[] — Evidence Registry:** source artifacts, hashes, provenance, source locators, and separate timestamps.
- **S[] — Normalized Signals:** typed, reviewed events explicitly linked to evidence and one C0 version.
- **V — Deterministic Assessment:** reproducible output for a specific C0, visible evidence/signals, coverage contract, `as_of`, and ruleset version.

The assessment retains four independent dimensions: `commitment_state`, `execution_state`, `blocker_attribution`, and `timing_state`. Evidence coverage is a separate admissibility gate, not a fifth truth dimension.

## Non-negotiable invariants

1. The judge has no model, network, system clock, filesystem, or mutation access.
2. A model may propose a CommitmentDraft only; a human reviewer approves C0.
3. Missing evidence is not proof of non-execution.
4. A blocker requires evidenced occurrence, criterion/scope relevance, temporal overlap, and reviewed causal linkage.
5. Partial execution and a blocker may coexist.
6. Completion before due remains FULFILLED.
7. Unknown or pending signals remain visible; they are never silently discarded.
8. The engine does not infer abandonment, fraud, dishonesty, negligence, motive, or culpability.
9. SHA-256 provides content identity, not proof of source truth or trusted capture time.
10. Obama-juncture remains a separate, closed case study. Its material is regression-only, never commercial validation or a runtime dependency.

## v0.1 executable scope

The kernel implements one closed criterion: positive-integer `quantity_threshold` with an exact unit code, scope ID, bounded interval, and explicit comparator. No free-text criterion is executable; no implicit unit conversion or binary float is allowed.

## Source package

The exact source tree, examples, and automated tests are stored in [the v0.1 kernel source archive](artifacts/cee-kernel-source.tar.xz). The archive SHA-256 is:

```text
3ce1f773eef0993d13e565d84723789c4006214981a169e16f1eea292b3142c0
```

Extract and test without overwriting repository-level documentation:

```bash
mkdir -p .cee-source
tar -xJf artifacts/cee-kernel-source.tar.xz -C .cee-source
PYTHONPATH=.cee-source/src python .cee-source/examples/minimal_assessment.py
PYTHONPATH=.cee-source/src:.cee-source/tests python -m unittest discover -s .cee-source/tests -v
```

The local prototype verification recorded 49 passing unit tests and a synthetic 5,000/5,000 FULFILLED scenario. Those are local prototype results; they are not a GitHub Actions run or production certification.

## Reading order

1. [Product Contract](docs/PRODUCT_CONTRACT_v0.1.md)
2. [Domain Model](docs/DOMAIN_MODEL_v0.1.md)
3. [Judgment Truth Table](docs/JUDGMENT_TRUTH_TABLE_v0.1.md)
4. [Acceptance Matrix](docs/ACCEPTANCE_MATRIX_v0.1.md)
5. [Architecture Decision Log](docs/DECISION_LOG.md)
6. [Implementation Status](docs/IMPLEMENTATION_STATUS_v0.1.md)

## Release boundary

This repository is a deterministic kernel prototype, not a production assurance product. A stronger independently verifiable evidence-coverage contract, persistent append-only ledger and replay bundle, trusted time anchoring, privileged-writer threat review, and independently reviewed de-identified commercial validation remain release blockers. No UI, database, ingestion platform, extraction model, or multi-agent runtime is included in v0.1.

## License

All rights reserved. No open-source license has been granted.

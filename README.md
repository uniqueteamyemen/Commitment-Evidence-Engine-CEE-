# Commitment Evidence Engine (CEE)

A deterministic, evidence-first engine for assessing whether a frozen commitment is supported by admitted evidence at a specified point in time.

## Core rule

**Freeze the commitment. Preserve raw evidence. Normalize signals separately. Compute assessments deterministically.**

The judgment path is pure: no language model, network access, system clock, or external mutation. LLMs may propose drafts during extraction only; a human reviewer must approve a draft before it becomes a frozen commitment (C0).

## Domain objects

- **C0 — Frozen Commitment:** immutable, versioned commitment record.
- **E — Evidence Registry:** source artifacts, provenance, capture/observation/publication times, hashes, and source locations.
- **S — Normalized Signals:** append-only, evidence-linked events with explicit admission/quarantine state.
- **V — Deterministic Assessment:** reproducible assessment for an explicit `as_of` and ruleset version.

Four independent assessment dimensions are retained: `commitment_state`, `execution_state`, `blocker_attribution`, and `timing_state`. Evidence coverage is a separate admissibility gate; it is not a fifth competing truth dimension.

## Safety invariants

- Missing evidence is not proof of non-execution.
- A blocker is not attributable without evidence of occurrence, scope relevance, and a supported temporal/causal link.
- Partial execution and blockers may coexist.
- Completion before the due date remains completion.
- Later evidence cannot silently rewrite an earlier `as_of` assessment.
- Unknown signals are quarantined visibly, never silently discarded.
- No assessment may infer fraud, intent, negligence, or culpability.
- Every accepted and insufficient assessment is reproducible and carries hashes, missing items, and conflicts.

## Repository status

This repository is initialized as the remote home for the CEE foundation. The first implementation tranche is being added on a dedicated branch for review. This is a prototype, not a production assurance product.

## Planned first executable scope

The first criterion implementation is bounded to measurable quantity commitments. Additional criterion types must be introduced through versioned contract changes and acceptance cases; no free-form criterion text is executable.

## Prior research boundary

`Obama-juncture` remains a separate, closed case-study repository. Its material may later be adapted as explicitly labeled regression fixtures; it is not imported as commercial validation or as a runtime dependency.

## License

No license has been granted yet. All rights reserved unless a license file is added.
# v0.1 — deterministic decision truth table

This document is normative for the initial quantity-threshold kernel. The primary status never replaces the four independent dimensions or the coverage result.

## Primary status values

`NOT_DUE`, `OPEN`, `IN_PROGRESS`, `FULFILLED`, `PARTIALLY_FULFILLED`, `OVERDUE_UNVERIFIED`, `BLOCKED`, `SUSPENDED`, `WITHDRAWN`, `SUPERSEDED`, `DISPUTED`, `INSUFFICIENT`.

`ABANDONED` is excluded: it implies intent. No engine status may infer fraud, dishonesty, negligence, or culpability.

## Precedence and semantics

1. Invalid C0, unsupported criterion or missing mandatory ruleset: `INSUFFICIENT` with explicit reasons.
2. Material commitment/evidence conflict: `DISPUTED`, preserving both evidence chains.
3. A visible, admitted withdrawal or active suspension changes lifecycle status but never erases historical execution.
4. Proven completion takes priority over not-due. Completion before due is `FULFILLED` with `timing_state=not_due`.
5. Proven progress below target is `PARTIALLY_FULFILLED`; a blocker is a separate dimension and may coexist.
6. A verified blocker may yield `BLOCKED` only for an unfulfilled portion and only when occurrence, criterion/scope relevance, temporal overlap, and reviewed causal linkage are all evidenced.
7. A visible successor C0 supersedes the old version only from the successor's valid-time boundary and knowledge visibility. A historical assessment before successor visibility remains unchanged.
8. No execution record never implies `not_started`. Without an approved, bounded, complete coverage contract, return `INSUFFICIENT` or `OVERDUE_UNVERIFIED` as appropriate.
9. Even with complete coverage, the inference is bounded to named sources, scope, record classes, and interval. It does not assert universal non-occurrence.
10. Unknown or pending signals remain visible in `missing[]` / `conflicts[]`, but do not silently influence execution totals.

## Four dimensions

- `commitment_state`: verified / unverified / disputed / superseded / withdrawn.
- `execution_state`: not_observed / started / partial / completed / reversed / unknown.
- `blocker_attribution`: obligor / third_party / shared / force_majeure / unattributed / unknown.
- `timing_state`: not_due / due_open / overdue / suspended / unknown.

Evidence coverage is a separate admissibility gate, not a fifth truth dimension.

## Determinism contract

`judge(C0, E[], S[], coverage, as_of, ruleset_version)` must not call the system clock, model, network, filesystem, or external mutation. All times are explicit. All numbers in the first criterion are positive integers. No implicit unit conversion or floating-point quantity is allowed. Canonical input and output hashes must be stable for identical inputs.
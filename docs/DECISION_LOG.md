# Architecture Decision Log

ADR-001 — Independent repository.
CEE is a new independent codebase. Obama-juncture remains closed and frozen. PayLock, CHAOS-GOV and SSDD are references, not runtime dependencies.

ADR-002 — Four record classes.
C0, E, S and V are separate. A raw artifact is not a normalized signal, and neither is a verdict.

ADR-003 — Pure deterministic judge.
No model, network, clock, filesystem, or mutation inside `judge()` . Time and rules are explicit inputs.

ADR-004 — Human approval for C0.
An LLM may propose a structured draft only. Only an authorized reviewer can approve and freeze C0.

ADR-005 — Evidence coverage is an admissibility gate.
Missing records cannot establish non-execution unless a reviewed, bounded source/period/scope coverage contract applies.

 ADR-006 — Blocker needs causal link.
A blocker requires occurrence, criterion relevance, temporal overlap, and reviewed causal support. A third-party event alone does not prove obstruction.

ADR-007 — No intent inference.
Abandoned, fraud, negligence, and motive are not kernel outputs.

ADR-008 — Exact numeric semantics.
Integers for quantities, no implicit unit conversion, no binary floats. Qs32.32 is not mandatory.

 ADR-009 — Obama-juncture fixture boundary.
Any Obama-juncture material is separate regression-only material, not commercial validation.

ADR-010 — Closed criteria DSL.
vm.1 executable scope is only a positive integer quantity threshold with exact unit, scope and interval. Free-text criteria are not executable.

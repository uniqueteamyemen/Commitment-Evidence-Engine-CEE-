# Architecture Decision Log

ADR-001 — Independent repository.
CEE is a new independent codebase. Obama-juncture remains closed and frozen. PayLock, CHAOS-GOV and SSDD are references, not runtime dependencies.

ADR-002 — Four record classes.
C0, E, S and V are separate. A raw artifact is not a normalized signal, and neither is a verdict.

ADR-003 — Pure deterministic judge.
No model, network, clock, filesystem, or mutation inside judge(). Time and rules are explicit inputs.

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
v0.1 executable scope is only a positive integer quantity threshold with exact unit, scope and interval. Free-text criteria are not executable.

ADR-011 — One platform, domain-specific profiles.
All commercial use cases remain profiles or workflows in the same CEE repository/package. Shared evidence/provenance/replay contracts do not force different domains into one verdict vocabulary.

ADR-012 — Accountant-first commercial validation.
The first commercial validation target is legally recognized accountants, statutory auditors, forensic accountants, and audit firms. Initial scope is structured transaction-evidence reconciliation and explainable exceptions. CEE is not a general ledger, ERP, autonomous auditor, fraud adjudicator, or replacement for professional judgment.

ADR-013 — Multi-party project evidence.
Civil-society and funded-project workflows support a variable number of participants, each with explicit role and attributable submissions. A common case may involve a commissioning organization, an implementer, and an intermediary; the system is not hard-coded to exactly three parties. Participant authorization and tenant management belong above the deterministic kernel.

ADR-014 — Supplier ratios only; no warehouse product.
Warehouse management, inventory control, stocktaking, and manufacturing execution are excluded. The retained scope is arithmetic for contracted, delivered, and accepted supplier quantities. Delivery and acceptance ratios are distinct; neither is a general supplier trust score. This does not alter the v0.1 commitment truth table.

ADR-015 — Advanced cryptographic evidence packages deferred.
Current SHA-256 use is for integrity/reproducibility, not encryption or proof of authorship/truth. A future encrypted evidence package inspired by prior separate PayLock work must be bound to the original party registered in the request; opening must verify that origin identity. This is a roadmap item only. PayLock remains a separate codebase and runtime; no code dependency is introduced by this decision.

ADR-016 — Domain opportunities require authoritative sources and human boundaries.
Credential verification, legal archive lookup, and healthcare/insurance claim consistency remain future candidates until an authoritative access route, privacy requirements, and domain-specific acceptance tests exist. CEE does not autonomously issue legal, medical, or audit conclusions.

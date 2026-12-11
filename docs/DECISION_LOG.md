# Architecture Decision Log

## ADR-001 — Independent product repository

**Decision:** CEE is a new independent project. Obama-juncture remains closed and frozen; PayLock, CHAOS-GOV, and SSDD are reference sources, not runtime dependencies.

**Reason:** Reuse design patterns and regression fixtures without coupling distinct domain contracts or reopening finalized research repositories.

## ADR-002 — Four records, not three

**Decision:** Keep C0 (commitment), E (raw evidence), S (normalized signals), and V (assessment) separate.

**Reason:** One document can produce several evidence items and signals; evidence may support or contradict signals; the judgment must remain traceable to all inputs.

## ADR-003 — Pure deterministic judge

**Decision:** No LLM, network, system clock, filesystem, or external mutation inside `judge()`.

**Reason:** The same explicit inputs must always produce the same assessment and digest.

## ADR-004 — Human-approved commitment freeze

**Decision:** An LLM may propose `CommitmentDraft`; only an authorized human may approve and freeze C0.

**Reason:** Extraction is fallible and cannot define the obligation by itself.

## ADR-005 — Evidence coverage is a gate

**Decision:** Missing evidence is not evidence of non-execution unless a reviewed coverage contract bounds the source population, time interval, and scope.

**Reason:** Avoid false conclusions from incomplete, unavailable, or fragmented records.

## ADR-006 — Blocker requires causality

**Decision:** A blocker requires evidence of occurrence, criterion relevance, temporal overlap, and a reviewed causal link. Attribution is reported separately.

**Reason:** A coincident law, policy, crisis, or third-party event is not proof that it prevented a specific action.

## ADR-007 — No abandonment inference

**Decision:** `ABANDONED` is excluded from the kernel status vocabulary.

**Reason:** It implies intent not established by the four state dimensions and evidence contract.

## ADR-008 — Exact numeric semantics, not mandatory Q32.32

**Decision:** Use integers, integer minor currency units, and exact decimal/rational representations with explicit comparison and rounding rules. Q32.32 is not mandatory.

**Reason:** The initial product performs typed comparisons, not continuous simulation. A second implementation is deferred until Python golden vectors are stable.

## ADR-009 — Historical Obama data is regression-only

**Decision:** Obama-juncture cases are test fixtures for lifecycle, chronology, and no-look-ahead behavior only.

**Reason:** The records do not constitute six fully specified commercial commitments or prove commercial generalization. The Guantánamo/NDAA example is not accepted as causal obstruction of the original 2010 due date.

## ADR-010 — Hashes are not a complete tamper-proofing claim

**Decision:** Use canonical serialization, content digests, append-only records, and replay. Do not claim a local hash chain is tamper-proof against privileged rewriting.

**Reason:** An administrator capable of rewriting the entire store can recompute a local chain. Independent timestamping/anchoring and key controls are later hardening tasks.

## ADR-011 — Build the contract before runtime

**Decision:** The executable kernel in this repository is a review prototype. A production release or merge is blocked on review of the v0.1 product contract, domain model, truth table, criterion semantics, and acceptance matrix.

**Reason:** A deterministic implementation of an ambiguous domain rule is still wrong; coding must not freeze unresolved semantics by accident. Prototype tests are evidence about implementation consistency, not a substitute for domain sign-off.

## ADR-012 — C0 transitions are represented by C0 records

**Decision:** C0 issuance, amendment, and supersession are not duplicated as normalized signals. Supersession is derived only from a visible, approved successor C0 linked by `supersedes` and backed by its own admitted source evidence.

**Reason:** A signal label cannot prove that a successor commitment exists or that the old version has actually been replaced.

## ADR-013 — Signal admission requires an explicit review reference

**Decision:** Every non-pending normalized signal carries `review_decision_id`; blocker causality is bound to that same decision reference. Suspension/resume pairs use a stable `suspension_id`.

**Reason:** A bare status flag is not enough to reconstruct who approved an event or which lifecycle instance a resume closes.

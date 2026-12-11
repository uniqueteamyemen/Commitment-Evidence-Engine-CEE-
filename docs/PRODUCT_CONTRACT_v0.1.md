# Product and Kernel Contract — CEE v0.1

## 1. Purpose

CEE evaluates a reviewed commitment against admitted evidence visible at an explicit time. It reports what the evidence supports, what remains incomplete, what conflicts, and what cannot be determined. It does not infer intent, fraud, dishonesty, negligence, or legal culpability.

## 2. Record boundaries

The implementation must keep four record classes independent:

- **C0:** frozen, human-approved commitment version.
- **E[]:** raw evidence artifacts and provenance.
- **S[]:** reviewed, typed, append-only normalized signals linked to E and one C0 version.
- **V:** deterministic assessment for an explicit input set, ruleset, and `as_of`.

A raw document is not a signal. A signal is not a verdict. A verdict never replaces its supporting evidence.

## 3. Frozen commitment

C0 includes the verbatim statement, speaker, obligor, source identity and SHA-256, source locator, action object, typed criterion, scope, due condition, evidence profile, reviewer approval, and schema version.

Changing the obligation, target, scope, unit, or due condition creates a successor C0. A predecessor is never overwritten. Historical assessments continue to reference the exact C0 version visible at their `as_of` boundary.

## 4. Evidence record and time

Evidence records preserve the raw artifact or stable source record, SHA-256, source authority, exact locator, media type, review state, and distinct timestamps:

- event occurrence time;
- source publication time;
- first-observed time;
- capture time;
- registry-recorded time;
- review/admission time;
- assessment `as_of`.

A record not registered and admitted by `as_of` cannot silently enter that historical knowledge set. A timestamp inside a document is not proof of when the document was captured.

## 5. Normalized signals

Signals are typed, evidence-linked, tied to one C0 version, and reviewed. Unknown signal types remain quarantined and visible. An execution event has a stable idempotency key. Conflicting payloads for the same key become an explicit conflict; they are not double-counted.

## 6. Four dimensions and coverage gate

The independent dimensions are:

- `commitment_state`: verified, unverified, disputed, superseded, withdrawn;
- `execution_state`: not_observed, started, partial, completed, reversed, unknown;
- `blocker_attribution`: obligor, third_party, shared, force_majeure, unattributed, unknown;
- `timing_state`: not_due, due_open, overdue, suspended, unknown.

Evidence coverage is a separate admissibility gate. It bounds any inference from absence to named sources, record classes, scope, and time interval. It cannot establish universal non-occurrence. A completeness attestation is not accepted as self-proving merely because a field is populated; independent source-owner authority, review, known gaps, and an explicit watermark must be assessed.

## 7. Blocker rule

A blocker requires evidence of occurrence, relevance to the exact criterion and scope, temporal overlap with the affected unfulfilled interval, and a reviewed causal relationship. A third-party event alone does not establish obstruction. A blocker does not establish fault or intent.

## 8. Deterministic judge

The judge is a pure function over C0, E[], S[], coverage, explicit `as_of`, and ruleset version. It must not access a model, network, system clock, filesystem, or mutable external state. Identical canonical inputs must produce byte-identical canonical assessment output and hashes.

## 9. Initial criterion DSL

Only positive integer quantity threshold commitments are executable in v0.1. Every criterion fixes target quantity, canonical unit code, scope ID, bounded interval, and comparator. No implicit unit conversion, floating-point quantity, or free-text executable predicate is permitted.

## 10. Primary status semantics

The primary status is one of NOT_DUE, OPEN, IN_PROGRESS, FULFILLED, PARTIALLY_FULFILLED, OVERDUE_UNVERIFIED, BLOCKED, SUSPENDED, WITHDRAWN, SUPERSEDED, DISPUTED, or INSUFFICIENT. Four dimensions and coverage detail remain attached and are never collapsed into the primary status.

ABANDONED is excluded because it implies intent. Missing evidence does not establish not_started. Completion before due remains FULFILLED even while timing_state is not_due.

## 11. Model boundary

An LLM may propose a structured CommitmentDraft during extraction. The draft preserves source quotation, locator, model ID, prompt hash, and raw output hash. It cannot become C0 without an authorized human approval. No LLM may admit evidence, create an authoritative signal, or issue an assessment.

## 12. Scope exclusions

The v0.1 kernel does not include document ingestion, general-purpose extraction, web evidence discovery, UI, database deployment, tenancy, authentication, production ledger, external trusted timestamping, integrations, or multi-agent orchestration.

## 13. Release gate

Do not treat the prototype as production-ready until the coverage threat model, persistent ledger/replay, trusted time evidence, privileged-writer threat review, executable coverage of the acceptance matrix, and independent commercial validation are complete.

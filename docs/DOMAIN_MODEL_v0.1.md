# DOMAIN MODEL - CEE v0.1

# C0 - Frozen Commitment

An approved immutable version of one obligation. Keeps the verbatim statement, speaker and obligor identities, source digest and locator, action object, typed criterion, scope, due, evidence profile, approval reference and version. Changes create successor C0 versions.

## E - Evidence Registry

E contains the raw artifact (or invoced source record), content SHA-256, source authority metadata, locator, media type, review state, and timestamps. Keep event time, publication time, first observed, captured, recorded, and admission times separate.

## S - Normalized Signals

S records a typed event derived from one or more E records and explicitly linked to one C0 version. Signals are reviewed and append-only. Unknown signals are quarantined visibly. Deadlines are derived from as_of and not emitted as a signal.

## V - Deterministic Assessment

V is the pure, replayable output for a specific C0, evidence and signal visibility set, coverage contract, as_of, and ruleset. It records status, four dimensions, missing reasons, conflicts, references, input hash and verdict hash.

## Four dimensions

| Dimension | Purpose |
|---|---|
|commitment_state| Authenticity and lisoure of the obligation |
|execution_state| What admitted evidence supports about progress |
|blocker_attribution| Supported attribution of a verified blocker |
|timing_state| Relation of due condition to explicit as_of |

Testing coverage is a separate admissibility gate: it never replaces the four dimensions and never proves universal absence.

## Time model

Event occurrence, publication, first observation, capture, registry recording, review admission, and as_of are separate times. A record not registered by as_of is not visible to that historical assessment.

## Criterio v0.1

The only executable criterion is quantity_threshold: positive integer target, canonical unit code, one scope ID, bounded interval, and gte or eq comparator. No unit conversion is implicit.

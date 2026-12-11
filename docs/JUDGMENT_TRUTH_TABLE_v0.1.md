# Judgment Truth Table — v0.1

**Version:** `judge/0.1`  
**Status:** Normative draft for review

## 1. Purpose

This document defines how the deterministic judge converts a frozen commitment, admitted evidence, normalized signals, an optional Evidence Coverage Contract, an explicit `as_of`, and a ruleset version into a primary status and four independent dimensions.

The judge is not a probabilistic classifier. It does not infer intent or fill missing facts.

## 2. Required preconditions

The judge MUST apply these gates before evaluating the status table. Schema/type/semantic validation errors raised by the pre-validation layer reject the call and do not produce a V record. Reference gaps and admissibility failures discovered during assessment are represented in `missing[]`; material conflicts are represented in `conflicts[]`.

| Gate | Condition | Result |
|---|---|---|
| G0 — Integrity | C0, E, S, and coverage records pass schema, digest, and canonicalization checks | Invalid input raises a validation error; no V is emitted. Missing references discovered during assessment yield `INSUFFICIENT`; material collisions/disputes yield `DISPUTED` |
| G1 — Visibility | Only records with `recorded_at <= as_of` are eligible | Exclude later records; do not fail merely because later records exist |
| G2 — Admissibility | Only admitted evidence and admitted signals with valid links are eligible | Pending/rejected/quarantined records do not drive status and must be surfaced through deterministic reason codes |
| G3 — Commitment | C0 is approved and authenticity is verified | If unverified: `INSUFFICIENT`; if materially disputed: `DISPUTED` |
| G4 — Criterion | Criterion is one of the enabled typed forms and all required fields are present | Otherwise `INSUFFICIENT` |
| G5 — Temporal comparability | Evidence/signal times and C0 due time are comparable, timezone-aware values | Otherwise `INSUFFICIENT` for the affected determination |

A gate failure MUST include a machine-readable reason code and populate `missing[]` or `conflicts[]` as applicable.

## 3. Dimension derivation

### 3.1 commitment_state

| Value | Derivation |
|---|---|
| `verified` | Approved C0 authenticity is established and no material dispute is active |
| `unverified` | Required origin/authority/approval evidence is missing or insufficient |
| `disputed` | A material, unresolved conflict challenges the commitment's authenticity, meaning, scope, effective version, or an essential criterion result. A conflict is material only when admitted, directly in-scope, same-version, and period-aligned; any pre-approved source-precedence rule is applied deterministically first |
| `withdrawn` | An admitted, authorized withdrawal is visible by `as_of` |
| `superseded` | An approved, authentic successor C0 for the same `commitment_id` is supplied, visible by `as_of`, and its `supersedes` points to this version; its source evidence is admitted |

An amendment does not edit the old version. `amended` is represented by the successor relationship and the old version's `superseded` state. The successor's `approved_at` is its valid-time boundary; it affects assessments only after the successor is visible by `recorded_at <= as_of`. For an assessment after that visibility point, execution events at or after the successor approval boundary are not attributed to the old C0. Assessments whose `as_of` predates successor visibility remain unchanged.

### 3.2 execution_state

| Value | Derivation |
|---|---|
| `not_observed` | No qualifying admitted execution event is visible; this is not proof of non-execution |
| `started` | An admitted `execution_started` with the exact C0 unit/scope and an event time inside the criterion interval is visible and no later qualifying progress/completion/reversal changes the state |
| `partial` | For v0.1, the sum of admitted, unique, in-scope quantity events is greater than zero and below the target |
| `completed` | For v0.1, the sum of admitted, unique, in-scope quantity events is greater than or equal to the target |
| `reversed` | A qualifying completion/progress was later reversed by an admitted reversal event visible at `as_of` |
| `unknown` | Conflicting, malformed, or insufficient event data prevents reliable derivation |

### 3.3 blocker_attribution

| Value | Derivation |
|---|---|
| `obligor` | The source-backed blocker is attributable to the obligated party |
| `third_party` | A source-backed blocker is attributable to a distinct third party |
| `shared` | A reviewed finding explicitly supports joint material contribution by more than one party; two separate active blockers are not enough |
| `force_majeure` | Only where that classification is explicitly supported by an applicable authoritative/legal record; never inferred from an event label |
| `unattributed` | A blocker is evidenced and causally linked, but responsibility cannot be assigned |
| `unknown` | No admissible blocker attribution exists or evidence is insufficient |

### 3.4 timing_state

MVP due rules are explicit UTC date-times. Let `D` be the due timestamp and `T = as_of`.

| Value | Derivation |
|---|---|
| `not_due` | `T < D` |
| `due_open` | `T = D` (deadline instant; overdue begins strictly after it) |
| `overdue` | `T > D` |
| `suspended` | An admitted suspension is active at `T` and no admitted resume is visible after it |
| `unknown` | Due value is absent/invalid or cannot be evaluated |

A completed criterion remains `FULFILLED` even when `timing_state=not_due`. The status describes execution; timing is an independent dimension.

## 4. Primary status decision table

Rows are evaluated top to bottom. The first matching row sets `primary_status`; all four dimensions are still computed and returned when possible. Schema-invalid inputs are rejected before this table. Within a valid call, unresolved material conflicts take priority over missing information; missing information cannot be relabelled as a dispute, and a conflict cannot be silently resolved by a later status.

| Priority | Condition at `as_of` | Primary status | Required notes |
|---:|---|---|---|
| 1 | `conflicts[]` contains an unresolved material conflict | `DISPUTED` | Preserve both sides, sources, and conflict locator; conflict priority precedes missing information |
| 2 | `missing[]` is non-empty, C0 is not approved/verified, or a required input/reference is not visible or admitted | `INSUFFICIENT` | Name the exact missing field or evidence condition; do not fabricate dimensions |
| 3 | Full criterion is satisfied by admitted evidence visible at `as_of`, and no effective reversal invalidates that completion | `FULFILLED` | Takes precedence over `NOT_DUE`; lifecycle state is still reported separately |
| 4 | An authorized withdrawal is effective by `as_of`, and the commitment was not already fulfilled before withdrawal | `WITHDRAWN` | Preserve prior evidence and any historical execution facts |
| 5 | A separately supplied successor C0 is approved, authentic, same-commitment, visible by `as_of`, linked by `supersedes`, and its source evidence is admitted; this version was not already fulfilled before the successor `approved_at` valid-time boundary | `SUPERSEDED` | Assess successor separately; never infer supersession from a signal label |
| 6 | A suspension is active at `as_of`, and no full completion already satisfies the criterion | `SUSPENDED` | Timing dimension is `suspended`; preserve partial execution if any |
| 7 | The criterion is supported as partially satisfied, but not fully satisfied | `PARTIALLY_FULFILLED` | Remains primary even if a blocker also exists; report blocker separately |
| 8 | An active blocker is evidenced, criterion-linked, causally supported, and no partial/full completion has been established | `BLOCKED` | Include blocker interval, attribution, and causality evidence |
| 9 | Qualifying execution has started but does not yet satisfy the partial threshold, and no active blocker applies | `IN_PROGRESS` | Timing dimension may independently be `overdue` |
| 10 | No qualifying execution is observed and timing is `not_due` | `NOT_DUE` | `execution_state=not_observed`; do not infer non-execution |
| 11 | No qualifying execution is observed and timing is `due_open` | `OPEN` | `execution_state=not_observed`; deadline instant has been reached but not passed |
| 12 | `execution_state` is `not_observed` or `reversed` (with no qualifying remaining progress) and timing is `overdue` | `OVERDUE_UNVERIFIED` | This means completion is not verified, not that non-execution or intent is proven; a `started` state remains `IN_PROGRESS` with `timing_state=overdue` |
| 13 | None of the above applies because timing or another required dimension is unknown, or execution state is materially `unknown` | `INSUFFICIENT` | Name the exact missing field or evidence condition |

### Important interpretation

`OVERDUE_UNVERIFIED` is deliberately conservative. An approved Evidence Coverage Contract may strengthen the statement to: "No qualifying execution record was present in the specified certified source population and period." That does not automatically change the status to `ABANDONED` or prove intent. v0.1 does not introduce a general `NOT_PERFORMED` status.

## 5. Interaction table for difficult combinations

| Case | Execution evidence | Timing | Blocker | Expected primary status | Independent dimension output |
|---|---|---|---|---|---|
| A | Full criterion completed | Not due | None | `FULFILLED` | `timing_state=not_due` |
| B | Partial criterion satisfied | Overdue | Third-party blocker proven for remainder | `PARTIALLY_FULFILLED` | `blocker_attribution=third_party`, `timing_state=overdue` |
| C | No execution observed | Overdue | No valid blocker | `OVERDUE_UNVERIFIED` | `execution_state=not_observed` |
| D | No execution observed | Overdue | Causal blocker proven and active | `BLOCKED` | Attribution as supported; timing overdue |
| E | Started but below partial threshold | Overdue | None | `IN_PROGRESS` | `timing_state=overdue` |
| F | Completion followed by valid reversal | Overdue | None | `OVERDUE_UNVERIFIED` unless remaining execution independently satisfies partial | `execution_state=reversed` |
| G | Full criterion completed, then reversal removes required completion | Due/overdue | None | Re-evaluate using current execution state | Preserve original completion and reversal in audit history |
| H | No execution observed | Not due | No blocker | `NOT_DUE` | No negative inference |
| I | Evidence conflict on same quantity/scope | Any | Any | `DISPUTED` | Include both evidence references |
| J | No event; source population not certified complete | Overdue | None | `OVERDUE_UNVERIFIED` | Coverage marked incomplete/unknown; never `not_started` |
| K | Active suspension | Suspended | Any | `SUSPENDED` unless full completion already established | `timing_state=suspended` |
| L | Commitment amended and successor visible | Any | Any | `SUPERSEDED` for old version unless already fulfilled | New C0 version evaluated separately |

## 6. Blocker decision contract

A blocker affects the primary status only if all conditions below hold:

- an admitted source record supports the blocking event;
- the signal identifies the exact C0 version and affected criterion component;
- event time overlaps the relevant obligation period;
- a reviewed causal link explains how this event prevented or constrained that component;
- the blocker is active at `as_of` (or is explicitly reported as historical);
- attribution is limited to what the sources establish.

A law/policy/event that merely coexists with non-performance is context, not proof of causation. A third-party actor does not automatically mean the blocker prevented performance. `force_majeure` requires explicit applicable support; it is not a synonym for "external". Separate concurrent blockers do not automatically establish `shared` attribution: `shared` must be explicitly supported by a reviewed finding about joint contribution. If concurrent blockers have different attributions without such joint evidence, the dimension remains `unknown`.

## 7. Evidence absence and coverage decision

| Evidence situation | Allowed inference | Forbidden inference |
|---|---|---|
| No execution evidence; no approved coverage contract | Execution not observed | Not started / not performed / abandoned |
| No execution evidence; incomplete or unknown coverage | Execution not verified within available evidence | Not performed |
| No execution evidence; approved complete coverage for bounded sources, scope, and interval | No qualifying execution record in those certified sources/interval | Universal proof of non-execution, intent, fraud, or abandonment |
| Positive admitted execution evidence | Only the quantity/milestone/document/indicator supported by that evidence | Extrapolation beyond its scope or period |

## 8. Determinism contract

The same canonical C0, the same visible E/S records, the same coverage contract, the same `as_of`, and the same ruleset/schema versions MUST produce byte-identical canonical V output and `verdict_hash`. Quantity aggregation MUST be performed over sorted unique event keys, with exact integer arithmetic.

The judge MUST NOT:

- read `datetime.now()` or any wall clock;
- call an LLM or embedding model;
- access a URL or external API;
- inspect files or mutable database state;
- mutate the input records;
- silently sort based on locale-dependent behavior;
- use binary floating-point for threshold decisions.

## 9. Required reason-code baseline

Initial reason codes (the implementation may add versioned codes but MUST NOT change their meaning silently):

- `C0_SCHEMA_INVALID`
- `C0_DIGEST_MISMATCH`
- `C0_NOT_APPROVED`
- `C0_AUTHENTICITY_UNVERIFIED`
- `C0_MATERIAL_DISPUTE`
- `CRITERION_UNSUPPORTED`
- `CRITERION_FIELDS_MISSING`
- `DUE_DATE_MISSING`
- `NO_ADMITTED_EXECUTION_SIGNAL`
- `PARTIAL_CRITERION_MET`
- `FULL_CRITERION_MET`
- `EXECUTION_REVERSAL_VISIBLE`
- `BLOCKER_CAUSAL_LINK_MISSING`
- `BLOCKER_CAUSAL_LINK_VERIFIED`
- `EVIDENCE_COVERAGE_UNKNOWN`
- `EVIDENCE_COVERAGE_INCOMPLETE`
- `EVIDENCE_CONFLICT_UNRESOLVED`
- `RECORD_NOT_VISIBLE_AT_AS_OF`
- `UNKNOWN_SIGNAL_QUARANTINED`
- `COMMITMENT_SUSPENDED`
- `COMMITMENT_WITHDRAWN`
- `COMMITMENT_SUPERSEDED`

Reason codes must explain the decision, not encode a model's narrative interpretation.

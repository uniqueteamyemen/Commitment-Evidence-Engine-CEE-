# Acceptance Matrix — CEE v0.1

The scenarios below are reference cases for CEE v0.1 commitment behavior. They inform test design and traceability but are not governance gates or blockers for building the shared platform. The current 13-row truth-table mapping and identified direct-coverage gaps are documented in CEE_PLATFORM_EXECUTION_REPORT_v2.md.

| ID | Scenario | Required result |
|---|---|---|
| AC-001 | Valid approved C0 with typed quantity criterion | Accepted; stable commitment digest |
| AC-002 | C0 content changes after approval | Digest mismatch; reject |
| AC-003 | Due date or target amended | New C0 version; predecessor retained |
| AC-004 | Completion before due | FULFILLED; timing remains NOT_DUE |
| AC-005 | Partial quantity and verified blocker | PARTIALLY_FULFILLED with independent blocker dimension |
| AC-006 | No execution evidence and no coverage contract | INSUFFICIENT or OVERDUE_UNVERIFIED; never NOT_STARTED |
| AC-007 | Coverage interval incomplete | No inference outside covered interval |
| AC-008 | Complete bounded coverage with explicit known gaps | Infer only within certified source/scope/period and surface gaps |
| AC-009 | Blocker lacks criterion/scope link | Not BLOCKED |
| AC-010 | Blocker occurs after relevant due/affected interval | Not BLOCKED for the earlier interval |
| AC-011 | Third-party event without proof it prevented execution | Attribution unknown/unattributed |
| AC-012 | Material contradictory admitted evidence | DISPUTED; preserve both chains |
| AC-013 | Evidence registered after historical as_of | Excluded from historical assessment |
| AC-014 | Identical inputs replayed | Byte-identical canonical output and hashes |
| AC-015 | Unknown signal type | Quarantined visibly; no silent drop |
| AC-016 | Duplicate event key and identical payload | Idempotent; no double count |
| AC-017 | Duplicate event key and conflicting payload | Explicit conflict; do not aggregate both |
| AC-018 | Execution is reversed | Record reversal; retain prior assessment history |
| AC-019 | Commitment authenticity unverified | INSUFFICIENT for substantive judgment |
| AC-020 | Commitment disputed | DISPUTED; no completion claim treated as uncontested |
| AC-021 | Valid withdrawal | WITHDRAWN from effective time; preserve earlier history |
| AC-022 | Valid suspension | SUSPENDED for covered interval; preserve prior execution |
| AC-023 | Successor C0 created | SUPERSEDED only after successor becomes visible/effective |
| AC-024 | Historical assessment predates successor visibility | Earlier verdict remains unchanged |
| AC-025 | Naive timestamp without timezone | Reject |
| AC-026 | Binary float in a quantity field | Reject |
| AC-027 | Non-canonical unit conversion requested | Reject; require explicit normalized input |
| AC-028 | Evidence content hash mismatch | Reject/quarantine; preserve failure artifact |
| AC-029 | Source locator missing | Reject evidence for assessment use |
| AC-030 | Pending review signal | Visible in missing/review state; excluded from admitted execution |
| AC-031 | Rejected evidence | Excluded from admitted inputs; rejection remains auditable |
| AC-032 | Blocker causal link verified after as_of | Do not use in earlier assessment |
| AC-033 | Partial quantity has multiple independent sources | Deduplicate by event identity, not file count |
| AC-034 | Same C0 and evidence but different ruleset version | Different input hash and explicit ruleset identity |
| AC-035 | Privileged writer can rewrite the full ledger | Threat model must not claim append-only alone is tamper-proof |

## Current verification boundary

The current repository baseline records 94 passing unit tests across four suites. This does not mean all 35 acceptance scenarios are covered; use the method-level mapping and identified gaps in CEE_PLATFORM_EXECUTION_REPORT_v2.md. AC-008, AC-017, AC-028, AC-029, AC-033, and AC-035 in particular require expanded adversarial and domain tests before a production release.

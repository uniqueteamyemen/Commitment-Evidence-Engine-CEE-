from __future__ import annotations

import unittest
from datetime import timedelta
from dataclasses import replace

from cee.judge import judge
from cee.schema import (
    BlockerAttribution,
    CommitmentAuthenticity,
    CoverageState,
    EvidenceCoverageContract,
    ExecutionState,
    PrimaryStatus,
    ReviewState,
    TimingState,
    seal_commitment,
)
from helpers import BASE, blocker_payload, make_commitment, make_evidence, make_signal, quantity_payload, started_payload


class JudgeTests(unittest.TestCase):
    def setUp(self):
        self.commitment = make_commitment(due_at=BASE + timedelta(days=30), target=100)
        self.source = make_evidence("ev-source")

    def assess(self, extra_evidence=(), signals=(), as_of=None, coverage=None, commitment=None, successor_commitment=None):
        return judge(
            commitment or self.commitment,
            [self.source, *extra_evidence],
            list(signals),
            coverage,
            as_of or BASE + timedelta(days=40),
            successor_commitment=successor_commitment,
        )

    def test_full_completion_before_due_is_fulfilled(self):
        when = BASE + timedelta(days=10)
        ev = make_evidence("ev-full", recorded_at=when)
        sig = make_signal(
            "sig-full", "execution_completed", evidence_id=ev.evidence_id,
            event_at=when, payload=quantity_payload("event:1", 100),
        )
        result = self.assess([ev], [sig], as_of=BASE + timedelta(days=15))
        self.assertEqual(result.primary_status, PrimaryStatus.FULFILLED)
        self.assertEqual(result.execution_state, ExecutionState.COMPLETED)
        self.assertEqual(result.timing_state, TimingState.NOT_DUE)
        self.assertEqual(result.execution_quantity, 100)

    def test_partial_execution_and_blocker_remain_separate(self):
        when = BASE + timedelta(days=10)
        ev_qty = make_evidence("ev-partial", recorded_at=when)
        ev_block = make_evidence("ev-block", recorded_at=when + timedelta(days=1))
        qty = make_signal(
            "sig-partial", "execution_progressed", evidence_id=ev_qty.evidence_id,
            event_at=when, payload=quantity_payload("event:part", 40),
        )
        block = make_signal(
            "sig-block", "execution_blocked", evidence_id=ev_block.evidence_id,
            event_at=when + timedelta(days=1), payload=blocker_payload(causal=True),
        )
        result = self.assess([ev_qty, ev_block], [qty, block])
        self.assertEqual(result.primary_status, PrimaryStatus.PARTIALLY_FULFILLED)
        self.assertEqual(result.execution_state, ExecutionState.PARTIAL)
        self.assertEqual(result.blocker_attribution, BlockerAttribution.THIRD_PARTY)
        self.assertEqual(result.timing_state, TimingState.OVERDUE)

    def test_no_execution_after_due_is_overdue_unverified_not_not_started(self):
        result = self.assess(as_of=BASE + timedelta(days=40))
        self.assertEqual(result.primary_status, PrimaryStatus.OVERDUE_UNVERIFIED)
        self.assertEqual(result.execution_state, ExecutionState.NOT_OBSERVED)
        self.assertIn("NO_EVIDENCE_COVERAGE_CONTRACT", result.coverage_limits)

    def test_blocker_without_causal_link_does_not_block(self):
        when = BASE + timedelta(days=10)
        ev = make_evidence("ev-block-no-cause", recorded_at=when)
        block = make_signal(
            "sig-block-no-cause", "execution_blocked", evidence_id=ev.evidence_id,
            event_at=when, payload=blocker_payload(causal=False),
        )
        result = self.assess([ev], [block])
        self.assertEqual(result.primary_status, PrimaryStatus.OVERDUE_UNVERIFIED)
        self.assertEqual(result.blocker_attribution, BlockerAttribution.UNKNOWN)
        self.assertTrue(any(code.startswith("BLOCKER_CAUSAL_LINK_MISSING") for code in result.reason_codes))

    def test_verified_active_blocker_without_progress_is_blocked(self):
        when = BASE + timedelta(days=10)
        ev = make_evidence("ev-block", recorded_at=when)
        block = make_signal(
            "sig-block", "execution_blocked", evidence_id=ev.evidence_id,
            event_at=when, payload=blocker_payload(causal=True),
        )
        result = self.assess([ev], [block])
        self.assertEqual(result.primary_status, PrimaryStatus.BLOCKED)
        self.assertEqual(result.blocker_attribution, BlockerAttribution.THIRD_PARTY)

    def test_later_recorded_historical_evidence_cannot_change_past_assessment(self):
        cutoff = BASE + timedelta(days=20)
        future = BASE + timedelta(days=200)
        ev = make_evidence("ev-imported-late", recorded_at=future)
        sig = make_signal(
            "sig-imported-late", "execution_completed", evidence_id=ev.evidence_id,
            event_at=BASE + timedelta(days=5), recorded_at=future,
            payload=quantity_payload("event:late", 100),
        )
        baseline = self.assess(as_of=cutoff)
        with_future = self.assess([ev], [sig], as_of=cutoff)
        self.assertEqual(baseline.verdict_hash, with_future.verdict_hash)
        self.assertEqual(baseline.assessment_input_hash, with_future.assessment_input_hash)

    def test_later_malformed_signal_cannot_change_past_assessment(self):
        cutoff = BASE + timedelta(days=20)
        future = BASE + timedelta(days=200)
        ev = make_evidence("ev-future-malformed", recorded_at=future)
        malformed = make_signal(
            "sig-future-malformed", "execution_completed", evidence_id=ev.evidence_id,
            event_at=BASE + timedelta(days=5), recorded_at=future, payload={},
        )
        baseline = self.assess(as_of=cutoff)
        with_future = self.assess([ev], [malformed], as_of=cutoff)
        self.assertEqual(baseline.verdict_hash, with_future.verdict_hash)

    def test_duplicate_execution_event_is_idempotent(self):
        when = BASE + timedelta(days=10)
        ev1 = make_evidence("ev-dup-1", recorded_at=when)
        ev2 = make_evidence("ev-dup-2", recorded_at=when)
        payload = quantity_payload("event:unique", 60)
        sig1 = make_signal("sig-dup-1", "execution_progressed", evidence_id=ev1.evidence_id, event_at=when, payload=payload)
        sig2 = make_signal("sig-dup-2", "execution_progressed", evidence_id=ev2.evidence_id, event_at=when, payload=payload)
        result = self.assess([ev1, ev2], [sig1, sig2])
        self.assertEqual(result.execution_quantity, 60)
        self.assertEqual(result.primary_status, PrimaryStatus.PARTIALLY_FULFILLED)
        self.assertTrue(any(code.startswith("DUPLICATE_EXECUTION_EVENT_IDEMPOTENT") for code in result.reason_codes))

    def test_conflicting_duplicate_execution_key_is_disputed(self):
        when = BASE + timedelta(days=10)
        ev1 = make_evidence("ev-conflict-1", recorded_at=when)
        ev2 = make_evidence("ev-conflict-2", recorded_at=when)
        sig1 = make_signal("sig-conflict-1", "execution_progressed", evidence_id=ev1.evidence_id, event_at=when, payload=quantity_payload("event:same", 60))
        sig2 = make_signal("sig-conflict-2", "execution_progressed", evidence_id=ev2.evidence_id, event_at=when, payload=quantity_payload("event:same", 90))
        result = self.assess([ev1, ev2], [sig1, sig2])
        self.assertEqual(result.primary_status, PrimaryStatus.DISPUTED)
        self.assertEqual(result.execution_state, ExecutionState.UNKNOWN)
        self.assertTrue(any(code.startswith("DUPLICATE_EXECUTION_EVENT_CONFLICT") for code in result.conflicts))

    def test_suspension_then_resume(self):
        when = BASE + timedelta(days=10)
        ev1 = make_evidence("ev-suspend", recorded_at=when)
        ev2 = make_evidence("ev-resume", recorded_at=when + timedelta(days=2))
        suspend = make_signal("sig-suspend", "commitment_suspended", evidence_id=ev1.evidence_id, event_at=when, payload={"suspension_id": "suspension:1", "authority_reference": "authority:suspension"})
        resumed = make_signal("sig-resume", "commitment_resumed", evidence_id=ev2.evidence_id, event_at=when + timedelta(days=2), payload={"suspension_id": "suspension:1", "authority_reference": "authority:resume"})
        suspended = self.assess([ev1], [suspend], as_of=when + timedelta(days=1))
        active_again = self.assess([ev1, ev2], [suspend, resumed], as_of=BASE + timedelta(days=40))
        self.assertEqual(suspended.primary_status, PrimaryStatus.SUSPENDED)
        self.assertEqual(suspended.timing_state, TimingState.SUSPENDED)
        self.assertEqual(active_again.primary_status, PrimaryStatus.OVERDUE_UNVERIFIED)

    def test_completion_before_withdrawal_remains_fulfilled(self):
        t1 = BASE + timedelta(days=5)
        t2 = BASE + timedelta(days=10)
        ev1 = make_evidence("ev-done", recorded_at=t1)
        ev2 = make_evidence("ev-withdraw", recorded_at=t2)
        done = make_signal("sig-done", "execution_completed", evidence_id=ev1.evidence_id, event_at=t1, payload=quantity_payload("event:done", 100))
        withdrawn = make_signal("sig-withdraw", "commitment_withdrawn", evidence_id=ev2.evidence_id, event_at=t2, payload={"authority_reference": "authority:withdrawal"})
        result = self.assess([ev1, ev2], [done, withdrawn])
        self.assertEqual(result.primary_status, PrimaryStatus.FULFILLED)
        self.assertEqual(result.commitment_state, "withdrawn")

    def test_withdrawal_before_later_execution_closes_obligation(self):
        t1 = BASE + timedelta(days=5)
        t2 = BASE + timedelta(days=10)
        ev1 = make_evidence("ev-withdraw-first", recorded_at=t1)
        ev2 = make_evidence("ev-done-later", recorded_at=t2)
        withdrawn = make_signal("sig-withdraw-first", "commitment_withdrawn", evidence_id=ev1.evidence_id, event_at=t1, payload={"authority_reference": "authority:withdrawal"})
        done = make_signal("sig-done-later", "execution_completed", evidence_id=ev2.evidence_id, event_at=t2, payload=quantity_payload("event:later", 100))
        result = self.assess([ev1, ev2], [withdrawn, done])
        self.assertEqual(result.primary_status, PrimaryStatus.WITHDRAWN)
        self.assertEqual(result.execution_state, ExecutionState.NOT_OBSERVED)

    def test_reversal_removes_original_quantity_without_erasing_history(self):
        t1 = BASE + timedelta(days=5)
        t2 = BASE + timedelta(days=10)
        ev1 = make_evidence("ev-delivery", recorded_at=t1)
        ev2 = make_evidence("ev-reversal", recorded_at=t2)
        delivery = make_signal("sig-delivery", "execution_completed", evidence_id=ev1.evidence_id, event_at=t1, payload=quantity_payload("event:reversed", 100))
        reversal = make_signal("sig-reversal", "execution_reversed", evidence_id=ev2.evidence_id, event_at=t2, payload={"reverses_execution_event_key": "event:reversed"})
        result = self.assess([ev1, ev2], [delivery, reversal])
        self.assertEqual(result.primary_status, PrimaryStatus.OVERDUE_UNVERIFIED)
        self.assertEqual(result.execution_state, ExecutionState.REVERSED)
        self.assertIn("sig-delivery", result.signal_ids_used)
        self.assertIn("sig-reversal", result.signal_ids_used)

    def test_future_coverage_contract_is_not_visible_or_hashed(self):
        from cee.schema import EvidenceCoverageContract
        cutoff = BASE + timedelta(days=40)
        future = BASE + timedelta(days=100)
        coverage = EvidenceCoverageContract(
            coverage_contract_id="coverage:future",
            commitment_version_id=self.commitment.version_id,
            scope_id=self.commitment.criterion.scope_id,
            interval_start=self.commitment.criterion.interval_start,
            interval_end=self.commitment.criterion.interval_end,
            source_ids=("source:complete-log",),
            expected_record_classes=("delivery_record",),
            complete=True,
            completeness_assertion="All relevant delivery records are present.",
            source_owner_attestation_id="attestation:owner",
            reviewer_approval_id="review:coverage",
            data_watermark=cutoff,
            recorded_at=future,
            review_state=ReviewState.ADMITTED,
        )
        without_coverage = self.assess(as_of=cutoff)
        with_future_coverage = self.assess(as_of=cutoff, coverage=coverage)
        self.assertEqual(with_future_coverage.coverage_state, CoverageState.UNKNOWN)
        self.assertIsNone(with_future_coverage.coverage_contract_id)
        self.assertEqual(without_coverage.verdict_hash, with_future_coverage.verdict_hash)


    def test_coverage_is_not_complete_before_criterion_interval_starts(self):
        before_start = BASE - timedelta(days=5)
        coverage = EvidenceCoverageContract(
            coverage_contract_id="coverage:early",
            commitment_version_id=self.commitment.version_id,
            scope_id=self.commitment.criterion.scope_id,
            interval_start=self.commitment.criterion.interval_start,
            interval_end=self.commitment.criterion.interval_end,
            source_ids=("source:complete-log",),
            expected_record_classes=("delivery_record",),
            complete=True,
            completeness_assertion="Coverage contract applies to the criterion interval.",
            source_owner_attestation_id="attestation:owner",
            reviewer_approval_id="review:coverage",
            data_watermark=before_start,
            recorded_at=before_start,
            review_state=ReviewState.ADMITTED,
        )
        result = self.assess(as_of=before_start, coverage=coverage)
        self.assertEqual(result.coverage_state, CoverageState.INCOMPLETE)
        self.assertIn("COVERAGE_NOT_YET_APPLICABLE", result.coverage_limits)

    def test_visible_complete_coverage_is_descriptive_not_abandonment(self):
        coverage = EvidenceCoverageContract(
            coverage_contract_id="coverage:complete",
            commitment_version_id=self.commitment.version_id,
            scope_id=self.commitment.criterion.scope_id,
            interval_start=self.commitment.criterion.interval_start,
            interval_end=self.commitment.criterion.interval_end,
            source_ids=("source:complete-log",),
            expected_record_classes=("delivery_record",),
            complete=True,
            completeness_assertion="All relevant delivery records are present.",
            source_owner_attestation_id="attestation:owner",
            reviewer_approval_id="review:coverage",
            data_watermark=BASE + timedelta(days=40),
            recorded_at=BASE + timedelta(days=40),
            review_state=ReviewState.ADMITTED,
        )
        result = self.assess(as_of=BASE + timedelta(days=40), coverage=coverage)
        self.assertEqual(result.coverage_state, CoverageState.COMPLETE)
        self.assertEqual(result.primary_status, PrimaryStatus.OVERDUE_UNVERIFIED)
        self.assertNotEqual(result.primary_status.value, "ABANDONED")




    def test_resume_only_closes_matching_suspension(self):
        t1 = BASE + timedelta(days=5)
        t2 = BASE + timedelta(days=6)
        ev1 = make_evidence("ev-suspend-a", recorded_at=t1)
        ev2 = make_evidence("ev-suspend-b", recorded_at=t1)
        ev3 = make_evidence("ev-resume-a", recorded_at=t2)
        suspend_a = make_signal("sig-suspend-a", "commitment_suspended", evidence_id=ev1.evidence_id, event_at=t1, payload={"suspension_id": "suspension:A", "authority_reference": "authority:A"})
        suspend_b = make_signal("sig-suspend-b", "commitment_suspended", evidence_id=ev2.evidence_id, event_at=t1, payload={"suspension_id": "suspension:B", "authority_reference": "authority:B"})
        resume_a = make_signal("sig-resume-a", "commitment_resumed", evidence_id=ev3.evidence_id, event_at=t2, payload={"suspension_id": "suspension:A", "authority_reference": "authority:resume-A"})
        result = self.assess([ev1, ev2, ev3], [suspend_a, suspend_b, resume_a], as_of=BASE + timedelta(days=40))
        self.assertEqual(result.primary_status, PrimaryStatus.SUSPENDED)
        self.assertEqual(result.timing_state, TimingState.SUSPENDED)

    def test_multiple_active_blockers_do_not_create_unsupported_shared_attribution(self):
        t1 = BASE + timedelta(days=5)
        ev1 = make_evidence("ev-block-third", recorded_at=t1)
        ev2 = make_evidence("ev-block-force", recorded_at=t1 + timedelta(days=1))
        third = blocker_payload(causal=True, attribution=BlockerAttribution.THIRD_PARTY.value)
        force = blocker_payload(causal=True, attribution=BlockerAttribution.FORCE_MAJEURE.value)
        third["blocker_id"] = "blocker:third-party"
        force["blocker_id"] = "blocker:force-majeure"
        one = make_signal("sig-block-third", "execution_blocked", evidence_id=ev1.evidence_id, event_at=t1, payload=third)
        two = make_signal("sig-block-force", "execution_blocked", evidence_id=ev2.evidence_id, event_at=t1 + timedelta(days=1), payload=force)
        result = self.assess([ev1, ev2], [one, two])
        self.assertEqual(result.primary_status, PrimaryStatus.BLOCKED)
        self.assertEqual(result.blocker_attribution, BlockerAttribution.UNKNOWN)
        self.assertIn("MULTIPLE_BLOCKER_ATTRIBUTION_REQUIRES_JOINT_EVIDENCE", result.reason_codes)

    def test_out_of_scope_execution_start_does_not_make_commitment_in_progress(self):
        when = BASE + timedelta(days=10)
        ev = make_evidence("ev-start-other-scope", recorded_at=when)
        payload = started_payload("start:other-scope")
        payload["scope_id"] = "scope:other"
        started = make_signal("sig-start-other-scope", "execution_started", evidence_id=ev.evidence_id, event_at=when, payload=payload)
        result = self.assess([ev], [started])
        self.assertEqual(result.primary_status, PrimaryStatus.OVERDUE_UNVERIFIED)
        self.assertEqual(result.execution_state, ExecutionState.NOT_OBSERVED)
        self.assertIn("EXECUTION_START_OUT_OF_SCOPE:sig-start-other-scope", result.reason_codes)

    def test_supersession_requires_a_visible_verified_successor_c0(self):
        successor_time = BASE + timedelta(days=20)
        successor_source = make_evidence("ev-successor-source", recorded_at=successor_time)
        successor = seal_commitment(replace(
            self.commitment,
            version_id="c0v-demo-002",
            source_evidence_id=successor_source.evidence_id,
            source_artifact_sha256=successor_source.artifact_sha256,
            approved_at=successor_time,
            recorded_at=successor_time,
            supersedes=self.commitment.version_id,
            content_sha256=None,
        ))
        before = self.assess([successor_source], as_of=successor_time - timedelta(seconds=1), successor_commitment=successor)
        after = self.assess([successor_source], as_of=successor_time + timedelta(seconds=1), successor_commitment=successor)
        self.assertNotEqual(before.commitment_state, "superseded")
        self.assertEqual(after.primary_status, PrimaryStatus.SUPERSEDED)
        self.assertEqual(after.commitment_state, "superseded")
        self.assertIn(successor_source.evidence_id, after.evidence_ids_used)

    def test_visible_successor_uses_approval_valid_time_without_lookahead(self):
        effective_at = BASE + timedelta(days=20)
        execution_at = BASE + timedelta(days=25)
        successor_recorded_at = BASE + timedelta(days=30)
        successor_source = make_evidence("ev-successor-backfilled", recorded_at=successor_recorded_at)
        execution_evidence = make_evidence("ev-after-successor-effective", recorded_at=execution_at)
        completed = make_signal(
            "sig-after-successor-effective", "execution_completed",
            evidence_id=execution_evidence.evidence_id, event_at=execution_at,
            payload=quantity_payload("event:after-successor-effective", 100),
        )
        successor = seal_commitment(replace(
            self.commitment,
            version_id="c0v-demo-backfilled-successor",
            source_evidence_id=successor_source.evidence_id,
            source_artifact_sha256=successor_source.artifact_sha256,
            approved_at=effective_at,
            recorded_at=successor_recorded_at,
            supersedes=self.commitment.version_id,
            content_sha256=None,
        ))

        # Before the successor entered the registry it is invisible, so the
        # later-recorded C0 cannot change the historical assessment.
        before_visibility = self.assess(
            [execution_evidence], [completed],
            as_of=execution_at + timedelta(days=1), successor_commitment=successor,
        )
        self.assertEqual(before_visibility.primary_status, PrimaryStatus.FULFILLED)

        # Once visible, the approved_at valid-time boundary closes the old C0;
        # the same later execution event cannot be credited to the superseded version.
        after_visibility = self.assess(
            [successor_source, execution_evidence], [completed],
            as_of=successor_recorded_at + timedelta(days=1), successor_commitment=successor,
        )
        self.assertEqual(after_visibility.primary_status, PrimaryStatus.SUPERSEDED)
        self.assertEqual(after_visibility.execution_state, ExecutionState.NOT_OBSERVED)
        self.assertEqual(after_visibility.execution_quantity, 0)

    def test_unlinked_successor_c0_is_disputed(self):
        successor_time = BASE + timedelta(days=20)
        successor_source = make_evidence("ev-unlinked-successor", recorded_at=successor_time)
        successor = seal_commitment(replace(
            self.commitment,
            version_id="c0v-demo-unlinked",
            source_evidence_id=successor_source.evidence_id,
            source_artifact_sha256=successor_source.artifact_sha256,
            approved_at=successor_time,
            recorded_at=successor_time,
            supersedes="some-other-version",
            content_sha256=None,
        ))
        result = self.assess([successor_source], as_of=successor_time + timedelta(seconds=1), successor_commitment=successor)
        self.assertEqual(result.primary_status, PrimaryStatus.DISPUTED)
        self.assertIn("SUCCESSOR_C0_RELATION_INVALID", result.conflicts)

    def test_fulfillment_before_successor_remains_fulfilled(self):
        done_at = BASE + timedelta(days=5)
        successor_time = BASE + timedelta(days=20)
        done_evidence = make_evidence("ev-done-before-successor", recorded_at=done_at)
        successor_source = make_evidence("ev-successor-after-done", recorded_at=successor_time)
        done = make_signal("sig-done-before-successor", "execution_completed", evidence_id=done_evidence.evidence_id, event_at=done_at, payload=quantity_payload("event:before-successor", 100))
        successor = seal_commitment(replace(
            self.commitment,
            version_id="c0v-demo-fulfilled-successor",
            source_evidence_id=successor_source.evidence_id,
            source_artifact_sha256=successor_source.artifact_sha256,
            approved_at=successor_time,
            recorded_at=successor_time,
            supersedes=self.commitment.version_id,
            content_sha256=None,
        ))
        result = self.assess([done_evidence, successor_source], [done], as_of=successor_time + timedelta(days=1), successor_commitment=successor)
        self.assertEqual(result.primary_status, PrimaryStatus.FULFILLED)
        self.assertEqual(result.commitment_state, "superseded")

    def test_duplicate_reversal_cancels_all_copies_of_same_execution_event(self):
        t1 = BASE + timedelta(days=5)
        t2 = BASE + timedelta(days=10)
        ev1 = make_evidence("ev-dup-reversal-1", recorded_at=t1)
        ev2 = make_evidence("ev-dup-reversal-2", recorded_at=t1)
        ev3 = make_evidence("ev-dup-reversal-3", recorded_at=t2)
        payload = quantity_payload("event:duplicated", 100)
        sig1 = make_signal("sig-dup-reversal-1", "execution_completed", evidence_id=ev1.evidence_id, event_at=t1, payload=payload)
        sig2 = make_signal("sig-dup-reversal-2", "execution_completed", evidence_id=ev2.evidence_id, event_at=t1, payload=payload)
        reversal = make_signal("sig-dup-reversal", "execution_reversed", evidence_id=ev3.evidence_id, event_at=t2, payload={"reverses_execution_event_key": "event:duplicated"})
        result = self.assess([ev1, ev2, ev3], [sig1, sig2, reversal])
        self.assertEqual(result.execution_quantity, 0)
        self.assertEqual(result.execution_state, ExecutionState.REVERSED)
        self.assertEqual(result.primary_status, PrimaryStatus.OVERDUE_UNVERIFIED)


    def test_reversal_of_out_of_scope_event_does_not_dispute_commitment(self):
        t1 = BASE + timedelta(days=5)
        t2 = BASE + timedelta(days=10)
        ev1 = make_evidence("ev-outscope-event", recorded_at=t1)
        ev2 = make_evidence("ev-outscope-reversal", recorded_at=t2)
        payload = quantity_payload("event:other-scope", 100)
        payload["scope_id"] = "scope:other"
        event = make_signal("sig-outscope-event", "execution_completed", evidence_id=ev1.evidence_id, event_at=t1, payload=payload)
        reversal = make_signal("sig-outscope-reversal", "execution_reversed", evidence_id=ev2.evidence_id, event_at=t2, payload={"reverses_execution_event_key": "event:other-scope"})
        result = self.assess([ev1, ev2], [event, reversal])
        self.assertEqual(result.primary_status, PrimaryStatus.OVERDUE_UNVERIFIED)
        self.assertEqual(result.conflicts, ())
        self.assertIn("REVERSAL_TARGET_OUT_OF_SCOPE:sig-outscope-reversal", result.reason_codes)

    def test_unknown_quarantined_signal_is_reported_but_does_not_change_judgment(self):
        from cee.schema import NormalizedSignal
        ev = make_evidence("ev-unknown-quarantine", recorded_at=BASE + timedelta(days=5))
        unknown = NormalizedSignal(
            signal_id="sig-unknown-quarantine",
            signal_type="execution_magic",
            commitment_version_id=self.commitment.version_id,
            evidence_ids=(ev.evidence_id,),
            event_at=ev.recorded_at,
            recorded_at=ev.recorded_at,
            review_state=ReviewState.QUARANTINED,
            payload={},
            review_decision_id="decision:unknown-quarantine",
        )
        baseline = self.assess()
        with_quarantine = self.assess([ev], [unknown])
        self.assertEqual(with_quarantine.primary_status, baseline.primary_status)
        self.assertIn("UNKNOWN_SIGNAL_QUARANTINED:sig-unknown-quarantine", with_quarantine.reason_codes)

    def test_input_order_does_not_change_canonical_verdict(self):
        when1 = BASE + timedelta(days=5)
        when2 = BASE + timedelta(days=8)
        ev1 = make_evidence("ev-order-one", recorded_at=when1)
        ev2 = make_evidence("ev-order-two", recorded_at=when2)
        sig1 = make_signal("sig-order-one", "execution_progressed", evidence_id=ev1.evidence_id, event_at=when1, payload=quantity_payload("event:order-1", 20))
        sig2 = make_signal("sig-order-two", "execution_progressed", evidence_id=ev2.evidence_id, event_at=when2, payload=quantity_payload("event:order-2", 30))
        forward = self.assess([ev1, ev2], [sig1, sig2])
        backward = self.assess([ev2, ev1], [sig2, sig1])
        self.assertEqual(forward.verdict_hash, backward.verdict_hash)
        self.assertEqual(forward.assessment_input_hash, backward.assessment_input_hash)

    def test_source_evidence_dispute_blocks_judgment(self):
        disputed_source = make_evidence("ev-source", review_state=ReviewState.DISPUTED)
        when = BASE + timedelta(days=5)
        ev = make_evidence("ev-completion-on-disputed-source", recorded_at=when)
        complete = make_signal("sig-complete-on-disputed-source", "execution_completed", evidence_id=ev.evidence_id, event_at=when, payload=quantity_payload("event:disputed-source", 100))
        result = judge(self.commitment, [disputed_source, ev], [complete], None, BASE + timedelta(days=40))
        self.assertEqual(result.primary_status, PrimaryStatus.DISPUTED)
        self.assertEqual(result.commitment_state, "disputed")
        # Commitment authenticity and execution quantity remain separate dimensions.
        self.assertEqual(result.execution_state, ExecutionState.COMPLETED)
        self.assertEqual(result.execution_quantity, 100)

    def test_reversal_after_withdrawal_invalidates_prior_completion(self):
        t1 = BASE + timedelta(days=5)
        t2 = BASE + timedelta(days=10)
        t3 = BASE + timedelta(days=15)
        ev1 = make_evidence("ev-done-before-close", recorded_at=t1)
        ev2 = make_evidence("ev-close-before-reversal", recorded_at=t2)
        ev3 = make_evidence("ev-reversal-after-close", recorded_at=t3)
        done = make_signal("sig-done-before-close", "execution_completed", evidence_id=ev1.evidence_id, event_at=t1, payload=quantity_payload("event:done-close", 100))
        withdrawn = make_signal("sig-close-before-reversal", "commitment_withdrawn", evidence_id=ev2.evidence_id, event_at=t2, payload={"authority_reference": "authority:withdrawal"})
        reversal = make_signal("sig-reversal-after-close", "execution_reversed", evidence_id=ev3.evidence_id, event_at=t3, payload={"reverses_execution_event_key": "event:done-close"})
        result = self.assess([ev1, ev2, ev3], [done, withdrawn, reversal])
        self.assertEqual(result.primary_status, PrimaryStatus.WITHDRAWN)
        self.assertEqual(result.execution_state, ExecutionState.REVERSED)


    def test_post_withdrawal_execution_and_its_reversal_do_not_reopen_obligation(self):
        t1 = BASE + timedelta(days=5)
        t2 = BASE + timedelta(days=10)
        t3 = BASE + timedelta(days=15)
        ev1 = make_evidence("ev-close-before-post-action", recorded_at=t1)
        ev2 = make_evidence("ev-post-close-action", recorded_at=t2)
        ev3 = make_evidence("ev-post-close-reversal", recorded_at=t3)
        withdrawn = make_signal(
            "sig-close-before-post-action", "commitment_withdrawn", evidence_id=ev1.evidence_id,
            event_at=t1, payload={"authority_reference": "authority:withdrawal"},
        )
        post_close_done = make_signal(
            "sig-post-close-action", "execution_completed", evidence_id=ev2.evidence_id,
            event_at=t2, payload=quantity_payload("event:after-close", 100),
        )
        reversal = make_signal(
            "sig-post-close-reversal", "execution_reversed", evidence_id=ev3.evidence_id,
            event_at=t3, payload={"reverses_execution_event_key": "event:after-close"},
        )
        result = self.assess([ev1, ev2, ev3], [withdrawn, post_close_done, reversal])
        self.assertEqual(result.primary_status, PrimaryStatus.WITHDRAWN)
        self.assertEqual(result.execution_state, ExecutionState.NOT_OBSERVED)
        self.assertFalse(result.conflicts)
        self.assertTrue(any(code.startswith("REVERSAL_TARGET_AFTER_COMMITMENT_CLOSURE") for code in result.reason_codes))

    def test_out_of_scope_blocker_does_not_block_commitment(self):
        when = BASE + timedelta(days=10)
        ev = make_evidence("ev-other-scope-block", recorded_at=when)
        payload = blocker_payload(causal=True)
        payload["affected_scope_id"] = "scope:other"
        block = make_signal("sig-other-scope-block", "execution_blocked", evidence_id=ev.evidence_id, event_at=when, payload=payload)
        result = self.assess([ev], [block])
        self.assertEqual(result.primary_status, PrimaryStatus.OVERDUE_UNVERIFIED)
        self.assertEqual(result.blocker_attribution, BlockerAttribution.UNKNOWN)

    def test_pending_execution_signal_is_reported_but_not_counted(self):
        when = BASE + timedelta(days=10)
        ev = make_evidence("ev-pending-signal", recorded_at=when)
        pending = make_signal(
            "sig-pending-execution", "execution_completed", evidence_id=ev.evidence_id,
            event_at=when, payload=quantity_payload("event:pending", 100),
            review_state=ReviewState.PENDING,
        )
        result = self.assess([ev], [pending])
        self.assertEqual(result.execution_quantity, 0)
        self.assertEqual(result.execution_state, ExecutionState.NOT_OBSERVED)
        self.assertTrue(any(code.startswith("SIGNAL_PENDING_REVIEW") for code in result.reason_codes))

    def test_rejected_execution_evidence_cannot_fulfill(self):
        when = BASE + timedelta(days=10)
        ev = make_evidence("ev-rejected", recorded_at=when, review_state=ReviewState.REJECTED)
        sig = make_signal("sig-rejected", "execution_completed", evidence_id=ev.evidence_id, event_at=when, payload=quantity_payload("event:rejected", 100))
        result = self.assess([ev], [sig])
        self.assertEqual(result.primary_status, PrimaryStatus.OVERDUE_UNVERIFIED)
        self.assertEqual(result.execution_state, ExecutionState.NOT_OBSERVED)

    def test_deadline_instant_is_open_and_strictly_after_is_overdue(self):
        at_due = self.assess(as_of=self.commitment.due_at)
        after_due = self.assess(as_of=self.commitment.due_at + timedelta(microseconds=1))
        self.assertEqual(at_due.primary_status, PrimaryStatus.OPEN)
        self.assertEqual(at_due.timing_state, TimingState.DUE_OPEN)
        self.assertEqual(after_due.primary_status, PrimaryStatus.OVERDUE_UNVERIFIED)
        self.assertEqual(after_due.timing_state, TimingState.OVERDUE)

    def test_missing_due_date_is_insufficient_when_no_execution_proof(self):
        no_due = make_commitment(due_at=None)
        # The test helper defaults due_at when None, so build an explicitly undated copy.
        from dataclasses import replace
        from cee.schema import seal_commitment
        no_due = seal_commitment(replace(no_due, due_at=None, content_sha256=None))
        result = self.assess(commitment=no_due)
        self.assertEqual(result.primary_status, PrimaryStatus.INSUFFICIENT)
        self.assertIn("DUE_DATE_MISSING", result.missing)

    def test_source_evidence_recorded_after_freeze_invalidates_c0(self):
        from dataclasses import replace
        from cee.schema import seal_commitment
        late_source = make_evidence("ev-late-source", recorded_at=BASE + timedelta(days=1))
        c = seal_commitment(replace(
            self.commitment,
            source_evidence_id=late_source.evidence_id,
            source_artifact_sha256=late_source.artifact_sha256,
            content_sha256=None,
        ))
        result = judge(c, [self.source, late_source], [], None, BASE + timedelta(days=40))
        self.assertEqual(result.primary_status, PrimaryStatus.INSUFFICIENT)
        self.assertIn("C0_SOURCE_EVIDENCE_NOT_ADMITTED_OR_NOT_VISIBLE", result.missing)

    def test_assessment_exposes_the_frozen_commitment_digest(self):
        result = self.assess()
        self.assertEqual(result.commitment_sha256, self.commitment.content_sha256)
        self.assertEqual(result.to_dict()["commitment_sha256"], self.commitment.content_sha256)

    def test_replay_is_byte_deterministic(self):
        result1 = self.assess(as_of=BASE + timedelta(days=40))
        result2 = self.assess(as_of=BASE + timedelta(days=40))
        self.assertEqual(result1.to_dict(), result2.to_dict())
        self.assertEqual(result1.verdict_hash, result2.verdict_hash)

    def test_unverified_commitment_cannot_be_judged_as_fulfilled(self):
        unverified = make_commitment(authenticity=CommitmentAuthenticity.UNVERIFIED)
        when = BASE + timedelta(days=5)
        ev = make_evidence("ev-for-unverified", recorded_at=when)
        done = make_signal("sig-for-unverified", "execution_completed", evidence_id=ev.evidence_id, event_at=when, payload=quantity_payload("event:unverified", 100))
        source = make_evidence("ev-source")
        result = judge(unverified, [source, ev], [done], None, BASE + timedelta(days=40))
        self.assertEqual(result.primary_status, PrimaryStatus.INSUFFICIENT)
        self.assertEqual(result.commitment_state, "unverified")


if __name__ == "__main__":
    unittest.main()

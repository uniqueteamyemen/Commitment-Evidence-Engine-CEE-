import unittest
from datetime import timedelta

from cee.platform import (
    AssessmentEnvelope,
    AssessmentRunStatus,
    PlatformContractError,
    ProfileLifecycle,
    SourceObservation,
    SourceOutcome,
    get_profile,
    list_profiles,
    require_executable_profile,
    seal_assessment,
    validate_assessment,
)
from cee.profiles.commitment import assess_commitment
from cee.profiles.research import (
    assess_research_claim_source,
    lexical_match,
    review_claim_source,
)
from cee.schema import sha256_hex
from helpers import BASE, make_commitment, make_evidence


AS_OF = "2026-12-12T00:00:00Z"
CHECKED_AT = "2026-12-11T23:00:00Z"


class ProfileRegistryTests(unittest.TestCase):
    def test_profiles_share_one_registry_but_keep_distinct_lifecycles(self):
        profiles = {item["profile_id"]: item for item in list_profiles()}
        self.assertEqual(profiles["commitment.quantity_threshold"]["lifecycle"], "implemented")
        self.assertEqual(profiles["research.claim_source_review"]["lifecycle"], "experimental")
        self.assertEqual(profiles["historical.juncture_attention"]["lifecycle"], "reference_only")

    def test_historical_case_study_is_not_executable_product_code(self):
        profile = get_profile("historical.juncture_attention")
        self.assertEqual(profile.lifecycle, ProfileLifecycle.REFERENCE_ONLY)
        with self.assertRaises(PlatformContractError):
            require_executable_profile("historical.juncture_attention")

    def test_commitment_profile_remains_executable(self):
        self.assertTrue(require_executable_profile("commitment.quantity_threshold").executable)


class SourceOutcomeTests(unittest.TestCase):
    def test_empty_source_is_distinct_from_fetch_failure(self):
        empty = SourceObservation(
            source_id="source:empty",
            outcome=SourceOutcome.EMPTY,
            checked_at=CHECKED_AT,
            record_count=0,
            extracted_char_count=0,
        )
        failed = SourceObservation(
            source_id="source:failed",
            outcome=SourceOutcome.FETCH_FAILED,
            checked_at=CHECKED_AT,
            failure_code="HTTP_503",
        )
        self.assertNotEqual(empty.outcome, failed.outcome)
        self.assertEqual(empty.to_dict()["record_count"], 0)
        self.assertIsNone(failed.to_dict()["record_count"])

    def test_unavailable_is_not_treated_as_empty(self):
        source = SourceObservation(
            source_id="source:offline",
            outcome="source_unavailable",
            checked_at=CHECKED_AT,
            failure_code="DNS_UNRESOLVED",
        )
        self.assertEqual(source.outcome, SourceOutcome.UNAVAILABLE)

    def test_not_checked_carries_no_synthetic_counts(self):
        source = SourceObservation(source_id="source:pending", outcome=SourceOutcome.NOT_CHECKED)
        self.assertIsNone(source.checked_at)
        self.assertIsNone(source.record_count)

    def test_empty_source_requires_zero_counts(self):
        with self.assertRaises(PlatformContractError):
            SourceObservation(
                source_id="source:bad-empty",
                outcome=SourceOutcome.EMPTY,
                checked_at=CHECKED_AT,
                record_count=1,
                extracted_char_count=0,
            )

    def test_fetch_failure_requires_a_failure_code(self):
        with self.assertRaises(PlatformContractError):
            SourceObservation(
                source_id="source:bad-failure",
                outcome=SourceOutcome.FETCH_FAILED,
                checked_at=CHECKED_AT,
            )

    def test_extraction_failure_is_distinct_from_fetch_failure(self):
        source = SourceObservation(
            source_id="source:scanned-pdf",
            outcome=SourceOutcome.EXTRACTION_FAILED,
            checked_at=CHECKED_AT,
            record_count=1,
            extracted_char_count=0,
            failure_code="NO_EXTRACTABLE_TEXT",
        )
        self.assertEqual(source.outcome.value, "source_extraction_failed")

    def test_valid_source_requires_actual_extracted_content(self):
        with self.assertRaises(PlatformContractError):
            SourceObservation(
                source_id="source:bad-valid",
                outcome=SourceOutcome.VALID,
                checked_at=CHECKED_AT,
                record_count=1,
                extracted_char_count=0,
            )


class ResearchMatcherTests(unittest.TestCase):
    def setUp(self):
        self.valid_source = SourceObservation(
            source_id="source:paper-01",
            outcome=SourceOutcome.VALID,
            checked_at=CHECKED_AT,
            record_count=1,
            extracted_char_count=200,
        )

    def test_matcher_returns_explicit_lexical_coverage_not_truth_score(self):
        result = lexical_match(
            "Alpha beta gamma delta epsilon zeta eta theta iota kappa lambda omega 420",
            "Alpha beta gamma delta epsilon zeta eta theta other words 420",
            stop_words=(),
        )
        self.assertEqual(result["lexical_coverage_permille"], 692)
        self.assertIsNone(result.get("semantic_confidence"))

    def test_matcher_reports_missing_numeric_anchors(self):
        result = lexical_match(
            "The study included 420 participants across 12 sites",
            "The study included participants from multiple sites",
        )
        self.assertEqual(result["missing_numeric_anchors"], ["12", "420"])

    def test_exact_lexical_alignment_is_not_named_supported(self):
        result = review_claim_source(
            claim_id="claim:1",
            claim_text="Study measured 420 participants",
            source=self.valid_source,
            source_text="Study measured 420 participants",
        )
        self.assertEqual(result.match_status, "lexically_aligned")
        self.assertEqual(result.assessment_boundary, "lexical_alignment_only_not_entailment")

    def test_lexical_gaps_are_visible(self):
        result = review_claim_source(
            claim_id="claim:2",
            claim_text="Study included 420 participants and three hospitals",
            source=self.valid_source,
            source_text="The study included participants in two regional sites.",
        )
        self.assertEqual(result.match_status, "lexical_gaps")
        self.assertIn("420", result.missing_numeric_anchors)
        self.assertTrue(result.missing_tokens)

    def test_empty_source_returns_no_percentage(self):
        source = SourceObservation(
            source_id="source:empty",
            outcome=SourceOutcome.EMPTY,
            checked_at=CHECKED_AT,
            record_count=0,
            extracted_char_count=0,
        )
        result = review_claim_source(
            claim_id="claim:3", claim_text="There were 420 observations", source=source, source_text=None
        )
        self.assertEqual(result.match_status, "source_empty")
        self.assertIsNone(result.lexical_coverage_permille)
        self.assertIn("420", result.missing_numeric_anchors)

    def test_extraction_failure_is_not_reported_as_empty_or_zero_match(self):
        source = SourceObservation(
            source_id="source:scanned-pdf", outcome=SourceOutcome.EXTRACTION_FAILED,
            checked_at=CHECKED_AT, record_count=1, extracted_char_count=0,
            failure_code="NO_EXTRACTABLE_TEXT"
        )
        result = review_claim_source(
            claim_id="claim:extraction", claim_text="Claim includes 420 participants",
            source=source, source_text=None
        )
        self.assertEqual(result.match_status, "source_extraction_failed")
        self.assertIsNone(result.lexical_coverage_permille)

    def test_fetch_failure_is_not_reported_as_zero_match(self):
        source = SourceObservation(
            source_id="source:failed", outcome=SourceOutcome.FETCH_FAILED,
            checked_at=CHECKED_AT, failure_code="HTTP_503"
        )
        result = review_claim_source(
            claim_id="claim:4", claim_text="Claim with 420 units", source=source, source_text=None
        )
        self.assertEqual(result.match_status, "source_fetch_failed")
        self.assertIsNone(result.lexical_coverage_permille)

    def test_partial_source_remains_partial_even_with_high_overlap(self):
        source = SourceObservation(
            source_id="source:partial", outcome=SourceOutcome.PARTIAL,
            checked_at=CHECKED_AT, record_count=1, extracted_char_count=50, failure_code="TRUNCATED"
        )
        result = review_claim_source(
            claim_id="claim:5", claim_text="Study reported 420 cases", source=source,
            source_text="Study reported 420 cases"
        )
        self.assertEqual(result.match_status, "source_partial")
        self.assertEqual(result.lexical_coverage_permille, 1000)

    def test_source_state_and_text_must_agree(self):
        empty = SourceObservation(
            source_id="source:empty", outcome=SourceOutcome.EMPTY,
            checked_at=CHECKED_AT, record_count=0, extracted_char_count=0
        )
        with self.assertRaises(ValueError):
            review_claim_source(
                claim_id="claim:6", claim_text="A test claim", source=empty, source_text="unexpected text"
            )

    def test_empty_claim_is_rejected(self):
        with self.assertRaises(ValueError):
            lexical_match(" ", "some source text")


class AssessmentEnvelopeTests(unittest.TestCase):
    def test_existing_commitment_judge_uses_the_same_platform_envelope(self):
        commitment = make_commitment()
        evidence = [make_evidence("ev-source")]
        envelope = assess_commitment(
            assessment_id="assessment:commitment-001",
            commitment=commitment,
            evidence=evidence,
            signals=[],
            coverage=None,
            as_of=BASE + timedelta(days=10),
        )
        validate_assessment(envelope)
        self.assertEqual(envelope.profile_id, "commitment.quantity_threshold")
        self.assertEqual(envelope.run_status, AssessmentRunStatus.COMPLETED)
        self.assertIn("primary_status", envelope.result_payload)

    def test_envelope_is_hash_sealed_and_replayable(self):
        source = SourceObservation(
            source_id="source:paper-01", outcome=SourceOutcome.VALID,
            checked_at=CHECKED_AT, record_count=1, extracted_char_count=80
        )
        assessment = assess_research_claim_source(
            assessment_id="assessment:001",
            claim_id="claim:001",
            claim_text="Study reported 420 participants",
            source=source,
            source_text="Study reported 420 participants in the cohort.",
            as_of=AS_OF,
            evidence_ids=("evidence:paper-01",),
        )
        validate_assessment(assessment)
        self.assertEqual(assessment.run_status, AssessmentRunStatus.COMPLETED)
        self.assertEqual(assessment.profile_id, "research.claim_source_review")
        self.assertEqual(assessment.result_payload["lexical_coverage_permille"], 1000)
        self.assertEqual(assessment.output_sha256, sha256_hex(assessment.payload_dict()))

    def test_empty_source_assessment_is_insufficient_input(self):
        empty = SourceObservation(
            source_id="source:empty", outcome=SourceOutcome.EMPTY,
            checked_at=CHECKED_AT, record_count=0, extracted_char_count=0
        )
        assessment = assess_research_claim_source(
            assessment_id="assessment:empty", claim_id="claim:empty",
            claim_text="Claim includes 420 participants", source=empty,
            source_text=None, as_of=AS_OF,
        )
        self.assertEqual(assessment.run_status, AssessmentRunStatus.INSUFFICIENT_INPUT)
        self.assertIsNone(assessment.result_payload["lexical_coverage_permille"])
        validate_assessment(assessment)

    def test_partial_source_produces_incomplete_assessment(self):
        partial = SourceObservation(
            source_id="source:partial", outcome=SourceOutcome.PARTIAL,
            checked_at=CHECKED_AT, record_count=1, extracted_char_count=70,
            failure_code="PARTIAL_DOWNLOAD"
        )
        assessment = assess_research_claim_source(
            assessment_id="assessment:partial", claim_id="claim:partial",
            claim_text="The sample included 80 participants", source=partial,
            source_text="The sample included 80 participants", as_of=AS_OF,
            evidence_ids=("evidence:partial",),
        )
        self.assertEqual(assessment.run_status, AssessmentRunStatus.INCOMPLETE)

    def test_valid_source_requires_evidence_reference(self):
        with self.assertRaises(ValueError):
            assess_research_claim_source(
                assessment_id="assessment:no-evidence", claim_id="claim:no-evidence",
                claim_text="Study included 420 participants", source=SourceObservation(
                    source_id="source:paper", outcome=SourceOutcome.VALID,
                    checked_at=CHECKED_AT, record_count=1, extracted_char_count=40
                ), source_text="Study included 420 participants", as_of=AS_OF,
            )

    def test_late_source_check_is_rejected_by_no_lookahead_guard(self):
        late = SourceObservation(
            source_id="source:future", outcome=SourceOutcome.VALID,
            checked_at="2026-12-13T00:00:00Z", record_count=1, extracted_char_count=40
        )
        with self.assertRaises(ValueError):
            assess_research_claim_source(
                assessment_id="assessment:future", claim_id="claim:future",
                claim_text="Study included 420 participants", source=late,
                source_text="Study included 420 participants", as_of=AS_OF,
                evidence_ids=("evidence:future",),
            )

    def test_sealed_envelope_detects_tampered_digest(self):
        base = AssessmentEnvelope(
            assessment_id="assessment:002",
            profile_id="research.claim_source_review",
            profile_version="0.1",
            run_status=AssessmentRunStatus.COMPLETED,
            as_of=AS_OF,
            input_sha256="a" * 64,
            result_payload={"score_permille": 692},
        )
        sealed = seal_assessment(base)
        validate_assessment(sealed)
        tampered = AssessmentEnvelope(
            assessment_id=sealed.assessment_id,
            profile_id=sealed.profile_id,
            profile_version=sealed.profile_version,
            run_status=sealed.run_status,
            as_of=sealed.as_of,
            input_sha256=sealed.input_sha256,
            result_payload={"score_permille": 693},
            output_sha256=sealed.output_sha256,
        )
        with self.assertRaises(PlatformContractError):
            validate_assessment(tampered)

    def test_result_payload_is_immutable(self):
        envelope = AssessmentEnvelope(
            assessment_id="assessment:003", profile_id="test.profile", profile_version="0.1",
            run_status=AssessmentRunStatus.COMPLETED, as_of=AS_OF, input_sha256="b" * 64,
            result_payload={"nested": {"value": 1}},
        )
        with self.assertRaises(TypeError):
            envelope.result_payload["nested"]["value"] = 2

    def test_float_results_are_rejected_to_keep_canonical_hashing_stable(self):
        with self.assertRaises(ValueError):
            AssessmentEnvelope(
                assessment_id="assessment:float", profile_id="test.profile", profile_version="0.1",
                run_status=AssessmentRunStatus.COMPLETED, as_of=AS_OF, input_sha256="c" * 64,
                result_payload={"score": 0.692},
            )


if __name__ == "__main__":
    unittest.main()

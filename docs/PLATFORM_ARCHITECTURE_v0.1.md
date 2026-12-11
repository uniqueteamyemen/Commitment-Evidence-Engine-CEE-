# CEE Multi-Profile Platform Architecture v0.1

**State:** approved engineering direction; initial contracts implemented experimentally.  
**Goal:** one evidence platform with multiple domain evaluators, not a collection of separately built engines that must be merged later.

## 1. Product boundary

CEE is a shared evidence and assessment platform. A project selects a domain profile; the profile supplies its own claim model, admissibility rules, evaluator, result vocabulary, and acceptance tests. All profiles use the same platform envelope for source identity, provenance, timestamps, canonical input/output hashes, evidence references, warnings, limitations, and replay metadata.

The platform MUST NOT force every domain into one universal verdict vocabulary. A commitment fulfillment verdict, a research claim/source review, and a historical attention signal are different types of judgments.

## 2. Shared platform layer

The shared layer owns:

1. **Source observations:** whether a source was checked, valid, empty, unavailable, fetch-failed, extraction-failed, or partially acquired. These states are not interchangeable.
2. **Evidence identity:** stable evidence IDs, artifact SHA-256, media type, locator, provenance, and separate occurrence/publication/capture/record/review times.
3. **Claim/evidence relations:** explicit links such as supports, contradicts, contextualizes, cites, or supersedes. A link is not itself proof that the source entails a claim.
4. **Canonical run envelope:** profile ID/version, explicit `as_of`, input hash, profile-specific payload, evidence IDs, warnings, limitations, and output hash.
5. **Reproducibility:** stable replay inputs, deterministic output serialization, run ID, commit SHA, artifact hashes, and replay command at orchestration/reporting level.

The shared layer does not decide what `fulfilled`, `supported`, `abandoned`, or `causal` means. Those meanings belong to a versioned domain profile.

## 3. Domain profiles in one product

| Profile ID | Purpose | Current lifecycle |
|---|---|---|
| `commitment.quantity_threshold` | Existing C0/E/S/V commitment assessment with four independent judgment dimensions | Implemented v0.1 |
| `research.claim_source_review` | Research claim-to-source review, beginning with lexical coverage and explicit numeric/phrase anchors | Experimental v0.1 |
| `historical.juncture_attention` | Historical juncture and institutional attention signal methods from the frozen Obama-juncture case study | Reference only; not executable product code |

Profiles share source/evidence envelopes and reporting. They do not share their domain-specific decision rules. A new domain is added as a new profile inside this repository/package, not as a new product fork. The platform registry records profile identity and lifecycle, so an experimental or reference-only profile cannot silently masquerade as production-ready.

## 4. Commitment profile compatibility

The existing CEE v0.1 `judge()` contract remains the commitment profile. Its four dimensions remain independent, and evidence coverage remains a separate admissibility gate. The platform envelope wraps or accompanies its result; it does not replace `Assessment`, rename its fields, or change its truth table.

## 5. Research profile

The research profile treats each material statement as a `ResearchClaim`, with independently versioned links to one or more source artifacts. It is expected to grow through separate evaluators:

- reference and bibliographic verification;
- source availability, authority, and version checks;
- claim-to-source lexical/numeric-anchor checks;
- contradictory-source and counterevidence review;
- dataset integrity, schema, sample, missingness, and duplication checks;
- reproducible rerun of the supplied analysis where code/data allow it;
- method and inference boundary review.

The first experimental implementation covers only source-state distinction and deterministic lexical/numeric-anchor comparison. It does not fetch sources, parse PDFs, perform OCR, prove semantic entailment, re-run statistical analysis, or certify a thesis.

## 6. Reuse from Obama-juncture

Obama-juncture remains closed and frozen as a separate historical case study. Its input corpus, political classifications, event data, thresholds, and reported outcomes are not imported into CEE as commercial validation.

Reusable engineering patterns are limited to explicitly named components:

- Evidence Gate source-state handling;
- token coverage, missing-token, numeric-anchor, and phrase-anchor diagnostics;
- source registry and provenance checks;
- no-lookahead controls;
- frozen evaluation cohorts, negative controls, deterministic output comparison, and run manifests.

The 0.692 result for `EVT-0056` in the frozen Evidence Gate summary is a **69.2% lexical text-overlap score** for one record. It is not model accuracy, probability that the claim is true, source reliability, or semantic entailment. The Gate's 67/67 `gate:passed` result reports that the registered machine-checkable checks passed; it does not prove all historical interpretations. Separately, the v2 detector's frozen cold-test result was 5/6 anchors detected (83.3333%) with a 15.0943% false-positive rate on 53 specified control quarters; the training balanced accuracy was 75.463%. These are different metrics with different cohorts and must never be blended into one platform-wide percentage.

The Research profile may adopt the matcher algorithm as a diagnostic primitive, but it MUST label the metric `lexical_coverage`, retain its numerator/denominator or integer permille representation, record the tokenization policy/version, and leave semantic support unresolved until separate review.

## 7. Percentage and confidence policy

No bare percentage may be emitted as a generic confidence score. Every percentage-like result must identify:

- metric name and formula;
- numerator, denominator, and evaluation cohort;
- threshold and how it was selected;
- held-out status and sample size;
- version of the metric implementation;
- limitations and non-inferences.

Lexical coverage, benchmark hit rate, balanced accuracy, evidence-gate pass rate, and calibrated probability are distinct quantities. They are not interchangeable.

## 8. Integration and deployment shape

The intended product remains one versioned Python package and one API/reporting surface. Domain profiles are modules behind a stable profile contract. The orchestrator validates the profile, constructs the common run envelope, invokes only that profile's evaluator, and emits the same audit bundle shape with profile-specific result content.

Later UI, tenant isolation, database, ingestion/connectors, authentication, and billing are product layers above the same profile API. They are not duplicated per domain. Historical case studies can be attached as read-only fixtures or reference implementations only after independent licensing, schema, and regression review.

## 9. Non-negotiable isolation

- No profile may mutate another profile's status vocabulary or baselines.
- No LLM may alter an admitted source record, silently create a reviewed claim/evidence link, or issue the deterministic verdict.
- Missing source data is not an empty dataset; an empty dataset is not a failed fetch.
- A source text match is not proof of entailment.
- A detector signal is not a causal finding or a statement of motive.
- A passing software gate is not domain truth or external validity.
- Existing CEE commitment tests remain regression gates as new profiles are added.

## 10. Implementation sequence

1. Shared profile registry, source outcome contract, and hash-sealed result envelope. **Implemented experimentally in this snapshot.**
2. Research source-claim lexical matcher with numeric and phrase anchors. **Implemented experimentally in this snapshot.**
3. Research bibliographic/source registry and contradiction links.
4. Dataset integrity and reproducibility evaluator.
5. Statistical-method and inference-boundary evaluator with expert-adjudicated test cases.
6. Multi-profile orchestration and unified report package.
7. Independently reviewed pilot and profile-specific external validation.

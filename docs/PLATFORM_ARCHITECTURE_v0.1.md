# CEE Multi-Profile Platform Architecture v0.1

**State:** approved engineering direction; initial shared contracts implemented experimentally.  
**Goal:** one evidence and reconciliation platform with versioned domain profiles and workflows, not a collection of standalone engines that must be merged later.

## 1. Product boundary

CEE helps a professional or organization reconcile what parties claim with the records and evidence that support those claims. It identifies matches, discrepancies, missing evidence, and unresolved items, and preserves the source and calculation behind each result.

A project selects a domain profile and workflow. The profile supplies its own claim model, admissibility rules, evaluator, result vocabulary, and acceptance tests. Profiles share the platform envelope for source identity, provenance, timestamps, canonical input/output hashes, evidence references, warnings, limitations, and replay metadata.

The platform MUST NOT force every domain into one universal verdict vocabulary. A commitment fulfillment verdict, research claim/source review, accounting exception, supplier delivery ratio, and healthcare claim review are different types of outputs.

## 2. Shared platform layer

The target shared layer has the following responsibilities. These describe the intended architecture, not a claim that every item is present in the current prototype; see IMPLEMENTATION_STATUS_v0.1.md for the implementation boundary.

1. **Source observations:** whether a source was checked, valid, empty, unavailable, fetch-failed, extraction-failed, or partially acquired. These states are not interchangeable.
2. **Evidence identity:** stable evidence IDs, artifact SHA-256, media type, locator, provenance, and separate occurrence/publication/capture/record/review times. Where a case has multiple participants, provenance must identify the submitting party and its role/capacity without confusing submitter identity with source authority.
3. **Claim/evidence relations:** explicit links such as supports, contradicts, contextualizes, cites, or supersedes. A link is not itself proof that the source entails a claim.
4. **Canonical run envelope:** profile ID/version, explicit as_of, input hash, profile-specific payload, evidence IDs, warnings, limitations, and output hash.
5. **Reproducibility:** stable replay inputs, deterministic output serialization, run ID, commit SHA, artifact hashes, and replay command at orchestration/reporting level.
6. **Matching traceability:** every comparison must retain the records/fields compared, normalization and matching rule/version, matched values, differences, and unresolved reasons. A match is not automatically a domain approval.

The shared layer does not decide what fulfilled, supported, accounting_exception, accepted_delivery, or medically_necessary means. Those meanings belong to a versioned domain profile and, where required, a qualified human reviewer.

## 3. Domain profiles in one product

| Profile ID | Purpose | Current lifecycle |
|---|---|---|
| commitment.quantity_threshold | Existing C0/E/S/V commitment assessment with four independent judgment dimensions | Implemented v0.1 |
| research.claim_source_review | Research claim-to-source review, beginning with lexical coverage and explicit numeric/phrase anchors | Experimental v0.1 |
| accounting.audit_reconciliation | Cross-document and transaction reconciliation for legally recognized accountants, auditors, and forensic accounting workflows | Planned; first commercial validation target |
| organization.project_evidence_review | Review of progress, expenditure, delivery, and output evidence across multiple project parties | Planned |
| procurement.supplier_delivery_ratio | Narrow arithmetic comparison of contracted, delivered, and accepted quantities | Planned; not warehouse management |
| credential.issuer_verification | Verification of credentials against authoritative issuer records | Future candidate; requires issuer access |
| legal.record_lookup | Search and compare authorized legal/civil record archives | Future candidate; requires lawful authoritative access |
| healthcare.claim_consistency | Reconcile clinical request, service, and insurance claim records | Future candidate; requires privacy and qualified clinical controls |
| historical.juncture_attention | Historical juncture and institutional attention signal methods from the frozen Obama-juncture case study | Reference only; not executable product code |

A new domain is added as a profile or workflow inside this repository/package, not as a new product fork. The current runtime registry supports the implemented, experimental, and reference-only states described in the implementation status. Rows marked planned or future candidate in this architecture document are roadmap entries only; they are not yet runtime profile registrations and cannot be invoked as executable profiles.

## 4. First commercial validation target: accounting professionals

The initial commercial hypothesis is an accounting evidence reconciliation workbench for legally recognized accountants, statutory auditors, forensic accountants, and audit firms.

Initial workflows should reconcile structured records across a transaction chain, for example:

- contract / purchase order ↔ invoice ↔ delivery or acceptance ↔ payment;
- supplier statement ↔ invoices ↔ credit notes ↔ recorded payments;
- agreed price and quantity ↔ invoiced and accepted values;
- repeated invoice identifiers, document fingerprints, dates, or amounts for human review;
- project expenditure lines ↔ supporting purchases / services ↔ delivery evidence ↔ payment.

The output is an auditable exception file with source links, matching rules, arithmetic, unresolved differences, and reviewer dispositions. It is not a general ledger, bookkeeping system, ERP replacement, automated fraud determination, or autonomous audit opinion. Professional materiality judgments and final conclusions remain with the responsible accountant/auditor.

The first increment should use structured, user-supplied records and deterministic comparisons. Document extraction, bank connections, and accounting-system integrations are separate service increments.

## 5. Multi-party projects and civil-society workflows

The project workflow layer must support a variable number of participating parties. A common case may include a commissioning/funding organization, an implementer, and an intermediary or supervisor, but the data model must not hard-code exactly three participants.

Each participant has an explicit role and its own submission authority. Every submitted item preserves the submitter, claimed source, relevant timestamps, and review state. One participant cannot silently replace another participant's evidence. Disagreement, response, correction, and reviewer disposition are recorded as separate events.

The shared evidence platform can support the workflow, while project-specific profiles decide which evidence is admissible for a particular milestone, expenditure, delivery, or output. The existence of three parties is not proof of independence; an intermediary's authority and conflicts must be recorded and reviewed.

Participant identity, organization membership, authorization, and tenancy belong to the product/orchestration layer. They are not added to the pure deterministic judge() function.

## 6. Supplier delivery ratio — strict scope

CEE will not implement warehouse management, inventory control, stocktaking, warehouse operations, or manufacturing execution.

The retained supplier function is limited to arithmetic using a known positive contracted quantity and admitted delivery/acceptance records:

- delivered_ratio = delivered_quantity / contracted_quantity × 100
- accepted_ratio = accepted_quantity / contracted_quantity × 100

Keep delivery separate from acceptance. Use the approved contract version, exact canonical unit and scope, deduplicated delivery events, and approved amendments. If the denominator is zero, missing, or ambiguous, return a non-calculable result. Do not silently cap over-delivery at 100%. The metric is not a supplier trust score, forecast, inventory balance, or proof of quality.

Construction progress is not calculated using the supplier ratio. A construction workflow uses a pre-approved BOQ, contract milestones, or explicit measurement baseline. For BOQ-based work, retain the contract quantity, unit and rate for each line, claimed quantity, measured quantity, accepted quantity, measurement evidence, inspection/engineer disposition, and approved variations. A value-weighted accepted completion ratio is:

**accepted completion ratio = sum(accepted quantity × approved rate) / sum(approved contract quantity × approved rate) × 100**

The denominator must be positive. Where a contract defines fixed milestone weights instead, use those approved weights and record the method. Preserve claimed, measured, and accepted progress as separate values. Relevant evidence may include BOQ/drawings, site measurement sheets, inspection and test records, engineer/consultant certificates, acceptance minutes, approved change orders, and dated site evidence. Invoices and progress narratives alone do not prove physical completion. Photos are supporting evidence, not sole proof of quantity or quality.

This construction measurement belongs to the planned project evidence workflow, not the warehouse scope.

## 7. Cryptographic boundary

The current prototype's SHA-256 values support integrity comparison and reproducible hashing. They do not encrypt data, conceal contents, authenticate an originator by themselves, or prove that document contents are true.

An encrypted evidence package—based on the concept previously explored separately in PayLock—is recorded as a future roadmap capability only. The package would be bound to the original party registered in the request, and opening it must verify that registered origin identity rather than merely accepting a link or document identifier. CEE will not import PayLock runtime code or make it a dependency in this foundation change. Any future integration requires its own design and threat review for identity binding, key custody, delegation, revocation, recovery, auditability, metadata leakage, retention, and failure handling.

Conventional transport/storage security is a production deployment requirement, not a claim that the present prototype already provides a protected evidence vault.

## 8. Commitment profile compatibility

The existing CEE v0.1 judge() contract remains the commitment profile. Its four dimensions remain independent, and evidence coverage remains a separate admissibility gate. The platform envelope wraps or accompanies its result; it does not replace Assessment, rename its fields, or change its truth table.

The narrow supplier delivery ratio is a future application/profile-level calculation. It does not justify changing the v0.1 commitment judgment semantics or adding inventory state to the kernel.

## 9. Research profile

The research profile treats each material statement as a ResearchClaim, with independently versioned links to one or more source artifacts. It is expected to grow through separate evaluators:

- reference and bibliographic verification;
- source availability, authority, and version checks;
- claim-to-source lexical/numeric-anchor checks;
- contradictory-source and counterevidence review;
- dataset integrity, schema, sample, missingness, and duplication checks;
- reproducible rerun of the supplied analysis where code/data allow it;
- method and inference boundary review.

The first experimental implementation covers only source-state distinction and deterministic lexical/numeric-anchor comparison. It does not fetch sources, parse PDFs, perform OCR, prove semantic entailment, re-run statistical analysis, or certify a thesis.

## 10. Reuse from Obama-juncture

Obama-juncture remains closed and frozen as a separate historical case study. Its input corpus, political classifications, event data, thresholds, and reported outcomes are not imported into CEE as commercial validation.

Reusable engineering patterns are limited to explicitly named components:

- Evidence Gate source-state handling;
- token coverage, missing-token, numeric-anchor, and phrase-anchor diagnostics;
- source registry and provenance checks;
- no-lookahead controls;
- frozen evaluation cohorts, negative controls, deterministic output comparison, and run manifests.

The 0.692 result for EVT-0056 in the frozen Evidence Gate summary is a **69.2% lexical text-overlap score** for one record. It is not model accuracy, probability that the claim is true, source reliability, or semantic entailment. The Gate's 67/67 gate:passed result reports that the registered machine-checkable checks passed; it does not prove all historical interpretations. Separately, the v2 detector's frozen cold-test result was 5/6 anchors detected (83.3333%) with a 15.0943% false-positive rate on 53 specified control quarters; the training balanced accuracy was 75.463%. These are different metrics with different cohorts and must never be blended into one platform-wide percentage.

The Research profile may adopt the matcher algorithm as a diagnostic primitive, but it MUST label the metric lexical_coverage, retain its numerator/denominator or integer permille representation, record the tokenization policy/version, and leave semantic support unresolved until separate review.

## 11. Percentage and confidence policy

No bare percentage may be emitted as a generic confidence score. Every percentage-like result must identify:

- metric name and formula;
- numerator, denominator, and evaluation cohort;
- threshold and how it was selected;
- held-out status and sample size;
- version of the metric implementation;
- limitations and non-inferences.

Lexical coverage, benchmark hit rate, balanced accuracy, evidence-gate pass rate, supplier delivered ratio, supplier accepted ratio, and calibrated probability are distinct quantities. They are not interchangeable.

## 12. Integration and deployment shape

The intended product remains one versioned Python package and one API/reporting surface. Domain profiles are modules behind a stable profile contract. The orchestrator validates the profile, constructs the common run envelope, invokes only that profile's evaluator, and emits the same audit bundle shape with profile-specific result content.

Later UI, tenant isolation, database, ingestion/connectors, authentication, and billing are product layers above the same profile API. They are not duplicated per domain. Historical case studies can be attached as read-only fixtures or reference implementations only after independent licensing, schema, and regression review.

## 13. Non-negotiable isolation

- No profile may mutate another profile's status vocabulary or baselines.
- No LLM may alter an admitted source record, silently create a reviewed claim/evidence link, or issue the deterministic verdict.
- Missing source data is not an empty dataset; an empty dataset is not a failed fetch.
- A source text match is not proof of entailment.
- A detector signal is not a causal finding or a statement of motive.
- A passing software gate is not domain truth or external validity.
- A delivery ratio is not a quality assessment or supplier integrity score.
- A hash is not encryption, identity proof, or proof of truth.
- Existing CEE commitment tests remain regression gates as new profiles are added.

## 14. Implementation sequence

1. Shared profile registry, source outcome contract, and hash-sealed result envelope. **Implemented experimentally in this snapshot.**
2. Research source-claim lexical matcher with numeric and phrase anchors. **Implemented experimentally in this snapshot.**
3. Define accounting reconciliation record contract, exception vocabulary, and adjudicated golden tests. **First commercial validation increment; planned.**
4. Add structured-record ingestion and deterministic reconciliation service for the accounting profile. **Planned.**
5. Add multi-party project orchestration with variable participant roles and evidence-submission boundaries. **Planned.**
6. Add the narrow supplier delivery/acceptance ratio calculation with exact unit/scope and amendment handling. **Planned.**
7. Research bibliographic/source registry, contradiction links, dataset integrity, reproducibility, and method review. **Planned independent increments.**
8. Add credential, legal-record, and healthcare integrations only after authoritative access, privacy, and domain acceptance requirements are confirmed. **Future candidates.**
9. Design and threat-review origin-controlled encrypted evidence packages as a separate future phase. **Deferred.**
10. Independently reviewed pilots and profile-specific external validation. **Required before commercial claims.**

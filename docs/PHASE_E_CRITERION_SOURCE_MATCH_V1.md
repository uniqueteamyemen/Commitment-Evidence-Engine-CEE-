# Phase E — Criterion/Source Match Contract v1

**Contract ID:** `criterion-source-match`  
**Contract version:** `1.0.0`  
**Stable identifier:** `criterion-source-match-v1`  
**Status:** Pre-registration draft; no executable comparison is authorized by this document alone.

## 1. Purpose and ownership

This contract defines the evidence record used to compare a criterion quote with text captured from a cited source. It is a shared platform contract, not a frontend feature and not a domain-profile verdict.

Phase E owns candidate selection, deterministic text comparison, match-score calculation, and persistence of the evidence record. Phase F consumes the records for reporting and exact counts. Phase G may display and let reviewers inspect them, but must not calculate or reinterpret the score.

The record does not determine whether a commitment is true, fulfilled, legally sufficient, or semantically equivalent. It reports a reproducible textual-coverage measurement and preserves the source passage needed for human review.

## 2. Mandatory execution gate

A comparison record with a numeric score may be produced only after both prerequisites are satisfied:

- **Phase C — acquisition:** the source has been fetched or registered, retained as an immutable artifact, and assigned a stable source identity and content SHA-256.
- **Phase D — extraction:** text has been extracted from that artifact and linked to an exact, typed locator in the original source (for example, PDF page, DOCX paragraph, workbook cell range, HTML text range, or JSON path).

The source text, extracted text, and locator must refer to the same captured artifact version. A URL alone, an unverified search snippet, or a paraphrase is not sufficient.

If source content, extracted text, or a reliable locator is unavailable, the evaluation is `not_evaluable`; it must not be represented as a zero-percent match. OCR-derived text must retain its OCR provenance and must not be silently represented as native text extraction.

## 3. Five-field payload

The payload has exactly five top-level domain fields. The source identity and its exact position are grouped under `source_anchor`; this preserves the five-field contract without discarding either concept.

| Field | Required content |
|---|---|
| `criterion_quote` | The exact criterion-side text being checked. It is not rewritten or paraphrased during comparison. |
| `source_anchor` | Source identity, captured artifact identity/hash, extraction identity/version, and the exact typed locator supplied by Phase D. |
| `match_score` | The numeric score plus the metric, normalization, numerator, and denominator identifiers needed to reproduce it. Null only for a `not_evaluable` record. |
| `literal_source_quote` | The exact extracted source text selected at the locator. It must not be paraphrased, corrected, or rewritten. Null only for a `not_evaluable` record. |
| `scope_terms` | The exact terms or phrases used to constrain the candidate source passage. Preserve the supplied values and order. An empty list means no additional lexical scope filter. |

A record envelope also carries technical metadata outside the five-field payload:

- `record_id`
- `contract_id`
- `contract_version`
- `evaluation_status` (`evaluated` or `not_evaluable`)
- `reason_code` when `evaluation_status=not_evaluable`
- `created_at`, `run_id`, and a content hash for audit/replay

These envelope fields do not change the five-field payload.

## 4. Field requirements

### 4.1 `criterion_quote`

- Must be non-empty and retained exactly as supplied by the selected criterion version.
- Its parent criterion ID and criterion version must be available from the run/evidence lineage.
- It is the target token sequence for the v1 coverage metric.

### 4.2 `source_anchor`

The anchor must include:

- `source_id`: stable source-observation identity from Phase C.
- `artifact_id` and `artifact_sha256`: identity and SHA-256 of the captured source artifact.
- `extraction_id` and `extractor_version`: identity and version of the Phase D extraction result.
- `locator_type` and `locator`: typed, exact location from the extraction contract.

Phase E must persist the locator as supplied by Phase D. It must not infer a page, paragraph, cell, or character range from surrounding text. The locator must resolve against the same extraction version and source artifact hash recorded in the anchor.

### 4.3 `literal_source_quote`

- Must be the exact text returned by Phase D for the selected locator/window.
- It may contain extraction whitespace and line-break behavior; those are part of the captured extraction output.
- Phase E must not fix spelling, infer missing words, translate, summarize, or use an LLM to rewrite it.
- OCR provenance and extraction warnings remain attached through `source_anchor` or the linked extraction record.

### 4.4 `scope_terms`

- Each entry is a literal term or phrase used to constrain the candidate passage.
- The list is retained in its original order; no inferred synonyms, stemming, or translation may be inserted.
- For v1, every non-empty scope term must occur as an exact normalized token sequence in the selected candidate passage. If any required term is absent, the evaluation is `not_evaluable` with reason `SCOPE_NOT_SATISFIED`; do not emit a numeric match score.
- Scope terms define candidate selection. They are not added to the criterion token denominator and do not increase the match score.

## 5. Deterministic v1 score

The v1 score is named `ordered-token-coverage-v1`. It is a one-way coverage measure: it measures how much of the criterion quote appears in order in the literal source quote.

Normalization identifier: `unicode-nfc-casefold-v1`.

1. Normalize both strings to Unicode NFC.
2. Apply Unicode case-folding.
3. Treat Unicode punctuation and whitespace as token boundaries.
4. Preserve letters, numbers, and combining marks. Do not remove Arabic diacritics, normalize hamza variants, transliterate, stem, expand synonyms, translate, or perform semantic/model-based matching.
5. Compare the two token sequences using a longest-common-subsequence (LCS) calculation. Each source token occurrence can satisfy at most one target token occurrence; order is preserved.
6. Calculate:

   `percent = 100 × LCS(criterion_tokens, source_tokens) / criterion_token_count`

7. Store the integer numerator (`matched_token_count`), denominator (`criterion_token_count`), metric ID, normalization ID, and percentage rounded to two decimal places using decimal round-half-up.

A criterion quote that yields no tokens is invalid. A valid evaluated source quote with no matching tokens produces 0.00. Missing source text or missing locator is not a zero; it is `not_evaluable`.

This score is **not** semantic similarity, entailment, factual verification, or a truth probability. A score of 100.00 can still coexist with a material difference in negation, dates, conditions, attribution, or surrounding context. The literal quote and source locator must remain available for review; no threshold may turn this score alone into a final commitment verdict.

## 6. Evidence and replay invariants

- One record represents one criterion/source-anchor comparison. Do not collapse multiple sources into a single best score.
- Preserve the captured source artifact SHA-256, extraction version, locator, exact literal quote, scope terms, score method, normalization ID, and contract version.
- Replaying the same record with the same inputs and versions must produce the same numerator, denominator, and percentage.
- A changed artifact hash, extraction version, criterion quote, scope terms, or score method creates a distinct evaluation record; it must not overwrite the earlier result.
- Duplicate or related source observations remain distinct lineage records even when they share an upstream artifact. Any double-counting policy belongs to provenance/profile rules, not to this match metric.
- The evidence log must retain both evaluated and not-evaluable outcomes with explicit reason codes.

## 7. Phase boundaries

| Phase | Responsibility |
|---|---|
| C | Acquire source, preserve immutable artifact, source identity, and source hash. |
| D | Extract text and provide exact typed source locators and extraction provenance. |
| **E** | Apply scope terms, compare text, calculate the deterministic score, and persist the versioned evidence record. |
| F | Aggregate and report evidence records and exact counts without recalculating or changing the score. |
| G | Display the record, literal quote, source location, score, and review status; no matching logic belongs here. |

## 8. Non-goals

This contract does not implement source acquisition, file extraction, OCR, semantic claim verification, profile-specific pass/fail thresholds, report generation, or UI rendering. Those remain in their assigned phases.

**Activation rule:** implementation starts only after Phase C and Phase D provide the source text and exact locator contracts needed to satisfy this record. Until then, this document is a pre-registered schema and algorithm specification, not a claim that Phase E exists in the product.

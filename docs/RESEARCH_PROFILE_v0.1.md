# Research Claim-to-Source Review Profile v0.1

**Lifecycle:** experimental.  
**Profile ID:** `research.claim_source_review`  
**Version:** `0.1`.

## 1. Purpose

Provide a traceable first-pass review of whether extracted source text contains lexical and numeric anchors present in a research claim. The evaluator preserves missing terms and missing numbers so a researcher or supervisor can inspect the gap.

This profile is not a plagiarism detector, peer reviewer, truth engine, source-reliability oracle, or semantic entailment model.

## 2. Inputs

- `claim_id` and non-empty claim text;
- source identity and `SourceObservation` outcome;
- extracted source text only when the source outcome is `source_valid` or `source_partial`;
- evidence IDs that bind the acquired source artifact(s);
- explicit, timezone-aware `as_of`;
- stop-word policy supplied by the profile implementation.

The source outcome vocabulary is fixed:

| Outcome | Meaning | Lexical score |
|---|---|---|
| `source_valid` | Source checked; records and extracted text are present | Calculated |
| `source_empty` | Source checked; zero records and zero extracted text | Not calculated |
| `source_unavailable` | Source could not be reached | Not calculated |
| `source_fetch_failed` | Retrieval operation failed before a usable source record was obtained | Not calculated |
| `source_extraction_failed` | The source artifact was fetched, but no text could be extracted (for example, a scanned document without OCR) | Not calculated |
| `source_partial` | Some content was acquired but retrieval/extraction is incomplete | Diagnostic only; run remains incomplete |
| `source_not_checked` | No source check was performed | Not calculated |

An unavailable or failed source MUST NOT be converted into a zero lexical score. Zero is a measured comparison result; no score means no valid comparison occurred.

## 3. Matcher

The initial matcher follows the deterministic token and anchor approach used in Obama-juncture's frozen Evidence Gate:

- token intersection between the claim and source text;
- `lexical_coverage_permille` = matched unique claim tokens / unique non-stopword claim tokens × 1000;
- visible matched and missing token sets;
- exact numeric anchors extracted from the claim and missing from the source;
- optional contiguous Latin phrase anchor of three or more meaningful tokens.

No stemming, translation, embedding, LLM, or semantic inference is performed. The integer permille value is canonical; the display percentage is a formatted string.

## 4. Result interpretation

- `lexically_aligned`: all normalized claim tokens were found in the extracted source text.
- `lexical_gaps`: one or more normalized claim tokens were not found.
- `source_empty`, `source_unavailable`, `source_fetch_failed`, `source_extraction_failed`, `source_not_checked`: no lexical decision was possible.
- `source_partial`: a comparison may be shown, but acquisition is incomplete and the run status is `incomplete`.

None of these labels means that the source logically entails the claim. A human reviewer must inspect context, attribution, scope, dates, counterevidence, source authority, and whether the claim overstates what the source says.

## 5. No-lookahead and audit output

A source observation checked after `as_of` is rejected. Every generated result uses the shared `cee.assessment-envelope/0.1` wrapper with profile ID/version, run status, explicit `as_of`, canonical input SHA-256, evidence IDs, warnings, limitations, and output SHA-256.

For source text that was actually acquired, an evidence ID is mandatory. This links a lexical result to a recorded artifact rather than an untraceable text string.

## 6. Explicit exclusions in v0.1

- source fetching, crawling, DOI resolution, citation metadata reconciliation;
- PDF/Word parsing, OCR, table extraction, image/chart analysis;
- semantic entailment or contradictions beyond lexical/numeric diagnostics;
- dataset schema, sample size, missing-data, duplication, and integrity analysis;
- statistical recalculation or rerunning research scripts;
- methodological quality, causal inference, external validity, novelty, or thesis approval.

These remain later evaluators under this same profile and shared platform contract. They do not become separate products.

## 7. Acceptance requirements

1. Distinguish empty, unavailable, failed, partial, valid, and unchecked source states.
2. Never assign a numeric match score when no source text was validly acquired.
3. Keep the lexical metric integer-based and deterministic.
4. Preserve missing terms, missing numeric anchors, evidence IDs, and source outcome.
5. Reject a source check later than the assessment `as_of`.
6. Hash-seal the common result envelope.
7. Explicitly state that lexical alignment does not establish entailment or truth.

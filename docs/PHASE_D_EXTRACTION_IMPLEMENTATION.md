# Phase D — Format-aware Extraction

**Status: MERGED — 2026-12-13.** PR #19 merged into main at `c9f6290a1a649365c9c5608f8386003c7c9d04d2`. Post-merge CI passed: Kernel run `49054696097` (132 tests), MySQL/API run `49054696075` (58 tests; no new Alembic operations), and Frontend run `49054696077` (React/TypeScript production build). This document describes the merged implementation.

## Purpose and boundary

Extraction converts an immutable original or acquired page artifact into a separately stored, source-located extraction result. It does not change original bytes, normalize values, decide whether content is admissible evidence, approve a claim/evidence relationship, or invoke a profile evaluator. Those responsibilities remain in later platform stages.

The shared contract is versioned as 1.0.0. Each result records:
- deterministic extraction_id;
- the upstream Phase C source_id (source observation identity);
- source artifact ID and SHA-256, media type, and source name;
- extractor ID, extractor code version, composite extractor_version, and parser/runtime dependency versions;
- status, warnings, metadata, and ordered segments.

Every segment has a stable per-result ID, a typed segment kind, extracted value, explicit locator_type, locator value, and format-specific metadata. Text provenance is explicit: native or OCR. OCR text is not represented as native source text.

## Built-in adapters

| Format | Extracted representation | locator_type | Source locator |
|---|---|---|---|
| PDF | Page text and detected table rows/cells | pdf_page; pdf_table_region | 1-based page; table number and table bounding box in PDF points |
| DOCX | Headings, paragraphs, table cells | docx_paragraph; docx_table_cell | Paragraph index and paragraph ID where present; table, row, and column |
| XLSX | Non-empty cells, formula text, cached formula value where present | xlsx_cell | Sheet, cell address, row, and column |
| CSV | Ordered rows without guessing whether the first row is a header | csv_row | Logical row, physical line start/end, and column range; encoding and delimiter in metadata |
| HTML | Title, headings, text blocks, table rows, links, canonical URL | html_css_selector; html_table_row | CSS selector against the parsed original DOM, table selector/row, or link index |
| TXT | Non-empty lines | text_line | Line number and Unicode-code-point character offsets |
| JSON | Leaf values and empty containers | json_path | Stable JSONPath |
| Image / scanned PDF | OCR text when enabled | image_frame; pdf_page | Image frame or PDF page; OCR confidence and engine metadata |

XLSX formula strings are preserved separately from the cached value exposed by the workbook. The extractor does not calculate or refresh formulas. Source decimal values from JSON/XLSX, PDF table coordinates, and OCR confidence statistics are represented as decimal text in the result envelope, not binary floating-point values, so the canonical CEE serializer can hash every output deterministically without rejecting a valid extraction. The original source bytes remain available for exact numeric text review. PDF table detection depends on the PDF layout and may not recover every visually presented table.

OCR output is explicitly machine-recognized text. Tesseract confidence is an engine-reported diagnostic on its 0–100 scale, aggregated from recognized word confidences per page/frame; it is not a calibrated probability that the text is correct. OCR is opt-in for scanned PDFs and image extraction. OCR is not silently substituted for a native-text result.

## Outcomes

The extraction result distinguishes:
- extracted: one or more segments with no reported extraction limitation;
- partial: some content was extracted, but a warning or configured scan/segment limit applies;
- empty: the source was readable but yielded no content;
- unreadable: a known format could not be read reliably, its parser/runtime dependency is missing, or a configured source-size/format boundary prevented extraction;
- unsupported: no registered extractor recognizes the source format.

An acquisition failure remains an acquisition outcome; it is not rewritten as an empty extraction. Unsupported, unreadable, empty, and partial results are retained as result artifacts and extraction observations so a caller can inspect the reason.

## Persistence and worker flow

1. The API resolves the source input in the trusted tenant/case scope.
2. It finds the input's linked original and acquired page artifacts, together with their Phase C source observations. Sitemap XML control documents are not treated as evidence pages.
3. It registers one deterministic JobStage.EXTRACTION job per upstream source observation, source artifact, normalized options manifest, parser-runtime manifest, and retry policy. If two Phase C source observations point to the same deduplicated artifact, both lineages receive independent extraction jobs and extraction IDs.
4. The worker opens the original through ArtifactStore.open_verified; a source whose stored bytes fail the recorded SHA-256 or byte length is not extracted.
5. The adapter produces a canonical JSON result package with extraction_id, upstream source_id, extractor/runtime provenance, explicit locator_type values, and text provenance.
6. The package is stored as an extraction_result artifact with parent_artifact_id set to the immutable source artifact.
7. An InputArtifactRow preserves the input/result link, and a source_observations row records the result status, upstream Phase C source_id, extraction_id, source/result IDs, extractor/contract versions, parser-runtime manifest, option digest, segment count, warnings, and character count.

The existing MySQL tables, artifact store, and worker are reused; this increment does not introduce a new database table, object-storage service, or queue broker.

C1 local uploads create a file_upload source observation in the same database transaction as the input/artifact link. Historical local uploads that predate this observation receive a stable lazy source-observation backfill when first queued for extraction. The backfill points to the existing immutable artifact, uses its original creation timestamp, and does not modify the file bytes. C2 acquired pages retain their own per-resource source observations.

A repeated extraction request with identical input, upstream source observation, source artifact, contract version, parser-runtime manifest, options, and retry policy resolves to the same job ID. Handler replays reuse the prior extraction result only after verifying the stored derived artifact. A missing or corrupt derived result is regenerated from the verified original. This follows the worker's existing at-least-once execution model; it is not a claim of exactly-once execution across external side effects.

The extraction_id and source_id are distinct:
- source_id identifies the Phase C upload/acquisition observation that establishes where the source came from;
- extraction_id identifies one extraction performed by one extractor/runtime over that source observation.

The extraction observation row uses extraction_id as its own primary source_id; it stores the upstream Phase C source_id separately. API responses expose both identities separately so Phase E can populate its source_anchor without confusing the upstream source with the derived extraction record.

## API

- POST /cases/{case_id}/inputs/{input_id}/extractions — enqueue extraction jobs. Body fields: options and max_attempts.
- GET /cases/{case_id}/inputs/{input_id}/extractions — list extraction outcomes, the Phase C source_id, extraction_id, parser/runtime versions, and source/result references.
- Use the existing tenant-scoped artifact metadata/content endpoints to inspect or download the extraction JSON artifact. Retrieval verifies the recorded SHA-256 and byte length.

Extraction runs in the existing worker. Configure it through CEE_JOB_HANDLERS_MODULE=cee.acquisition.handlers:register_handlers, with the same CEE_DATABASE_URL and CEE_ARTIFACT_ROOT used by the API. That registration module registers both acquisition and extraction stage handlers.

## Configuration and dependencies

Install the backend and built-in extractors:

    python -m pip install -e ".[backend,extraction]"

For OCR support:

    python -m pip install -e ".[backend,extraction,ocr]"

The OCR extra installs the Python bindings and image library. A compatible Tesseract executable and the requested language data must also be installed on the worker host; the Python package alone does not install that operating-system executable. The actual Tesseract engine version is recorded in every OCR result and participates in its extraction identity.

Supported job options include:
- max_segments: maximum extracted segments in one result;
- max_cells: maximum XLSX cells scanned;
- max_archive_entries and max_archive_uncompressed_bytes: Office package expansion limits;
- max_json_depth: JSON traversal-depth bound;
- ocr, ocr_language, and ocr_dpi: explicit OCR behavior and parameters;
- CSV delimiter and quotechar.

Server-configured ceilings are validated before a job is registered. The worker also applies the configured maximum source-artifact size.

Optional third-party adapter modules can extend the registry through CEE_EXTRACTION_ADAPTER_MODULES; each module exposes register_extractors(registry). An extension declares its parser packages in runtime_dependencies and supplies an explicit locator_type for every new segment kind. The common result contract, persistence path, hashing, and source-lineage handling remain unchanged.

## Parser licensing and commercial distribution

The current PDF path uses pdfplumber and pdfminer.six; it does not include PyMuPDF. See the focused review in EXTRACTION_DEPENDENCY_LICENSES.md. The current adapter/parser components and known PDF/OCR runtime dependencies use permissive licenses, but the exact PDFium wheel, system libraries, OCR executable, trained-data files, and every transitive package still require a complete SBOM and license scan from the exact release image before commercial distribution. Runtime versions are recorded per extraction so a result can be tied to the parser stack that produced it.

## Verification scope

The branch adds unit coverage for every built-in format, explicit locator types, unsupported/unreadable/empty distinctions, segment and workbook scan limits, extension registration, and OCR provenance/confidence labeling. MySQL integration coverage exercises upload and Phase C source-observation creation, enqueue, worker execution, persisted result artifact retrieval, parent lineage, independent source lineage over deduplicated content, idempotent enqueue/replay, runtime mismatch rejection, and tenant-scoped denial. Results must pass on the exact pull-request head before the branch is considered accepted.

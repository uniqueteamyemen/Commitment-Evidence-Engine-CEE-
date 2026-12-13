# Deterministic Matching Contract Engine v1

**Contract schema:** `cee.match-contract/1.0`  
**Matching engine:** `1.0.0`  
**Lifecycle:** draft → approved/frozen → new draft revision  
**Purpose:** deterministic comparison of structured records from two explicitly selected source sets.

## 1. Contract operating model

A user creates a matching contract from an illustrative template or supplies a custom specification. While the contract is a **draft**, its fields, source mappings, normalizers, exact match keys, and display fields can be edited and validated.

An authorized actor approves a specific draft version. Approval binds the contract identity, version, parent version, name, template, complete specification, approver identity, and approval timestamp into a SHA-256 digest. The API refuses edits to an approved version. A change requires a new draft revision linked to the prior approved version.

The execution API accepts only an approved version and checks its digest before running. Individual record pairs are not sent for human approval, selection, correction, or confirmation. The engine reports deterministic results under the approved rules.

A run is immutable and is bound to its explicit input IDs, contract version, software identity when configured, and `as_of` cutoff.

## 2. Matching semantics

V1 implements one deterministic matching mode:

- `all_exact`: every declared key must be present exactly once and have an equal canonical normalized value.
- `one_to_one`: a record may correspond to no more than one record on the other side.
- `matched`: exactly one eligible record exists on each side for the complete key.
- `unmatched`: a complete key has no record on the other side.
- `ambiguous`: duplicate or competing complete keys exist on either side; no candidate is selected.
- `incomplete`: a required key is missing, duplicated within a record, invalid, or cannot be extracted under the frozen source binding.

Non-key fields are reported independently as `equal`, `different`, `missing_left`, `missing_right`, or `missing_both`. A difference in a non-key field does not silently cancel a match established by the explicit key rule.

V1 does not compute fuzzy similarity, text coverage, weights, confidence, probabilities, inferred thresholds, semantic equivalence, or AI judgements. Exact matching means equality after the normalizer explicitly named in the contract.

## 3. Contract specification

The specification has exactly these top-level fields:

- `schema_version`
- `template_id`
- `record_grouping`
- `fields`
- `matching`
- `display_fields`

Each field declares:

- `field_id`: stable contract-level field identifier;
- `value_path`: stable label used to collect the field's derived value;
- `value_type`, `normalizer_id`, and `normalizer_version`;
- `source_binding.left` and `source_binding.right`: independent source maps for the two input sides.

Example: left and right CSV sources may use different column orders.

```json
{
  "schema_version": "cee.match-contract/1.0",
  "template_id": "custom",
  "record_grouping": { "left": "csv_row", "right": "xlsx_cell" },
  "fields": [
    {
      "field_id": "thesis_record_id",
      "value_path": "thesis_record_id",
      "value_type": "identifier",
      "normalizer_id": "cee.identifier",
      "normalizer_version": "1.0.0",
      "source_binding": {
        "left": {
          "segment_kind": "csv_row",
          "locator_match": {},
          "value_selector": { "path": [0] }
        },
        "right": {
          "segment_kind": "csv_row",
          "locator_match": {},
          "value_selector": { "path": [2] }
        }
      }
    },
    {
      "field_id": "thesis_title",
      "value_path": "thesis_title",
      "value_type": "identifier",
      "normalizer_id": "cee.identifier",
      "normalizer_version": "1.0.0",
      "source_binding": {
        "left": {
          "segment_kind": "csv_row",
          "locator_match": {},
          "value_selector": { "path": [5] }
        },
        "right": {
          "segment_kind": "csv_row",
          "locator_match": {},
          "value_selector": { "path": [4] }
        }
      }
    }
  ],
  "matching": {
    "mode": "all_exact",
    "cardinality": "one_to_one",
    "keys": ["thesis_record_id"]
  },
  "display_fields": ["thesis_title"]
}
```

`value_path` is a field label, not a JSONPath expression or executable code. `value_selector` is a bounded sequence of literal object keys and/or zero-based array indexes. It has no expression language, wildcard, or code execution.

Supported normalizer pairs are the existing CEE types: `date/cee.date`, `datetime/cee.datetime`, `quantity/cee.quantity`, `currency/cee.currency`, `identifier/cee.identifier`, `party/cee.party`, and `event/cee.event`. V1 pins them to normalizer version `1.0.0`. Implicit unit or currency conversion, party identity resolution, transliteration, stemming, and semantic inference are not performed.

## 4. Source record grouping and field mapping

The contract declares independent record-grouping locator types for the left and right sides. Every field binding must use the extraction segment kind corresponding to that side's locator type. One side can be CSV while the other is XLSX, DOCX table cells, HTML table rows, or JSON-path values.

| Side-specific locator type | Extraction segment kind | Frozen source binding |
|---|---|---|
| `csv_row` | `csv_row` | Empty `locator_match`; `value_selector.path` selects a column index from the row array. |
| `xlsx_cell` | `xlsx_cell` | Exact worksheet name and/or column number in `locator_match`; the extracted cell value is used. |
| `docx_table_cell` | `docx_table_cell` | Exact table number and column number in `locator_match`; the extracted cell value is used. |
| `html_table_row` | `html_table_row` | Exact table selector in `locator_match`; `value_selector.path` selects a column in the extracted row array. |
| `json_path` | `json_value` | Exact `json_path_pattern`; v1 allows only the numeric array-index wildcard `[*]`. The extracted leaf value is used. |

Records are grouped within their input and source identities. CSV rows are represented by one evidence segment per row. XLSX cells are grouped by source, worksheet, and row. DOCX cells are grouped by source, table, and row. HTML table rows are grouped by source, table selector, and row. JSON leaf values are grouped by their exact parent JSONPath, retaining the array index.

The left and right mappings and locator types can differ. For example, the left input may be CSV while the right input is an XLSX workbook; institution and program may also use opposite column positions, or the field may come from a different named worksheet or table. The contract freezes both mappings together at approval. Neither grouping model nor field mapping can be changed during a run.

If an extracted segment does not match a declared field binding, it is not guessed or silently assigned to a nearby field. Unmapped/invalid records and missing key fields remain visible as incomplete records. The engine never infers row, column, worksheet, table, or JSON path locations.

## 5. Illustrative templates

`GET /matching/templates` returns two starter templates:

- `academic_thesis`: thesis record ID, student identifier, institution, program, degree level, thesis title, and award date. The default headerless CSV map uses columns 0–6; the sample exact key is thesis record ID.
- `legal_accountant`: professional registration number, professional name, registering authority, licence status, and expiry date. The default headerless CSV map uses columns 0–4; the sample exact key is professional registration number.

The examples are **illustrative mappings only**. They are not an official university requirement, accreditation standard, statutory accountants register, or proof that an award or licence is valid. Users must select the authoritative source datasets and review each side's mappings and match key before approving. Custom contract specifications are supported through the same validator.

The matcher reconciles records supplied to the case. It does not independently establish the authority of a university or regulator, authenticate the issuer, certify an academic award, decide whether a professional may practise, or assess professional fitness.

## 6. API lifecycle

| Operation | Endpoint |
|---|---|
| List illustrative templates | `GET /matching/templates` |
| Create a draft | `POST /cases/{case_id}/matching-contracts` |
| List latest contracts | `GET /cases/{case_id}/matching-contracts` |
| List versions | `GET /cases/{case_id}/matching-contracts/{contract_id}/versions` |
| Read a version | `GET /cases/{case_id}/matching-contracts/{contract_id}/versions/{contract_version_id}` |
| Edit a draft only | `PUT /cases/{case_id}/matching-contracts/{contract_id}/versions/{contract_version_id}` |
| Approve and freeze | `POST /cases/{case_id}/matching-contracts/{contract_id}/versions/{contract_version_id}/approve` |
| Create a new draft revision | `POST /cases/{case_id}/matching-contracts/{contract_id}/versions/{contract_version_id}/revisions` |
| Run an approved version | `POST /cases/{case_id}/matching-contracts/{contract_id}/versions/{contract_version_id}/runs` |
| Retrieve a stored run | `GET /cases/{case_id}/matching-runs/{run_id}` |

Each run request supplies `left_input_ids`, `right_input_ids`, and an offset-aware ISO-8601 `as_of` timestamp. The selected inputs must be distinct and belong to the same tenant/case. There is no implicit choice of “latest” input.

## 7. Evidence binding, no-lookahead, and replay

The run does not trust a client-supplied normalized value. For each declared field it:

1. loads evidence records from the selected input IDs within the tenant/case scope;
2. checks that the input was submitted, the source was acquired, and the evidence was registered by `as_of`;
3. reopens the original source and extraction artifacts through CEE's verified evidence service;
4. applies the left- or right-side selector and the contract's normalizer directly to the verified extracted segment;
5. records deterministic field-value IDs, raw and normalized values, normalizer version, source locator, artifact hashes, extraction identity, and input/output SHA-256 digests;
6. runs the exact key and cardinality rules and seals the result.

Inputs submitted after `as_of`, source observations checked after `as_of`, and evidence registered after `as_of` are excluded. Those selected inputs are reported as not yet visible. Inputs that are visible but have no eligible evidence are reported separately. A missing source or unsupported locator is not silently replaced.

The input manifest binds the contract version and approval digest, engine version, mandatory full software commit SHA, explicit input IDs, separate left/right grouping types, eligible evidence/source IDs, derived field-value IDs, exact locators, original and extraction artifact hashes, normalizer versions, derived values, and `as_of`. The run ID is derived from tenant/case scope, contract version, and input-manifest SHA-256. Replaying identical source data, contract, software identity, input IDs, and cutoff returns the existing run. New evidence recorded after a prior cutoff cannot alter that prior result.

The engine does not include mutable evidence-review status in its matching snapshot. Review and audit history remain available through CEE's separate evidence-review endpoints; a later reviewer action cannot alter an earlier deterministic matching result.

Matching execution is blocked unless `CEE_SOFTWARE_COMMIT_SHA` is set to the full 40-character deployed Git commit SHA. The same value is stored in the run record and input manifest. The run response also includes `artifact_sha256s`, `replay_command`, and `replay_request` so the original selection and cutoff can be reproduced exactly.

## 8. Scope and limitations

This backend vertical slice provides tenant-scoped contract lifecycle and run persistence, immutable approval digests, independent left/right source mappings, CSV/XLSX/DOCX-table/HTML-table/JSON-path grouping, deterministic exact one-to-one matching, no-lookahead, and run retrieval/replay.

It does not yet provide a graphical contract builder, authoritative university/regulator connectors, automated source-authority verification, fuzzy matching, direct external registry authentication, or the broader Phase F profile-run/report orchestration. It must not be described as an academic credential verification service or professional licence certification service until those authoritative source integrations and domain acceptance tests exist.

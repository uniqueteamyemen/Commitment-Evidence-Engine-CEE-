# Deterministic Matching Contracts v1

**Contract schema:** `cee.match-contract/1.0`  
**Engine version:** `1.0.0`  
**Implementation scope:** versioned contracts, source-bound field mapping, deterministic structured-record matching, tenant-scoped persistence, and replay.

## 1. Operating model

A matching contract is configured and revised while it is a **draft**. The approved specification fixes:

- the source record grouping rule;
- each field's extraction segment kind;
- the exact source locator filter, where required;
- the explicit value selector within a segment;
- the value type and normalizer ID/version;
- the exact match keys and one-to-one cardinality;
- the fields to display in the comparison.

Approval seals the complete contract identity, version, field map, and rules in a SHA-256 digest. The execution service accepts only that approved version and rechecks the digest before every run.

An approved version cannot be edited. A change creates a new draft revision whose parent is the previous approved version. Existing approvals and run records are retained. The same source data and contract version reproduce the same deterministic result; no person chooses or approves individual pairs.

## 2. What the engine decides

V1 supports one exact operation:

- Every declared key must be present exactly once in a source record.
- Each key compares by exact equality of its canonical normalized JSON value.
- All declared keys must match. There is no similarity percentage, fuzzy search, weighting, confidence score, or inferred threshold.
- Cardinality is fixed to `one_to_one`. Duplicate or competing keys are `ambiguous`; the engine never selects the first candidate.
- A missing, invalid, or multiply supplied key is `incomplete`, not `unmatched`.
- A valid key match remains a match even when a non-key field differs; the non-key field is reported separately as `different`.
- Record outcomes are `matched`, `unmatched`, `ambiguous`, and `incomplete`.

These are data-correspondence outcomes under a frozen field map. They do not establish the truth of the source data or the authority of its issuer.

## 3. Contract specification

The specification has exactly these top-level fields:

- `schema_version`
- `template_id`
- `record_grouping`
- `fields`
- `matching`
- `display_fields`

Each field has `field_id`, `value_path`, `value_type`, `normalizer_id`, `normalizer_version`, and `source_binding`.

Example for a headerless CSV source:

```json
{
  "schema_version": "cee.match-contract/1.0",
  "template_id": "custom",
  "record_grouping": { "locator_type": "csv_row" },
  "fields": [
    {
      "field_id": "thesis_record_id",
      "value_path": "thesis_record_id",
      "value_type": "identifier",
      "normalizer_id": "cee.identifier",
      "normalizer_version": "1.0.0",
      "source_binding": {
        "segment_kind": "csv_row",
        "locator_match": {},
        "value_selector": { "path": [0] }
      }
    },
    {
      "field_id": "thesis_title",
      "value_path": "thesis_title",
      "value_type": "identifier",
      "normalizer_id": "cee.identifier",
      "normalizer_version": "1.0.0",
      "source_binding": {
        "segment_kind": "csv_row",
        "locator_match": {},
        "value_selector": { "path": [5] }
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

`value_path` is a contract field label, not an executable path expression. `source_binding` is the actual frozen map from the extracted segment to that field.

A source selector is a bounded sequence of literal object keys and/or zero-based array indexes. It contains no expression language, code, or wildcard. If a selector or typed value cannot be resolved, the field receives an explicit invalid/incomplete diagnostic; the engine does not guess a nearby value.

V1 supports the existing CEE normalizers: `date/cee.date`, `datetime/cee.datetime`, `quantity/cee.quantity`, `currency/cee.currency`, `identifier/cee.identifier`, `party/cee.party`, and `event/cee.event`. Each is pinned to normalizer version `1.0.0`. Unit and currency conversions, party identity resolution, stemming, translation, and semantic inference are not implicit operations.

## 4. Source bindings by extraction format

The approved contract's `record_grouping.locator_type` selects the grouping model. Each field's source binding must declare the corresponding segment kind.

| Grouping type | Segment kind | Frozen field mapping |
|---|---|---|
| `csv_row` | `csv_row` | `value_selector.path` selects the column index from the row array. `locator_match` must be empty. |
| `xlsx_cell` | `xlsx_cell` | `locator_match` selects exact worksheet name and/or column number. The cell value is the field value. |
| `docx_table_cell` | `docx_table_cell` | `locator_match` selects exact table number and/or column number. The cell value is the field value. |
| `html_table_row` | `html_table_row` | `locator_match` selects the exact table selector; `value_selector.path` selects the column in the extracted row array. |
| `json_path` | `json_value` | `locator_match.json_path_pattern` selects an exact JSONPath leaf pattern. V1's only wildcard form is `[*]`, matching a numeric array index. The leaf value is the field value. |

For XLSX and DOCX, the field binding can constrain the worksheet/table and column so different cells from the same logical row become distinct record fields. The engine groups them using the source's exact row locator. For JSON, values are grouped by their exact parent JSONPath, preserving the array index as record identity.

The extractor's typed locator is retained as supplied. The matching engine does not infer a row, column, worksheet, table, paragraph, or JSON path.

## 5. Illustrative templates

`GET /matching/templates` returns two initial configurations:

- `academic_thesis`: seven fields for thesis record ID, student identifier, institution, program, degree, title, and award date. The default headerless CSV columns are positions 0 through 6; the exact thesis record ID is the sample match key.
- `legal_accountant`: five fields for professional registration number, name, registering authority, licence status, and expiry. The default headerless CSV columns are positions 0 through 4; the exact registration number is the sample match key.

These are **illustrative starting templates**, not official university requirements, an accreditation specification, a legal accountants register, or proof that a person holds a current licence. Their mappings and keys must be reviewed against the actual source datasets before approval. A `custom` contract may be supplied with its own explicit, validated specification.

The engine checks values from the supplied evidence. It does not discover whether an institution or professional register is authoritative; the operator must select and identify the source.

## 6. Lifecycle and API routes

| Operation | Endpoint |
|---|---|
| List templates | `GET /matching/templates` |
| Create a draft | `POST /cases/{case_id}/matching-contracts` |
| List contracts | `GET /cases/{case_id}/matching-contracts` |
| List contract versions | `GET /cases/{case_id}/matching-contracts/{contract_id}/versions` |
| Read a version | `GET /cases/{case_id}/matching-contracts/{contract_id}/versions/{contract_version_id}` |
| Edit a draft only | `PUT /cases/{case_id}/matching-contracts/{contract_id}/versions/{contract_version_id}` |
| Approve and freeze | `POST /cases/{case_id}/matching-contracts/{contract_id}/versions/{contract_version_id}/approve` |
| Create the next draft revision | `POST /cases/{case_id}/matching-contracts/{contract_id}/versions/{contract_version_id}/revisions` |
| Execute an approved version | `POST /cases/{case_id}/matching-contracts/{contract_id}/versions/{contract_version_id}/runs` |
| Retrieve a run | `GET /cases/{case_id}/matching-runs/{run_id}` |

A run request must provide two non-overlapping lists of input IDs and an offset-aware ISO-8601 `as_of` timestamp. The IDs must belong to the same tenant and case. There is no implicit selection of “latest” inputs.

## 7. Automatic execution, no-lookahead, and replay

After approval, a run automatically:

1. verifies the approved contract digest;
2. resolves only the explicitly selected inputs;
3. loads input, source, and evidence records visible by the supplied `as_of` cutoff;
4. reopens and verifies each registered source and extraction artifact;
5. applies the approved field selectors and normalizers directly to those exact extracted segments;
6. constructs logical records and executes the exact key/cardinality rule;
7. persists the result and its input/result hashes.

No operator has to map each row or approve each candidate after the contract is approved. The contract itself contains the mapping. Per-field derived values are run-bound and include deterministic field-value IDs, raw/normalized values, normalizer version, and input/output hashes; they are not mutable user-supplied normalization rows.

Inputs submitted after `as_of`, source observations checked after `as_of`, and evidence registered after `as_of` are excluded and reported separately. A missing source or unsupported locator remains an explicit gap; it is never silently replaced.

The input manifest binds the tenant/case scope, approved contract version and digest, engine version, software commit when configured, explicit input IDs, evidence/source IDs, field-value IDs, exact locators, source and extraction artifact hashes, normalizer versions, values, and `as_of`. The run ID is derived from the contract version and input-manifest SHA-256. Replaying identical source data, contract, software identity, input IDs, and cutoff returns the same run. A changed artifact, field map, contract revision, input selection, or cutoff produces a different input identity and run.

`software_commit_sha` is recorded when the runtime sets `CEE_SOFTWARE_COMMIT_SHA`; if absent it is explicitly null and is not proof of the build commit.

## 8. Evidence review and professional judgment

The evidence review state is retained as provenance metadata; it is not a per-match human approval step, and matching does not mutate review history.

The result does not certify a degree, verify a licence with its issuer, establish a person's identity, determine legal status or professional fitness, or issue a fraud/audit conclusion. A record correspondence is only as authoritative as the supplied source data and the approved contract's stated mapping.

## 9. Current implementation boundary

This backend vertical slice provides draft/approve/revise lifecycle, frozen source field maps, CSV/XLSX/DOCX-table/HTML-table/JSON-path bindings, deterministic one-to-one matching, tenant-scoped persistence, explicit `as_of`, replay, and run retrieval. It does not yet provide a graphical contract builder, direct registry/issuer integrations, automatic source-authority verification, fuzzy matching, or complete Phase F profile-run/report orchestration.

from __future__ import annotations

import copy
import unittest

from cee.matching.contracts import get_matching_template, validate_contract_spec
from cee.matching.engine import execute_matching
from cee.schema import canonical_bytes


_LOCATOR_TO_KIND = {
    "csv_row": "csv_row",
    "xlsx_cell": "xlsx_cell",
    "docx_table_cell": "docx_table_cell",
    "html_table_row": "html_table_row",
    "json_path": "json_value",
}


def matching_spec(locator_type: str = "csv_row") -> dict:
    if locator_type == "csv_row":
        bindings = [
            {"segment_kind": "csv_row", "locator_match": {}, "value_selector": {"path": [0]}},
            {"segment_kind": "csv_row", "locator_match": {}, "value_selector": {"path": [1]}},
        ]
    elif locator_type == "xlsx_cell":
        bindings = [
            {"segment_kind": "xlsx_cell", "locator_match": {"column": 1}, "value_selector": None},
            {"segment_kind": "xlsx_cell", "locator_match": {"column": 2}, "value_selector": None},
        ]
    elif locator_type == "html_table_row":
        bindings = [
            {"segment_kind": "html_table_row", "locator_match": {"table_selector": "table1"}, "value_selector": {"path": [0]}},
            {"segment_kind": "html_table_row", "locator_match": {"table_selector": "table1"}, "value_selector": {"path": [1]}},
        ]
    elif locator_type == "json_path":
        bindings = [
            {"segment_kind": "json_value", "locator_match": {"json_path_pattern": "$.theses[*].id"}, "value_selector": None},
            {"segment_kind": "json_value", "locator_match": {"json_path_pattern": "$.theses[*].title"}, "value_selector": None},
        ]
    else:
        bindings = [
            {"segment_kind": _LOCATOR_TO_KIND[locator_type], "locator_match": {"column": 1}, "value_selector": None},
            {"segment_kind": _LOCATOR_TO_KIND[locator_type], "locator_match": {"column": 2}, "value_selector": None},
        ]
    spec = {
        "schema_version": "cee.match-contract/1.0",
        "template_id": "custom",
        "record_grouping": {"locator_type": locator_type},
        "fields": [
            {
                "field_id": "thesis_record_id",
                "value_path": "thesis_record_id",
                "value_type": "identifier",
                "normalizer_id": "cee.identifier",
                "normalizer_version": "1.0.0",
                "source_binding": bindings[0],
            },
            {
                "field_id": "thesis_title",
                "value_path": "thesis_title",
                "value_type": "identifier",
                "normalizer_id": "cee.identifier",
                "normalizer_version": "1.0.0",
                "source_binding": bindings[1],
            },
        ],
        "matching": {
            "mode": "all_exact",
            "cardinality": "one_to_one",
            "keys": ["thesis_record_id"],
        },
        "display_fields": ["thesis_title"],
    }
    return validate_contract_spec(spec)


def source_row(
    *,
    input_id: str,
    source_id: str,
    evidence_id: str,
    locator_type: str = "csv_row",
    locator: dict | None = None,
    value_path: str | None = None,
    value: str | None = None,
    review_state: str = "pending",
) -> dict:
    field_value = None
    if value_path is not None:
        field_value = {
            "field_value_id": f"mval-{evidence_id}-{value_path}",
            "value_path": value_path,
            "value_type": "identifier",
            "normalizer_id": "cee.identifier",
            "normalizer_version": "1.0.0",
            "raw_value": value,
            "normalized_value": {"value": value, "case_sensitive": True},
            "input_sha256": "a" * 64,
            "output_sha256": "b" * 64,
            "source_binding": {},
            "source_artifact_id": f"artifact-{source_id}",
            "source_artifact_sha256": "c" * 64,
            "extraction_id": f"extraction-{source_id}",
            "extraction_artifact_id": f"extraction-artifact-{source_id}",
            "extraction_artifact_sha256": "d" * 64,
            "extractor_version": "csv-table/1.0.0",
        }
    return {
        "input_id": input_id,
        "source_id": source_id,
        "evidence_id": evidence_id,
        "review_state": review_state,
        "locator_type": locator_type,
        "locator": locator or {"row": 1},
        "field_value": field_value,
    }


def csv_record(input_id: str, source_id: str, evidence_id: str, record_id: str, title: str):
    return [
        source_row(
            input_id=input_id,
            source_id=source_id,
            evidence_id=evidence_id,
            value_path="thesis_record_id",
            value=record_id,
        ),
        source_row(
            input_id=input_id,
            source_id=source_id,
            evidence_id=evidence_id,
            value_path="thesis_title",
            value=title,
        ),
    ]


class MatchingContractTests(unittest.TestCase):
    def test_templates_freeze_explicit_csv_field_mappings(self):
        template = get_matching_template("academic_thesis")
        self.assertIn("illustrative", template["limitations"][0].lower())
        spec = validate_contract_spec(template["spec"])
        self.assertEqual(spec["matching"]["mode"], "all_exact")
        self.assertEqual(spec["matching"]["keys"], ["thesis_record_id"])
        self.assertEqual(spec["record_grouping"]["locator_type"], "csv_row")
        mapping = {item["field_id"]: item["source_binding"]["value_selector"]["path"] for item in spec["fields"]}
        self.assertEqual(mapping["thesis_record_id"], [0])
        self.assertEqual(mapping["thesis_title"], [5])

    def test_source_mapping_is_part_of_the_canonical_contract(self):
        spec = matching_spec()
        before = canonical_bytes(spec)
        spec["fields"][1]["source_binding"]["value_selector"]["path"] = [2]
        changed = validate_contract_spec(spec)
        self.assertNotEqual(before, canonical_bytes(changed))

    def test_contract_rejects_implicit_similarity_and_unknown_schema_fields(self):
        spec = matching_spec()
        spec["matching"]["mode"] = "fuzzy"
        with self.assertRaisesRegex(ValueError, "all_exact"):
            validate_contract_spec(spec)

        spec = matching_spec()
        spec["similarity_threshold"] = 0.9
        with self.assertRaisesRegex(ValueError, "fields mismatch"):
            validate_contract_spec(spec)

    def test_contract_rejects_unknown_field_types_without_runtime_type_error(self):
        spec = matching_spec()
        spec["fields"][0]["value_type"] = []
        with self.assertRaisesRegex(ValueError, "unsupported value_type"):
            validate_contract_spec(spec)

    def test_contract_rejects_source_selector_missing_for_csv_row(self):
        spec = matching_spec()
        spec["fields"][0]["source_binding"]["value_selector"] = None
        with self.assertRaisesRegex(ValueError, "value_selector is required"):
            validate_contract_spec(spec)

    def test_contract_rejects_wrong_segment_kind_for_grouping(self):
        spec = matching_spec()
        spec["fields"][0]["source_binding"]["segment_kind"] = "xlsx_cell"
        with self.assertRaisesRegex(ValueError, "segment_kind must be"):
            validate_contract_spec(spec)

    def test_unique_key_matches_and_non_key_difference_is_reported(self):
        spec = matching_spec()
        left = csv_record("input-left", "source-left", "evidence-left", "TH-001", "Systems Research")
        right = csv_record("input-right", "source-right", "evidence-right", "TH-001", "Systems Research Revised")
        result = execute_matching(spec=spec, left_rows=left, right_rows=right)

        self.assertEqual(result["left_summary"]["matched"], 1)
        self.assertEqual(result["right_summary"]["matched"], 1)
        item = result["left_records"][0]
        self.assertEqual(item["status"], "matched")
        states = {field["field_id"]: field["state"] for field in item["field_comparisons"]}
        self.assertEqual(states["thesis_record_id"], "equal")
        self.assertEqual(states["thesis_title"], "different")
        self.assertEqual(
            item["left"]["field_bindings"]["thesis_title"][0]["raw_value"],
            "Systems Research",
        )
        self.assertNotIn("confidence", result)
        self.assertNotIn("score", result)

    def test_duplicate_candidate_is_ambiguous_and_never_first_wins(self):
        spec = matching_spec()
        left = csv_record("input-left", "source-left", "evidence-left", "TH-001", "Systems")
        right = (
            csv_record("input-right", "source-right", "evidence-right-1", "TH-001", "Systems")
            + csv_record("input-right", "source-right", "evidence-right-2", "TH-001", "Systems")
        )
        result = execute_matching(spec=spec, left_rows=left, right_rows=right)

        self.assertEqual(result["left_summary"]["ambiguous"], 1)
        self.assertEqual(result["right_summary"]["ambiguous"], 2)
        self.assertEqual(result["left_records"][0]["status"], "ambiguous")
        self.assertEqual(len(result["left_records"][0]["candidate_right_record_ids"]), 2)

    def test_duplicate_left_records_without_right_candidate_are_ambiguous(self):
        spec = matching_spec()
        left = (
            csv_record("input-left", "source-left", "evidence-left-1", "TH-001", "Systems")
            + csv_record("input-left", "source-left", "evidence-left-2", "TH-001", "Systems")
        )
        result = execute_matching(spec=spec, left_rows=left, right_rows=[])
        self.assertEqual(result["left_summary"]["ambiguous"], 2)

    def test_one_to_one_duplicate_on_left_marks_all_contenders_ambiguous(self):
        spec = matching_spec()
        left = (
            csv_record("input-left", "source-left", "evidence-left-1", "TH-001", "Systems")
            + csv_record("input-left", "source-left", "evidence-left-2", "TH-001", "Systems")
        )
        right = csv_record("input-right", "source-right", "evidence-right", "TH-001", "Systems")
        result = execute_matching(spec=spec, left_rows=left, right_rows=right)

        self.assertEqual(result["left_summary"]["ambiguous"], 2)
        self.assertEqual(result["right_summary"]["ambiguous"], 1)

    def test_invalid_key_normalization_is_explicit_and_incomplete(self):
        spec = matching_spec()
        rows = [
            source_row(
                input_id="input-left",
                source_id="source-left",
                evidence_id="evidence-left",
                value_path="thesis_record_id",
                value="TH-004",
            )
        ]
        rows[0]["field_value"]["issue"] = "source_value_invalid"
        rows[0]["field_value"]["issue_detail"] = "source selector did not resolve"
        result = execute_matching(spec=spec, left_rows=rows, right_rows=[])

        self.assertEqual(result["left_summary"]["incomplete"], 1)
        record = result["left_records"][0]["left"]
        self.assertIn(
            "thesis_record_id:source_value_invalid",
            record["record_reasons"],
        )
        self.assertEqual(
            record["field_binding_issues"]["thesis_record_id"][0]["issue_detail"],
            "source selector did not resolve",
        )

    def test_duplicate_right_records_without_left_candidate_are_ambiguous(self):
        spec = matching_spec()
        right = (
            csv_record("input-right", "source-right", "evidence-right-1", "TH-005", "Systems")
            + csv_record("input-right", "source-right", "evidence-right-2", "TH-005", "Systems")
        )
        result = execute_matching(spec=spec, left_rows=[], right_rows=right)
        self.assertEqual(result["right_summary"]["ambiguous"], 2)

    def test_missing_key_field_is_incomplete_not_unmatched(self):
        spec = matching_spec()
        rows = [
            source_row(
                input_id="input-left",
                source_id="source-left",
                evidence_id="evidence-left",
                value_path="thesis_title",
                value="Systems Research",
            )
        ]
        result = execute_matching(spec=spec, left_rows=rows, right_rows=[])

        self.assertEqual(result["left_summary"]["incomplete"], 1)
        self.assertEqual(result["left_records"][0]["status"], "incomplete")

    def test_xlsx_cells_group_by_exact_sheet_and_row_locator(self):
        spec = matching_spec("xlsx_cell")
        left = [
            source_row(
                input_id="input-left", source_id="source-left", evidence_id="left-cell-a",
                locator_type="xlsx_cell", locator={"sheet": "Theses", "cell": "A2", "row": 2, "column": 1},
                value_path="thesis_record_id", value="TH-002",
            ),
            source_row(
                input_id="input-left", source_id="source-left", evidence_id="left-cell-b",
                locator_type="xlsx_cell", locator={"sheet": "Theses", "cell": "B2", "row": 2, "column": 2},
                value_path="thesis_title", value="Distributed Systems",
            ),
        ]
        right = [
            source_row(
                input_id="input-right", source_id="source-right", evidence_id="right-cell-a",
                locator_type="xlsx_cell", locator={"sheet": "Registry", "cell": "A7", "row": 7, "column": 1},
                value_path="thesis_record_id", value="TH-002",
            ),
            source_row(
                input_id="input-right", source_id="source-right", evidence_id="right-cell-b",
                locator_type="xlsx_cell", locator={"sheet": "Registry", "cell": "B7", "row": 7, "column": 2},
                value_path="thesis_title", value="Distributed Systems",
            ),
        ]
        result = execute_matching(spec=spec, left_rows=left, right_rows=right)
        self.assertEqual(result["left_summary"]["matched"], 1)
        self.assertEqual(result["right_summary"]["matched"], 1)
        self.assertEqual(len(result["left_records"][0]["left"]["evidence_ids"]), 2)

    def test_docx_table_cells_group_by_exact_table_and_row(self):
        spec = matching_spec("docx_table_cell")
        left = [
            source_row(
                input_id="input-left", source_id="source-left", evidence_id="left-docx-id",
                locator_type="docx_table_cell", locator={"table": 1, "row": 2, "column": 1},
                value_path="thesis_record_id", value="TH-006",
            ),
            source_row(
                input_id="input-left", source_id="source-left", evidence_id="left-docx-title",
                locator_type="docx_table_cell", locator={"table": 1, "row": 2, "column": 2},
                value_path="thesis_title", value="Distributed Records",
            ),
        ]
        right = [
            source_row(
                input_id="input-right", source_id="source-right", evidence_id="right-docx-id",
                locator_type="docx_table_cell", locator={"table": 3, "row": 7, "column": 1},
                value_path="thesis_record_id", value="TH-006",
            ),
            source_row(
                input_id="input-right", source_id="source-right", evidence_id="right-docx-title",
                locator_type="docx_table_cell", locator={"table": 3, "row": 7, "column": 2},
                value_path="thesis_title", value="Distributed Records",
            ),
        ]
        result = execute_matching(spec=spec, left_rows=left, right_rows=right)
        self.assertEqual(result["left_summary"]["matched"], 1)
        self.assertEqual(result["right_summary"]["matched"], 1)

    def test_html_table_rows_group_by_exact_table_selector_and_row(self):
        spec = matching_spec("html_table_row")
        left = [
            source_row(
                input_id="input-left", source_id="source-left", evidence_id="left-html",
                locator_type="html_table_row",
                locator={"table_selector": "table1", "row": 4},
                value_path="thesis_record_id", value="TH-007",
            ),
            source_row(
                input_id="input-left", source_id="source-left", evidence_id="left-html",
                locator_type="html_table_row",
                locator={"table_selector": "table1", "row": 4},
                value_path="thesis_title", value="Evidence Architecture",
            ),
        ]
        right = [
            source_row(
                input_id="input-right", source_id="source-right", evidence_id="right-html",
                locator_type="html_table_row",
                locator={"table_selector": "table1", "row": 9},
                value_path="thesis_record_id", value="TH-007",
            ),
            source_row(
                input_id="input-right", source_id="source-right", evidence_id="right-html",
                locator_type="html_table_row",
                locator={"table_selector": "table1", "row": 9},
                value_path="thesis_title", value="Evidence Architecture",
            ),
        ]
        result = execute_matching(spec=spec, left_rows=left, right_rows=right)
        self.assertEqual(result["left_summary"]["matched"], 1)
        self.assertEqual(result["right_summary"]["matched"], 1)

    def test_legal_accountant_template_is_separate_and_exact_keyed(self):
        template = get_matching_template("legal_accountant")
        spec = validate_contract_spec(template["spec"])
        self.assertEqual(spec["matching"]["keys"], ["professional_registration_number"])
        self.assertEqual(len(spec["fields"]), 5)
        self.assertEqual(
            spec["fields"][0]["source_binding"]["value_selector"]["path"],
            [0],
        )

    def test_json_leaf_values_group_by_their_exact_parent_object(self):
        spec = matching_spec("json_path")
        left = [
            source_row(
                input_id="input-left", source_id="source-left", evidence_id="json-left-id",
                locator_type="json_path", locator={"json_path": "$.theses[0].id"},
                value_path="thesis_record_id", value="TH-003",
            ),
            source_row(
                input_id="input-left", source_id="source-left", evidence_id="json-left-title",
                locator_type="json_path", locator={"json_path": "$.theses[0].title"},
                value_path="thesis_title", value="Data Systems",
            ),
        ]
        right = [
            source_row(
                input_id="input-right", source_id="source-right", evidence_id="json-right-id",
                locator_type="json_path", locator={"json_path": "$.theses[4].id"},
                value_path="thesis_record_id", value="TH-003",
            ),
            source_row(
                input_id="input-right", source_id="source-right", evidence_id="json-right-title",
                locator_type="json_path", locator={"json_path": "$.theses[4].title"},
                value_path="thesis_title", value="Data Systems",
            ),
        ]
        result = execute_matching(spec=spec, left_rows=left, right_rows=right)
        self.assertEqual(result["left_summary"]["matched"], 1)
        self.assertEqual(result["right_summary"]["matched"], 1)


if __name__ == "__main__":
    unittest.main()

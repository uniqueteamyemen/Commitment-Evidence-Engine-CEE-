from __future__ import annotations

import copy
import unittest

from cee.matching.contracts import (
    get_matching_template,
    source_binding_matches,
    validate_contract_spec,
)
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
            {"segment_kind": "json_value", "locator_match": {"json_path_pattern": '$[\"theses\"][*][\"id\"]'}, "value_selector": None},
            {"segment_kind": "json_value", "locator_match": {"json_path_pattern": '$[\"theses\"][*][\"title\"]'}, "value_selector": None},
        ]
    else:
        bindings = [
            {"segment_kind": _LOCATOR_TO_KIND[locator_type], "locator_match": {"table": 1, "column": 1}, "value_selector": None},
            {"segment_kind": _LOCATOR_TO_KIND[locator_type], "locator_match": {"table": 1, "column": 2}, "value_selector": None},
        ]
    spec = {
        "schema_version": "cee.match-contract/1.0",
        "template_id": "custom",
        "record_grouping": {"left": locator_type, "right": locator_type},
        "fields": [
            {
                "field_id": "thesis_record_id",
                "value_path": "thesis_record_id",
                "value_type": "identifier",
                "normalizer_id": "cee.identifier",
                "normalizer_version": "1.0.0",
                "source_binding": {"left": copy.deepcopy(bindings[0]), "right": copy.deepcopy(bindings[0])},
            },
            {
                "field_id": "thesis_title",
                "value_path": "thesis_title",
                "value_type": "identifier",
                "normalizer_id": "cee.identifier",
                "normalizer_version": "1.0.0",
                "source_binding": {"left": copy.deepcopy(bindings[1]), "right": copy.deepcopy(bindings[1])},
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
    def test_templates_freeze_explicit_left_and_right_csv_field_mappings(self):
        template = get_matching_template("academic_thesis")
        self.assertIn("illustrative", template["limitations"][0].lower())
        spec = validate_contract_spec(template["spec"])
        self.assertEqual(spec["matching"]["mode"], "all_exact")
        self.assertEqual(spec["matching"]["keys"], ["thesis_record_id"])
        self.assertEqual(spec["record_grouping"], {"left": "csv_row", "right": "csv_row"})
        fields = {item["field_id"]: item for item in spec["fields"]}
        self.assertEqual(fields["thesis_record_id"]["source_binding"]["left"]["value_selector"]["path"], [0])
        self.assertEqual(fields["thesis_title"]["source_binding"]["right"]["value_selector"]["path"], [5])

    def test_left_and_right_source_maps_can_differ_and_are_in_contract_hash(self):
        spec = matching_spec()
        before = canonical_bytes(spec)
        spec["fields"][1]["source_binding"]["right"]["value_selector"]["path"] = [2]
        changed = validate_contract_spec(spec)
        self.assertNotEqual(before, canonical_bytes(changed))
        self.assertEqual(changed["fields"][1]["source_binding"]["left"]["value_selector"]["path"], [1])
        self.assertEqual(changed["fields"][1]["source_binding"]["right"]["value_selector"]["path"], [2])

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

    def test_contract_requires_both_source_sides(self):
        spec = matching_spec()
        del spec["fields"][0]["source_binding"]["right"]
        with self.assertRaisesRegex(ValueError, "left and right"):
            validate_contract_spec(spec)

    def test_contract_rejects_missing_csv_selector_and_wrong_segment_kind(self):
        spec = matching_spec()
        spec["fields"][0]["source_binding"]["left"]["value_selector"] = None
        with self.assertRaisesRegex(ValueError, "value_selector is required"):
            validate_contract_spec(spec)
        spec = matching_spec()
        spec["fields"][0]["source_binding"]["right"]["segment_kind"] = "xlsx_cell"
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
        title = item["left"]["field_bindings"]["thesis_title"][0]
        self.assertEqual(title["raw_value"], "Systems Research")
        self.assertTrue(title["source_artifact_sha256"])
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

    def test_duplicate_right_records_without_left_candidate_are_ambiguous(self):
        spec = matching_spec()
        right = (
            csv_record("input-right", "source-right", "evidence-right-1", "TH-005", "Systems")
            + csv_record("input-right", "source-right", "evidence-right-2", "TH-005", "Systems")
        )
        result = execute_matching(spec=spec, left_rows=[], right_rows=right)
        self.assertEqual(result["right_summary"]["ambiguous"], 2)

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

    def test_missing_key_and_invalid_key_are_incomplete(self):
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

        invalid = csv_record("input-left", "source-left", "evidence-invalid", "TH-004", "Invalid")
        invalid[0]["field_value"]["issue"] = "source_value_invalid"
        invalid[0]["field_value"]["issue_detail"] = "source selector did not resolve"
        result = execute_matching(spec=spec, left_rows=invalid, right_rows=[])
        record = result["left_records"][0]["left"]
        self.assertEqual(result["left_summary"]["incomplete"], 1)
        self.assertIn("thesis_record_id:source_value_invalid", record["record_reasons"])
        self.assertEqual(
            record["field_binding_issues"]["thesis_record_id"][0]["issue_detail"],
            "source selector did not resolve",
        )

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
                locator_type="html_table_row", locator={"table_selector": "table1", "row": 4},
                value_path="thesis_record_id", value="TH-007",
            ),
            source_row(
                input_id="input-left", source_id="source-left", evidence_id="left-html",
                locator_type="html_table_row", locator={"table_selector": "table1", "row": 4},
                value_path="thesis_title", value="Evidence Architecture",
            ),
        ]
        right = [
            source_row(
                input_id="input-right", source_id="source-right", evidence_id="right-html",
                locator_type="html_table_row", locator={"table_selector": "table1", "row": 9},
                value_path="thesis_record_id", value="TH-007",
            ),
            source_row(
                input_id="input-right", source_id="source-right", evidence_id="right-html",
                locator_type="html_table_row", locator={"table_selector": "table1", "row": 9},
                value_path="thesis_title", value="Evidence Architecture",
            ),
        ]
        result = execute_matching(spec=spec, left_rows=left, right_rows=right)
        self.assertEqual(result["left_summary"]["matched"], 1)
        self.assertEqual(result["right_summary"]["matched"], 1)

    def test_json_leaf_values_group_by_their_exact_parent_object(self):
        spec = matching_spec("json_path")
        left = [
            source_row(
                input_id="input-left", source_id="source-left", evidence_id="json-left-id",
                locator_type="json_path", locator={"json_path": '$["theses"][0]["id"]'},
                value_path="thesis_record_id", value="TH-003",
            ),
            source_row(
                input_id="input-left", source_id="source-left", evidence_id="json-left-title",
                locator_type="json_path", locator={"json_path": '$["theses"][0]["title"]'},
                value_path="thesis_title", value="Data Systems",
            ),
        ]
        right = [
            source_row(
                input_id="input-right", source_id="source-right", evidence_id="json-right-id",
                locator_type="json_path", locator={"json_path": '$["theses"][4]["id"]'},
                value_path="thesis_record_id", value="TH-003",
            ),
            source_row(
                input_id="input-right", source_id="source-right", evidence_id="json-right-title",
                locator_type="json_path", locator={"json_path": '$["theses"][4]["title"]'},
                value_path="thesis_title", value="Data Systems",
            ),
        ]
        result = execute_matching(spec=spec, left_rows=left, right_rows=right)
        self.assertEqual(result["left_summary"]["matched"], 1)
        self.assertEqual(result["right_summary"]["matched"], 1)

    def test_left_csv_records_match_right_xlsx_records_under_independent_contract_maps(self):
        spec = matching_spec("csv_row")
        spec["record_grouping"]["right"] = "xlsx_cell"
        for item in spec["fields"]:
            item["source_binding"]["right"] = {
                "segment_kind": "xlsx_cell",
                "locator_match": {
                    "sheet": "Registry",
                    "column": 1 if item["field_id"] == "thesis_record_id" else 2,
                },
                "value_selector": None,
            }
        spec = validate_contract_spec(spec)

        left = csv_record(
            "input-left", "source-left", "left-csv-row", "TH-008", "Source Systems"
        )
        right = [
            source_row(
                input_id="input-right",
                source_id="source-right",
                evidence_id="right-xlsx-id",
                locator_type="xlsx_cell",
                locator={"sheet": "Registry", "cell": "A8", "row": 8, "column": 1},
                value_path="thesis_record_id",
                value="TH-008",
            ),
            source_row(
                input_id="input-right",
                source_id="source-right",
                evidence_id="right-xlsx-title",
                locator_type="xlsx_cell",
                locator={"sheet": "Registry", "cell": "B8", "row": 8, "column": 2},
                value_path="thesis_title",
                value="Source Systems",
            ),
        ]

        result = execute_matching(spec=spec, left_rows=left, right_rows=right)
        self.assertEqual(result["left_locator_type"], "csv_row")
        self.assertEqual(result["right_locator_type"], "xlsx_cell")
        self.assertEqual(result["left_summary"]["matched"], 1)
        self.assertEqual(result["right_summary"]["matched"], 1)
        self.assertEqual(result["left_records"][0]["status"], "matched")

    def test_source_locator_binding_is_side_specific_and_exact(self):
        csv_left = {
            "segment_kind": "csv_row",
            "locator_match": {},
            "value_selector": {"path": [0]},
        }
        xlsx_right = {
            "segment_kind": "xlsx_cell",
            "locator_match": {"sheet": "Registry", "column": 2},
            "value_selector": None,
        }
        self.assertTrue(source_binding_matches(
            locator_type="csv_row",
            locator={"row": 4},
            segment_kind="csv_row",
            source_binding=csv_left,
        ))
        self.assertTrue(source_binding_matches(
            locator_type="xlsx_cell",
            locator={"sheet": "Registry", "row": 8, "column": 2},
            segment_kind="xlsx_cell",
            source_binding=xlsx_right,
        ))
        self.assertFalse(source_binding_matches(
            locator_type="xlsx_cell",
            locator={"sheet": "Other", "row": 8, "column": 2},
            segment_kind="xlsx_cell",
            source_binding=xlsx_right,
        ))
        self.assertFalse(source_binding_matches(
            locator_type="xlsx_cell",
            locator={"sheet": "Registry", "row": 8, "column": 3},
            segment_kind="xlsx_cell",
            source_binding=xlsx_right,
        ))

    def test_json_path_field_binding_uses_extractor_exact_path_syntax(self):
        binding = {
            "segment_kind": "json_value",
            "locator_match": {"json_path_pattern": '$["theses"][*]["id"]'},
            "value_selector": None,
        }
        self.assertTrue(source_binding_matches(
            locator_type="json_path",
            locator={"json_path": '$["theses"][7]["id"]'},
            segment_kind="json_value",
            source_binding=binding,
        ))
        self.assertFalse(source_binding_matches(
            locator_type="json_path",
            locator={"json_path": '$["theses"][7]["title"]'},
            segment_kind="json_value",
            source_binding=binding,
        ))
        self.assertFalse(source_binding_matches(
            locator_type="json_path",
            locator={"json_path": '$["theses"]["first"]["id"]'},
            segment_kind="json_value",
            source_binding=binding,
        ))

    def test_legal_accountant_template_is_separate_and_exact_keyed(self):
        template = get_matching_template("legal_accountant")
        spec = validate_contract_spec(template["spec"])
        self.assertEqual(spec["matching"]["keys"], ["professional_registration_number"])
        self.assertEqual(len(spec["fields"]), 5)
        self.assertEqual(
            spec["fields"][0]["source_binding"]["left"]["value_selector"]["path"],
            [0],
        )


if __name__ == "__main__":
    unittest.main()

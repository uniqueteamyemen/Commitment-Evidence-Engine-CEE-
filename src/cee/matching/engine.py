"""Pure deterministic record matching; no persistence, models, or human decisions."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from typing import Any, Iterable

from ..schema import canonical_bytes


MATCHING_ENGINE_VERSION = "1.0.0"


def _json_parent_path(path: Any) -> str | None:
    if not isinstance(path, str) or not path.startswith("$"):
        return None
    if path == "$":
        return None
    if path.endswith("]"):
        start = path.rfind("[")
        if start <= 0:
            return None
        return path[:start]
    dot = path.rfind(".")
    if dot <= 0:
        return None
    return path[:dot]


def _record_group_key(row: dict[str, Any], locator_type: str) -> tuple[Any, ...] | None:
    locator = row.get("locator")
    if row.get("locator_type") != locator_type or not isinstance(locator, dict):
        return None
    base = (row["input_id"], row["source_id"], locator_type)

    if locator_type == "csv_row":
        return base + (row["evidence_id"],)
    if locator_type == "xlsx_cell":
        sheet, row_number = locator.get("sheet"), locator.get("row")
        if not isinstance(sheet, str) or not sheet or isinstance(row_number, bool) or not isinstance(row_number, int):
            return None
        return base + (sheet, row_number)
    if locator_type == "docx_table_cell":
        table, row_number = locator.get("table"), locator.get("row")
        if any(isinstance(value, bool) or not isinstance(value, int) or value < 1 for value in (table, row_number)):
            return None
        return base + (table, row_number)
    if locator_type == "html_table_row":
        table_selector, row_number = locator.get("table_selector"), locator.get("row")
        if not isinstance(table_selector, str) or not table_selector or isinstance(row_number, bool) or not isinstance(row_number, int):
            return None
        return base + (table_selector, row_number)
    if locator_type == "json_path":
        parent = _json_parent_path(locator.get("json_path"))
        if parent is None:
            return None
        return base + (parent,)
    return None


def _record_id(group_key: tuple[Any, ...]) -> str:
    digest = hashlib.sha256(canonical_bytes(list(group_key))).hexdigest()
    return "mrec-" + digest[:60]


def _public_record(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "record_id": record["record_id"],
        "input_id": record["input_id"],
        "source_id": record["source_id"],
        "locator_type": record["locator_type"],
        "locator_group": record["locator_group"],
        "evidence_ids": record["evidence_ids"],
        "source_locators": record["source_locators"],
        "field_value_ids": record["field_value_ids"],
        "record_state": record["record_state"],
        "record_reasons": record["record_reasons"],
        "fields": record["fields"],
        "field_bindings": record["field_bindings"],
        "field_binding_issues": record["field_binding_issues"],
    }


def _build_records(
    rows: Iterable[dict[str, Any]],
    *,
    spec: dict[str, Any],
    side: str,
) -> list[dict[str, Any]]:
    locator_type = spec["record_grouping"][side]
    field_defs = spec["fields"]
    field_by_path = {item["value_path"]: item for item in field_defs}
    grouped: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    unsupported: list[dict[str, Any]] = []

    for row in rows:
        key = _record_group_key(row, locator_type)
        if key is None:
            unsupported.append(row)
        else:
            grouped[key].append(row)

    records: list[dict[str, Any]] = []
    for key, group_rows in grouped.items():
        first = group_rows[0]
        field_values: dict[str, dict[str, Any]] = {}
        reasons: list[str] = []
        field_binding_issues: dict[str, list[dict[str, Any]]] = defaultdict(list)
        field_value_ids: set[str] = set()
        evidence_ids = sorted({item["evidence_id"] for item in group_rows})
        source_locators = sorted(
            {
                canonical_bytes({
                    "evidence_id": item["evidence_id"],
                    "locator_type": item["locator_type"],
                    "locator": item["locator"],
                }): {
                    "evidence_id": item["evidence_id"],
                    "locator_type": item["locator_type"],
                    "locator": item["locator"],
                }
                for item in group_rows
            }.values(),
            key=lambda item: (item["evidence_id"], item["locator_type"]),
        )

        for item in group_rows:
            field_value = item.get("field_value")
            if field_value is None:
                continue
            field_id = field_value.get("value_path")
            field_def = field_by_path.get(field_id)
            if field_def is None:
                continue
            field_values.setdefault(field_id, {"items": [], "issues": []})
            field_value_ids.add(field_value["field_value_id"])
            if field_value.get("issue"):
                field_values[field_id]["issues"].append(field_value["issue"])
                field_binding_issues[field_id].append({
                    "field_value_id": field_value["field_value_id"],
                    "issue": field_value["issue"],
                    "issue_detail": field_value.get("issue_detail"),
                    "evidence_id": item["evidence_id"],
                    "source_id": item["source_id"],
                    "locator_type": item["locator_type"],
                    "locator": item["locator"],
                    "source_artifact_id": field_value.get("source_artifact_id"),
                    "source_artifact_sha256": field_value.get("source_artifact_sha256"),
                    "extraction_id": field_value.get("extraction_id"),
                    "extraction_artifact_id": field_value.get("extraction_artifact_id"),
                    "extraction_artifact_sha256": field_value.get("extraction_artifact_sha256"),
                    "source_binding": field_value.get("source_binding"),
                    "input_sha256": field_value.get("input_sha256"),
                })
                continue
            if (
                field_value["value_type"] != field_def["value_type"]
                or field_value["normalizer_id"] != field_def["normalizer_id"]
                or field_value["normalizer_version"] != field_def["normalizer_version"]
            ):
                field_values[field_id]["issues"].append("normalizer_mismatch")
                continue
            field_values[field_id]["items"].append({
                "field_value_id": field_value["field_value_id"],
                "value": field_value["normalized_value"],
                "raw_value": field_value["raw_value"],
                "input_sha256": field_value["input_sha256"],
                "output_sha256": field_value["output_sha256"],
                "evidence_id": item["evidence_id"],
                "source_id": item["source_id"],
                "locator_type": item["locator_type"],
                "locator": item["locator"],
                "normalizer_id": field_value["normalizer_id"],
                "normalizer_version": field_value["normalizer_version"],
                "source_binding": field_value["source_binding"],
                "source_artifact_id": field_value["source_artifact_id"],
                "source_artifact_sha256": field_value["source_artifact_sha256"],
                "extraction_id": field_value["extraction_id"],
                "extraction_artifact_id": field_value["extraction_artifact_id"],
                "extraction_artifact_sha256": field_value["extraction_artifact_sha256"],
                "extractor_version": field_value["extractor_version"],
            })

        for field_def in field_defs:
            field_id = field_def["value_path"]
            state = field_values.setdefault(field_id, {"items": [], "issues": []})
            if state["issues"]:
                reasons.extend(f"{field_def['field_id']}:{issue}" for issue in sorted(set(state["issues"])))
            elif not state["items"]:
                reasons.append(f"{field_def['field_id']}:missing")
            elif len(state["items"]) > 1:
                reasons.append(f"{field_def['field_id']}:multiple_values")

        key_fields = [field_by_path[next(item["value_path"] for item in field_defs if item["field_id"] == field_id)]["value_path"] for field_id in spec["matching"]["keys"]]
        key_values: dict[str, Any] = {}
        key_complete = True
        for value_path in key_fields:
            state = field_values[value_path]
            if state["issues"] or len(state["items"]) != 1:
                key_complete = False
                break
            field_id = field_by_path[value_path]["field_id"]
            key_values[field_id] = state["items"][0]["value"]

        key_issue_prefixes = {
            f"{field_by_path[value_path]['field_id']}:"
            for value_path in key_fields
        }
        if any(any(reason.startswith(prefix) for prefix in key_issue_prefixes) for reason in reasons) or not key_complete:
            record_state = "incomplete"
        else:
            record_state = "ready"

        visible_fields = list(dict.fromkeys(spec["matching"]["keys"] + spec["display_fields"]))
        fields_by_id = {
            field_def["field_id"]: (
                state["items"][0]["value"]
                if len(state["items"]) == 1 and not state["issues"]
                else None
            )
            for field_def in field_defs
            for state in [field_values[field_def["value_path"]]]
            if field_def["field_id"] in visible_fields
        }
        records.append({
            "record_id": _record_id(key),
            "input_id": first["input_id"],
            "source_id": first["source_id"],
            "locator_type": locator_type,
            "locator_group": list(key[3:]),
            "evidence_ids": evidence_ids,
            "source_locators": source_locators,
            "field_value_ids": sorted(field_value_ids),
            "record_state": record_state,
            "record_reasons": sorted(set(reasons)),
            "fields": fields_by_id,
            "field_bindings": {
                field_def["field_id"]: list(field_values[field_def["value_path"]]["items"])
                for field_def in field_defs
                if field_values[field_def["value_path"]]["items"]
            },
            "field_binding_issues": {
                field_id: list(issues)
                for field_id, issues in field_binding_issues.items()
            },
            "key_values": key_values if key_complete else None,
        })

    for row in unsupported:
        key = (row["input_id"], row["source_id"], row["evidence_id"], row.get("locator_type"))
        digest = hashlib.sha256(canonical_bytes(list(key))).hexdigest()
        field_value = row.get("field_value")
        records.append({
            "record_id": "mrec-" + digest[:60],
            "input_id": row["input_id"],
            "source_id": row["source_id"],
            "locator_type": row.get("locator_type"),
            "locator_group": [],
            "evidence_ids": [row["evidence_id"]],
            "source_locators": [{
                "evidence_id": row["evidence_id"],
                "locator_type": row.get("locator_type"),
                "locator": row.get("locator"),
            }],
            "field_value_ids": [field_value["field_value_id"]] if field_value else [],
            "record_state": "incomplete",
            "record_reasons": ["unsupported_or_invalid_locator"],
            "fields": {},
            "field_bindings": {},
            "field_binding_issues": {},
            "key_values": None,
        })

    return sorted(records, key=lambda item: (item["input_id"], item["source_id"], item["record_id"]))


def _field_comparisons(
    left: dict[str, Any],
    right: dict[str, Any],
    spec: dict[str, Any],
) -> list[dict[str, Any]]:
    results = []
    field_ids = list(dict.fromkeys(spec["matching"]["keys"] + spec["display_fields"]))
    for field_id in field_ids:
        left_value = left["fields"].get(field_id)
        right_value = right["fields"].get(field_id)
        if left_value is None and right_value is None:
            state = "missing_both"
        elif left_value is None:
            state = "missing_left"
        elif right_value is None:
            state = "missing_right"
        elif canonical_bytes(left_value) == canonical_bytes(right_value):
            state = "equal"
        else:
            state = "different"
        results.append({
            "field_id": field_id,
            "state": state,
            "left_value": left_value,
            "right_value": right_value,
        })
    return results


def execute_matching(
    *,
    spec: dict[str, Any],
    left_rows: Iterable[dict[str, Any]],
    right_rows: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    """Match verified source-bound field values using all declared keys exactly."""
    left = _build_records(left_rows, spec=spec, side="left")
    right = _build_records(right_rows, spec=spec, side="right")
    right_by_key: dict[bytes, list[dict[str, Any]]] = defaultdict(list)
    left_by_key: dict[bytes, list[dict[str, Any]]] = defaultdict(list)

    for record in right:
        if record["record_state"] == "ready":
            right_by_key[canonical_bytes(record["key_values"])].append(record)
    for record in left:
        if record["record_state"] == "ready":
            left_by_key[canonical_bytes(record["key_values"])].append(record)

    left_results: list[dict[str, Any]] = []
    matched_right_ids: set[str] = set()
    right_status: dict[str, tuple[str, list[str]]] = {}

    for record in left:
        base = {"left": _public_record(record)}
        if record["record_state"] != "ready":
            left_results.append({
                **base,
                "status": "incomplete",
                "candidate_right_record_ids": [],
                "field_comparisons": [],
            })
            continue

        key = canonical_bytes(record["key_values"])
        candidates = right_by_key.get(key, [])
        competing_left = left_by_key.get(key, [])
        if len(competing_left) > 1 or len(candidates) > 1:
            candidate_ids = sorted(item["record_id"] for item in candidates)
            left_results.append({
                **base,
                "status": "ambiguous",
                "candidate_right_record_ids": candidate_ids,
                "field_comparisons": [],
            })
            related = sorted({item["record_id"] for item in competing_left})
            for candidate in candidates:
                right_status[candidate["record_id"]] = ("ambiguous", related)
        elif not candidates:
            left_results.append({
                **base,
                "status": "unmatched",
                "candidate_right_record_ids": [],
                "field_comparisons": [],
            })
        else:
            candidate = candidates[0]
            matched_right_ids.add(candidate["record_id"])
            right_status[candidate["record_id"]] = ("matched", [record["record_id"]])
            left_results.append({
                **base,
                "status": "matched",
                "candidate_right_record_ids": [candidate["record_id"]],
                "right": _public_record(candidate),
                "field_comparisons": _field_comparisons(record, candidate, spec),
            })

    right_results = []
    for record in right:
        if record["record_state"] != "ready":
            status, related = "incomplete", []
        elif record["record_id"] in right_status:
            status, related = right_status[record["record_id"]]
        else:
            key = canonical_bytes(record["key_values"])
            candidates = left_by_key.get(key, [])
            same_side = right_by_key.get(key, [])
            if len(candidates) > 1 or len(same_side) > 1:
                status, related = "ambiguous", sorted(item["record_id"] for item in candidates)
            else:
                status, related = "unmatched", []
        if record["record_id"] in matched_right_ids:
            status, related = "matched", [right_status[record["record_id"]][1][0]]
        right_results.append({
            "right": _public_record(record),
            "status": status,
            "related_left_record_ids": related,
        })

    def counts(records: list[dict[str, Any]], status_key: str) -> dict[str, int]:
        totals = {"matched": 0, "unmatched": 0, "ambiguous": 0, "incomplete": 0}
        for item in records:
            totals[item[status_key]] += 1
        return totals

    return {
        "engine_version": MATCHING_ENGINE_VERSION,
        "matching_mode": spec["matching"]["mode"],
        "cardinality": spec["matching"]["cardinality"],
        "left_locator_type": spec["record_grouping"]["left"],
        "right_locator_type": spec["record_grouping"]["right"],
        "left_summary": counts(left_results, "status"),
        "right_summary": counts(right_results, "status"),
        "left_records": left_results,
        "right_records": right_results,
    }

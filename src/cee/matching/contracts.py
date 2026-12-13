"""Strict matching-contract schema and illustrative domain templates."""

from __future__ import annotations

from copy import deepcopy
import json
import re
from typing import Any

from ..schema import canonical_bytes


MATCH_CONTRACT_SCHEMA = "cee.match-contract/1.0"
NORMALIZER_VERSION = "1.0.0"

_NORMALIZERS = {
    "date": "cee.date",
    "datetime": "cee.datetime",
    "quantity": "cee.quantity",
    "currency": "cee.currency",
    "identifier": "cee.identifier",
    "party": "cee.party",
    "event": "cee.event",
}

_GROUPING_TO_KIND = {
    "csv_row": "csv_row",
    "xlsx_cell": "xlsx_cell",
    "docx_table_cell": "docx_table_cell",
    "html_table_row": "html_table_row",
    "json_path": "json_value",
}
_GROUPING_TYPES = set(_GROUPING_TO_KIND)


def validate_source_selector(selector: Any) -> dict[str, list[str | int]] | None:
    """Validate an explicit, non-executable path into an extracted JSON value."""
    if selector is None:
        return None
    if not isinstance(selector, dict) or set(selector) != {"path"}:
        raise ValueError("source_binding.value_selector must contain exactly a path array")
    path = selector["path"]
    if not isinstance(path, list) or not 1 <= len(path) <= 32:
        raise ValueError("source_binding.value_selector.path must contain 1-32 path elements")
    normalized: list[str | int] = []
    for item in path:
        if isinstance(item, bool):
            raise ValueError("source selector elements cannot be booleans")
        if isinstance(item, str) and item:
            normalized.append(item)
        elif isinstance(item, int) and item >= 0:
            normalized.append(item)
        else:
            raise ValueError("source selector elements must be non-empty keys or non-negative indexes")
    return {"path": normalized}


def resolve_source_selector(raw_value: Any, selector: Any) -> Any:
    """Resolve only explicit object keys and array indexes; never evaluates a path expression."""
    normalized_selector = validate_source_selector(selector)
    try:
        value = json.loads(canonical_bytes(raw_value).decode("utf-8"))
    except (TypeError, ValueError) as exc:
        raise ValueError("extracted segment value is not canonical JSON") from exc
    if normalized_selector is None:
        return value
    for item in normalized_selector["path"]:
        if isinstance(item, str) and isinstance(value, dict) and item in value:
            value = value[item]
        elif isinstance(item, int) and isinstance(value, list) and item < len(value):
            value = value[item]
        else:
            raise ValueError("source selector does not resolve against the selected extracted segment")
    try:
        return json.loads(canonical_bytes(value).decode("utf-8"))
    except (TypeError, ValueError) as exc:
        raise ValueError("selected source value is not canonical JSON") from exc


def source_binding_matches(
    *,
    locator_type: str,
    locator: dict[str, Any],
    segment_kind: str,
    source_binding: dict[str, Any],
) -> bool:
    """Check an extracted segment against one frozen side-specific source binding."""
    if segment_kind != source_binding["segment_kind"]:
        return False
    selector = source_binding["locator_match"]
    if locator_type == "json_path":
        pattern = selector["json_path_pattern"]
        compiled = re.compile(re.escape(pattern).replace(re.escape("[*]"), r"\[\d+\]"))
        return compiled.fullmatch(locator.get("json_path", "")) is not None
    return all(locator.get(key) == value for key, value in selector.items())


def _field(
    field_id: str,
    value_type: str,
    *,
    column: int,
    segment_kind: str = "csv_row",
    locator_match: dict[str, Any] | None = None,
) -> dict[str, Any]:
    binding = {
        "segment_kind": segment_kind,
        "locator_match": locator_match or {},
        "value_selector": {"path": [column]} if segment_kind in {"csv_row", "html_table_row"} else None,
    }
    return {
        "field_id": field_id,
        "value_path": field_id,
        "value_type": value_type,
        "normalizer_id": _NORMALIZERS[value_type],
        "normalizer_version": NORMALIZER_VERSION,
        "source_binding": {
            "left": deepcopy(binding),
            "right": deepcopy(binding),
        },
    }


def _template_spec(template_id: str, *, locator_type: str = "csv_row") -> dict[str, Any]:
    if locator_type != "csv_row":
        raise ValueError("built-in templates default to CSV row inputs; other formats require explicit draft mapping")

    if template_id == "academic_thesis":
        fields = [
            _field("thesis_record_id", "identifier", column=0),
            _field("student_identifier", "identifier", column=1),
            _field("institution_code", "identifier", column=2),
            _field("program_code", "identifier", column=3),
            _field("degree_level", "identifier", column=4),
            _field("thesis_title", "identifier", column=5),
            _field("award_date", "date", column=6),
        ]
        keys = ["thesis_record_id"]
        display = [item["field_id"] for item in fields if item["field_id"] not in keys]
    elif template_id == "legal_accountant":
        fields = [
            _field("professional_registration_number", "identifier", column=0),
            _field("professional_name", "identifier", column=1),
            _field("registering_authority", "identifier", column=2),
            _field("license_status", "identifier", column=3),
            _field("license_expiry", "date", column=4),
        ]
        keys = ["professional_registration_number"]
        display = [item["field_id"] for item in fields if item["field_id"] not in keys]
    else:
        raise ValueError(f"unsupported matching template: {template_id}")

    return {
        "schema_version": MATCH_CONTRACT_SCHEMA,
        "template_id": template_id,
        "record_grouping": {"left": locator_type, "right": locator_type},
        "fields": fields,
        "matching": {"mode": "all_exact", "cardinality": "one_to_one", "keys": keys},
        "display_fields": display,
    }


_TEMPLATES: dict[str, dict[str, Any]] = {
    "academic_thesis": {
        "template_id": "academic_thesis",
        "name": "Academic thesis record matching",
        "description": (
            "Match thesis records using an exact thesis-record identifier. The initial CSV mapping "
            "assumes a headerless seven-column file; left and right field-to-column mappings can be edited independently in draft."
        ),
        "limitations": [
            "Illustrative configuration only; not a university, ministry, or accreditation standard.",
            "The engine compares supplied records; it does not certify a thesis, author, degree, or institution.",
            "Default column positions assume: record ID, student ID, institution, program, degree, title, award date.",
            "Select and verify an authoritative issuing source before approval; the template does not authenticate a source.",
        ],
        "suggested_grouping_types": ["csv_row", "xlsx_cell", "docx_table_cell", "html_table_row", "json_path"],
        "spec": _template_spec("academic_thesis"),
    },
    "legal_accountant": {
        "template_id": "legal_accountant",
        "name": "Legally certified accountant record matching",
        "description": (
            "Match accountant-register records using an exact professional registration number. "
            "The initial CSV mapping assumes a headerless five-column file; left and right field-to-column mappings can be edited independently in draft."
        ),
        "limitations": [
            "Illustrative configuration only; not an authoritative licensing or statutory-register rule.",
            "The engine does not determine legal qualification, active practice rights, or professional fitness.",
            "Default column positions assume: registration number, name, registering authority, licence status, expiry date.",
            "Select and verify an authoritative professional register before approval; the template does not authenticate a source.",
        ],
        "suggested_grouping_types": ["csv_row", "xlsx_cell", "docx_table_cell", "html_table_row", "json_path"],
        "spec": _template_spec("legal_accountant"),
    },
}


def get_matching_templates() -> tuple[dict[str, Any], ...]:
    """Return isolated copies of illustrative built-in template definitions."""
    return tuple(deepcopy(_TEMPLATES[key]) for key in sorted(_TEMPLATES))


def get_matching_template(template_id: str) -> dict[str, Any]:
    try:
        return deepcopy(_TEMPLATES[template_id])
    except KeyError as exc:
        raise ValueError(f"unknown matching template: {template_id}") from exc


def _validate_locator_match(
    locator_type: str,
    value: Any,
    *,
    field_id: str,
    side: str,
) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{field_id}.source_binding.{side}.locator_match must be an object")
    if locator_type == "csv_row":
        if value:
            raise ValueError("csv_row locator_match must be empty; source selection uses value_selector")
    elif locator_type == "xlsx_cell":
        if not value or set(value) - {"sheet", "column"}:
            raise ValueError("xlsx_cell locator_match must contain sheet and/or column only")
        if "sheet" in value and (not isinstance(value["sheet"], str) or not value["sheet"]):
            raise ValueError("xlsx_cell locator_match.sheet must be a non-empty string")
        if "column" in value and (isinstance(value["column"], bool) or not isinstance(value["column"], int) or value["column"] < 1):
            raise ValueError("xlsx_cell locator_match.column must be a positive integer")
    elif locator_type == "docx_table_cell":
        if not value or set(value) - {"table", "column"}:
            raise ValueError("docx_table_cell locator_match must contain table and/or column only")
        for name in ("table", "column"):
            if name in value and (
                isinstance(value[name], bool) or not isinstance(value[name], int) or value[name] < 1
            ):
                raise ValueError(f"docx_table_cell locator_match.{name} must be a positive integer")
    elif locator_type == "html_table_row":
        if not value or set(value) != {"table_selector"}:
            raise ValueError("html_table_row locator_match must contain the exact table_selector")
        if not isinstance(value["table_selector"], str) or not value["table_selector"]:
            raise ValueError("html_table_row table_selector must be a non-empty string")
    elif locator_type == "json_path":
        if set(value) != {"json_path_pattern"}:
            raise ValueError("json_path locator_match must contain json_path_pattern")
        pattern = value["json_path_pattern"]
        if not isinstance(pattern, str) or not pattern.startswith("$") or len(pattern) > 1024:
            raise ValueError("json_path_pattern must be a bounded JSONPath string starting with '$'")
        if "*" in pattern.replace("[*]", ""):
            raise ValueError("JSONPath wildcard must use the exact [*] array-index form")
        re.compile(re.escape(pattern).replace(re.escape("[*]"), r"\[\d+\]"))
    try:
        return json.loads(canonical_bytes(value).decode("utf-8"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_id}.source_binding.{side}.locator_match must be canonical JSON") from exc


def _validate_side_binding(
    *,
    locator_type: str,
    expected_kind: str,
    field_id: str,
    side: str,
    binding: Any,
) -> dict[str, Any]:
    if not isinstance(binding, dict) or set(binding) != {"segment_kind", "locator_match", "value_selector"}:
        raise ValueError(
            f"{field_id}.source_binding.{side} must contain segment_kind, locator_match, and value_selector"
        )
    if binding["segment_kind"] != expected_kind:
        raise ValueError(
            f"{field_id}.source_binding.{side}.segment_kind must be {expected_kind!r} for {locator_type}"
        )
    locator_match = _validate_locator_match(
        locator_type,
        binding["locator_match"],
        field_id=field_id,
        side=side,
    )
    selector = validate_source_selector(binding["value_selector"])
    if locator_type in {"csv_row", "html_table_row"} and selector is None:
        raise ValueError(f"{field_id}.source_binding.{side}.value_selector is required for row-based arrays")
    if locator_type in {"xlsx_cell", "docx_table_cell", "json_path"} and selector is not None:
        raise ValueError(f"{field_id}.source_binding.{side}.value_selector must be null for scalar segments")
    if locator_type in {"xlsx_cell", "docx_table_cell", "html_table_row"} and not locator_match:
        raise ValueError(f"{field_id}.source_binding.{side}.locator_match must identify the field's source position")
    return {
        "segment_kind": expected_kind,
        "locator_match": locator_match,
        "value_selector": selector,
    }


def validate_contract_spec(spec: Any) -> dict[str, Any]:
    """Validate and canonical-copy a fully source-bound deterministic contract."""
    if not isinstance(spec, dict):
        raise ValueError("contract spec must be a JSON object")

    required_top = {
        "schema_version",
        "template_id",
        "record_grouping",
        "fields",
        "matching",
        "display_fields",
    }
    if set(spec) != required_top:
        missing = sorted(required_top - set(spec))
        extra = sorted(set(spec) - set(required_top))
        raise ValueError(f"contract spec fields mismatch; missing={missing}, extra={extra}")

    if spec["schema_version"] != MATCH_CONTRACT_SCHEMA:
        raise ValueError(f"schema_version must be {MATCH_CONTRACT_SCHEMA}")
    template_id = spec["template_id"]
    if not isinstance(template_id, str) or template_id not in {*_TEMPLATES.keys(), "custom"}:
        raise ValueError("template_id must be academic_thesis, legal_accountant, or custom")

    grouping = spec["record_grouping"]
    if not isinstance(grouping, dict) or set(grouping) != {"left", "right"}:
        raise ValueError("record_grouping must contain independent left and right locator types")
    locator_types = {}
    expected_kinds = {}
    for side in ("left", "right"):
        locator_type = grouping[side]
        if not isinstance(locator_type, str) or locator_type not in _GROUPING_TYPES:
            raise ValueError(
                f"record_grouping.{side} must be one of: {', '.join(sorted(_GROUPING_TYPES))}"
            )
        locator_types[side] = locator_type
        expected_kinds[side] = _GROUPING_TO_KIND[locator_type]

    fields = spec["fields"]
    if not isinstance(fields, list) or not 1 <= len(fields) <= 100:
        raise ValueError("fields must contain 1-100 field definitions")

    seen_ids: set[str] = set()
    seen_paths: set[str] = set()
    copied_fields: list[dict[str, Any]] = []
    for index, field in enumerate(fields):
        if not isinstance(field, dict):
            raise ValueError(f"fields[{index}] must be an object")
        expected = {
            "field_id", "value_path", "value_type", "normalizer_id",
            "normalizer_version", "source_binding",
        }
        if set(field) != expected:
            raise ValueError(f"fields[{index}] must contain exactly {', '.join(sorted(expected))}")
        for name in ("field_id", "value_path"):
            value = field[name]
            if not isinstance(value, str) or not value.strip() or len(value) > (80 if name == "field_id" else 512):
                raise ValueError(f"fields[{index}].{name} must be a non-empty bounded string")
        field_id = field["field_id"].strip()
        value_path = field["value_path"].strip()
        if field_id in seen_ids:
            raise ValueError(f"duplicate field_id: {field_id}")
        if value_path in seen_paths:
            raise ValueError(f"duplicate value_path: {value_path}")
        seen_ids.add(field_id)
        seen_paths.add(value_path)

        value_type = field["value_type"]
        if not isinstance(value_type, str) or value_type not in _NORMALIZERS:
            raise ValueError(f"unsupported value_type for field {field_id}")
        if not isinstance(field["normalizer_id"], str) or field["normalizer_id"] != _NORMALIZERS[value_type]:
            raise ValueError(f"normalizer_id does not match value_type for field {field_id}")
        if not isinstance(field["normalizer_version"], str) or field["normalizer_version"] != NORMALIZER_VERSION:
            raise ValueError(
                f"normalizer_version for {field_id} is unsupported; installed version is {NORMALIZER_VERSION}"
            )

        source_binding = field["source_binding"]
        if not isinstance(source_binding, dict) or set(source_binding) != {"left", "right"}:
            raise ValueError(f"{field_id}.source_binding must contain independent left and right mappings")
        copied_fields.append({
            "field_id": field_id,
            "value_path": value_path,
            "value_type": value_type,
            "normalizer_id": field["normalizer_id"],
            "normalizer_version": field["normalizer_version"],
            "source_binding": {
                side: _validate_side_binding(
                    locator_type=locator_types[side],
                    expected_kind=expected_kinds[side],
                    field_id=field_id,
                    side=side,
                    binding=source_binding[side],
                )
                for side in ("left", "right")
            },
        })

    matching = spec["matching"]
    if not isinstance(matching, dict) or set(matching) != {"mode", "cardinality", "keys"}:
        raise ValueError("matching must contain exactly mode, cardinality, and keys")
    if matching["mode"] != "all_exact":
        raise ValueError("v1 supports only the explicit all_exact matching mode")
    if matching["cardinality"] != "one_to_one":
        raise ValueError("v1 supports only one_to_one cardinality")
    keys = matching["keys"]
    if not isinstance(keys, list) or not keys:
        raise ValueError("matching.keys must contain at least one exact-match field")
    if any(not isinstance(item, str) or item not in seen_ids for item in keys):
        raise ValueError("matching.keys must reference defined field_id values")
    if len(keys) != len(set(keys)):
        raise ValueError("matching.keys cannot contain duplicate field IDs")

    display_fields = spec["display_fields"]
    if (
        not isinstance(display_fields, list)
        or any(not isinstance(item, str) or item not in seen_ids for item in display_fields)
        or len(display_fields) != len(set(display_fields))
    ):
        raise ValueError("display_fields must contain unique defined field_id values")

    copied = {
        "schema_version": MATCH_CONTRACT_SCHEMA,
        "template_id": template_id,
        "record_grouping": locator_types,
        "fields": copied_fields,
        "matching": {"mode": "all_exact", "cardinality": "one_to_one", "keys": list(keys)},
        "display_fields": list(display_fields),
    }
    return json.loads(canonical_bytes(copied).decode("utf-8"))

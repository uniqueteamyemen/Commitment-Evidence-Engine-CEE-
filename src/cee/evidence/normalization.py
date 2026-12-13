"""Deterministic, explicit normalization for values anchored to evidence.

This module never infers facts from free text, converts units/currencies, or
resolves party identities. Each normalizer has a fixed, replayable version.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
import json
import re
import unicodedata
from typing import Any

from ..schema import SchemaValidationError, canonical_bytes, format_timestamp, parse_timestamp


NORMALIZATION_CONTRACT = "cee-evidence-normalization-v1"
NORMALIZER_VERSION = "1.0.0"

_NORMALIZER_IDS = {
    "date": "cee.date",
    "datetime": "cee.datetime",
    "quantity": "cee.quantity",
    "currency": "cee.currency",
    "identifier": "cee.identifier",
    "party": "cee.party",
    "event": "cee.event",
}
_DECIMAL_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CURRENCY_RE = re.compile(r"^[A-Za-z]{3}$")


def _json_copy(value: Any) -> Any:
    """Validate and copy a JSON value using CEE's integer-only canonical rules."""
    try:
        return json.loads(canonical_bytes(value).decode("utf-8"))
    except (SchemaValidationError, TypeError, ValueError) as exc:
        raise ValueError("raw_value must be JSON-compatible and must not contain binary floats") from exc


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value


def _normalized_text(value: Any, field: str, *, collapse_whitespace: bool = False) -> str:
    text = unicodedata.normalize("NFC", _required_text(value, field).strip())
    if collapse_whitespace:
        text = " ".join(text.split())
    if not text:
        raise ValueError(f"{field} must be a non-empty string")
    return text


def _decimal_string(value: Any, field: str = "amount") -> str:
    text = _required_text(value, field)
    if len(text) > 128 or _DECIMAL_RE.fullmatch(text) is None:
        raise ValueError(f"{field} must be a plain decimal string without exponent notation")
    try:
        number = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"{field} is not a valid decimal") from exc
    if not number.is_finite():
        raise ValueError(f"{field} must be finite")
    normalized = format(number, "f")
    if "." in normalized:
        normalized = normalized.rstrip("0").rstrip(".")
    if normalized in {"", "-0", "+0"}:
        normalized = "0"
    return normalized


def _object(value: Any, field: str, *, required: set[str], optional: set[str] = set()) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be a JSON object")
    keys = set(value)
    missing = required - keys
    extra = keys - required - optional
    if missing:
        raise ValueError(f"{field} is missing required fields: {', '.join(sorted(missing))}")
    if extra:
        raise ValueError(f"{field} contains unsupported fields: {', '.join(sorted(extra))}")
    return value


def normalize_typed_value(value_type: str, raw_value: Any) -> dict[str, Any]:
    """Return a versioned deterministic form while retaining the exact raw JSON value."""
    if not isinstance(value_type, str) or value_type not in _NORMALIZER_IDS:
        raise ValueError(f"value_type must be one of: {', '.join(sorted(_NORMALIZER_IDS))}")

    raw = _json_copy(raw_value)
    transformations: list[str]

    if value_type == "date":
        text = _required_text(raw, "date").strip()
        if _DATE_RE.fullmatch(text) is None:
            raise ValueError("date must use the unambiguous YYYY-MM-DD format")
        try:
            normalized_date = date.fromisoformat(text).isoformat()
        except ValueError as exc:
            raise ValueError("date is not a valid calendar date") from exc
        normalized = {"date": normalized_date}
        transformations = ["trim_outer_whitespace", "validate_iso8601_calendar_date"]

    elif value_type == "datetime":
        text = _required_text(raw, "datetime").strip()
        try:
            normalized_datetime = format_timestamp(parse_timestamp(text, "datetime"))
        except SchemaValidationError as exc:
            raise ValueError(str(exc)) from exc
        normalized = {"datetime": normalized_datetime}
        transformations = [
            "trim_outer_whitespace",
            "require_explicit_timezone_offset",
            "convert_to_utc",
            "serialize_iso8601_utc",
        ]

    elif value_type == "quantity":
        item = _object(raw, "quantity", required={"amount", "unit_code"})
        amount = _decimal_string(item["amount"])
        unit_code = _normalized_text(item["unit_code"], "unit_code")
        normalized = {"amount": amount, "unit_code": unit_code}
        transformations = [
            "canonicalize_decimal_string",
            "normalize_unit_code_unicode_and_outer_whitespace",
            "preserve_declared_unit_without_conversion",
        ]

    elif value_type == "currency":
        item = _object(raw, "currency", required={"amount", "currency_code"})
        amount = _decimal_string(item["amount"])
        currency_code = _required_text(item["currency_code"], "currency_code").strip()
        if _CURRENCY_RE.fullmatch(currency_code) is None:
            raise ValueError("currency_code must be a three-letter alphabetic code")
        normalized = {"amount": amount, "currency_code": currency_code.upper()}
        transformations = [
            "canonicalize_decimal_string",
            "uppercase_three_letter_currency_code",
            "preserve_currency_without_exchange_conversion",
        ]

    elif value_type == "identifier":
        identifier = _normalized_text(raw, "identifier")
        normalized = {"value": identifier, "case_sensitive": True}
        transformations = ["unicode_nfc", "trim_outer_whitespace", "preserve_case"]

    elif value_type == "party":
        item = _object(
            raw,
            "party",
            required={"name"},
            optional={"party_id", "role"},
        )
        normalized = {
            "name": _normalized_text(item["name"], "party.name", collapse_whitespace=True)
        }
        for field in ("party_id", "role"):
            if field in item:
                normalized[field] = _normalized_text(item[field], f"party.{field}")
        transformations = [
            "unicode_nfc",
            "trim_outer_whitespace",
            "collapse_display_name_whitespace",
            "preserve_party_id_and_role_case",
            "do_not_resolve_or_merge_party_identities",
        ]

    else:  # event
        item = _object(
            raw,
            "event",
            required={"event_type", "occurred_at"},
            optional={"attributes"},
        )
        event_type = _normalized_text(item["event_type"], "event.event_type")
        occurred_at = _required_text(item["occurred_at"], "event.occurred_at").strip()
        try:
            occurred_utc = format_timestamp(parse_timestamp(occurred_at, "event.occurred_at"))
        except SchemaValidationError as exc:
            raise ValueError(str(exc)) from exc
        attributes = item.get("attributes", {})
        if not isinstance(attributes, dict):
            raise ValueError("event.attributes must be a JSON object")
        normalized = {
            "event_type": event_type,
            "occurred_at": occurred_utc,
            "attributes": _json_copy(attributes),
        }
        transformations = [
            "unicode_nfc_event_type",
            "require_explicit_timezone_offset",
            "convert_occurred_at_to_utc",
            "preserve_event_attributes",
        ]

    # Re-copy the result so the output is guaranteed to satisfy canonical JSON rules.
    normalized = _json_copy(normalized)
    return {
        "value_type": value_type,
        "normalizer_id": _NORMALIZER_IDS[value_type],
        "normalizer_version": NORMALIZER_VERSION,
        "raw_value": raw,
        "normalized_value": normalized,
        "transformations": transformations,
    }

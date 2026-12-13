from __future__ import annotations

import unittest

from cee.evidence.normalization import normalize_typed_value


class EvidenceNormalizationTests(unittest.TestCase):
    def test_date_requires_unambiguous_calendar_date(self):
        result = normalize_typed_value("date", " 2026-12-13 ")
        self.assertEqual(result["normalized_value"], {"date": "2026-12-13"})
        for invalid in ("13/12/2026", "2026-02-30", "20261213"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                normalize_typed_value("date", invalid)

    def test_datetime_requires_offset_and_normalizes_to_utc(self):
        result = normalize_typed_value("datetime", "2026-12-13T09:00:00+03:00")
        self.assertEqual(
            result["normalized_value"],
            {"datetime": "2026-12-13T06:00:00.000000Z"},
        )
        with self.assertRaises(ValueError):
            normalize_typed_value("datetime", "2026-12-13T09:00:00")

    def test_quantity_canonicalizes_decimal_without_unit_conversion(self):
        result = normalize_typed_value(
            "quantity",
            {"amount": "420.00", "unit_code": "boxes"},
        )
        self.assertEqual(
            result["normalized_value"],
            {"amount": "420", "unit_code": "boxes"},
        )
        self.assertIn("preserve_declared_unit_without_conversion", result["transformations"])
        self.assertEqual(result["raw_value"]["amount"], "420.00")

    def test_currency_code_is_canonicalized_without_fx_conversion(self):
        result = normalize_typed_value(
            "currency",
            {"amount": "125.5000", "currency_code": "yer"},
        )
        self.assertEqual(
            result["normalized_value"],
            {"amount": "125.5", "currency_code": "YER"},
        )
        self.assertIn("preserve_currency_without_exchange_conversion", result["transformations"])

    def test_identifier_is_unicode_nfc_and_case_sensitive(self):
        decomposed = "Cafe\u0301-X"
        result = normalize_typed_value("identifier", f"  {decomposed}  ")
        self.assertEqual(result["normalized_value"], {"value": "Café-X", "case_sensitive": True})
        self.assertNotEqual(
            result["normalized_value"]["value"],
            result["normalized_value"]["value"].casefold(),
        )

    def test_party_name_whitespace_is_normalized_without_identity_resolution(self):
        result = normalize_typed_value(
            "party",
            {"name": "  شركة   عدن  ", "party_id": "Party-A", "role": "Supplier"},
        )
        self.assertEqual(
            result["normalized_value"],
            {"name": "شركة عدن", "party_id": "Party-A", "role": "Supplier"},
        )
        self.assertIn("do_not_resolve_or_merge_party_identities", result["transformations"])

    def test_event_normalizes_timestamp_and_preserves_attributes(self):
        raw = {
            "event_type": "Delivery Completed",
            "occurred_at": "2026-12-13T09:00:00+03:00",
            "attributes": {"quantity": 420, "unit_code": "boxes"},
        }
        result = normalize_typed_value("event", raw)
        self.assertEqual(
            result["normalized_value"],
            {
                "event_type": "Delivery Completed",
                "occurred_at": "2026-12-13T06:00:00.000000Z",
                "attributes": {"quantity": 420, "unit_code": "boxes"},
            },
        )
        self.assertEqual(result["raw_value"], raw)

    def test_binary_float_and_implicit_input_types_are_rejected(self):
        for raw in ({"amount": 420.5, "unit_code": "boxes"}, {"amount": 420, "unit_code": "boxes"}):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                normalize_typed_value("quantity", raw)

    def test_non_string_type_is_rejected_as_a_validation_error(self):
        for value_type in (None, [], {}):
            with self.subTest(value_type=value_type), self.assertRaises(ValueError):
                normalize_typed_value(value_type, "value")

    def test_unknown_type_and_unknown_fields_are_rejected(self):
        with self.assertRaises(ValueError):
            normalize_typed_value("free_text_guess", "some text")
        with self.assertRaises(ValueError):
            normalize_typed_value(
                "quantity",
                {"amount": "1", "unit_code": "kg", "converted_to": "g"},
            )


if __name__ == "__main__":
    unittest.main()

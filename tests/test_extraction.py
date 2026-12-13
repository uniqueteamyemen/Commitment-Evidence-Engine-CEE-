from __future__ import annotations

import io
import json
import unittest
from unittest.mock import patch

from docx import Document
from openpyxl import Workbook
from PIL import Image

from cee.extraction.adapters import build_default_registry
from cee.extraction.models import ExtractionStatus
from cee.extraction.registry import (
    AdapterOutput,
    ExtractionAdapterRegistry,
    SegmentCollector,
    UnreadableDocumentError,
)
from cee.schema import canonical_bytes


def make_pdf(text: str) -> bytes:
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, obj in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{number} 0 obj\n".encode("ascii"))
        output.extend(obj)
        output.extend(b"\nendobj\n")
    xref_offset = len(output)
    output.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    output.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n".encode("ascii")
    )
    return bytes(output)


def extract(data: bytes, filename: str, media_type: str = "application/octet-stream", **options):
    registry = build_default_registry(include_ocr=False)
    options = dict(options)
    max_segments = options.pop("max_segments", 100_000)
    result = registry.extract(
        data,
        source_artifact_id="artifact-source",
        source_observation_id="source-observation-test",
        source_sha256="a" * 64,
        filename=filename,
        media_type=media_type,
        options=options,
        max_segments=max_segments,
    )
    # Every adapter result must be acceptable to CEE canonical hashing.
    canonical_bytes(result.to_dict())
    return result


class ExtractionAdapterTests(unittest.TestCase):
    def test_pdf_extracts_page_text_with_page_locator(self):
        result = extract(make_pdf("Hello CEE extraction"), "report.pdf", "application/pdf")
        self.assertEqual(result.status, ExtractionStatus.EXTRACTED)
        self.assertEqual(result.extractor_id, "pdf-text")
        self.assertEqual(result.segments[0].value, "Hello CEE extraction")
        self.assertEqual(result.segments[0].locator["page"], 1)
        self.assertEqual(result.segments[0].locator_type, "pdf_page")
        self.assertEqual(result.to_dict(), extract(
            make_pdf("Hello CEE extraction"), "report.pdf", "application/pdf"
        ).to_dict())

    def test_pdf_table_locator_includes_page_and_bounding_region(self):
        class FakeTable:
            bbox = (10.5, 20.25, 300.75, 400.125)

            def extract(self):
                return [["Item", "Quantity"], ["Paper", "50"]]

        class FakePage:
            images = []

            def extract_text(self):
                return ""

            def find_tables(self):
                return [FakeTable()]

        class FakePdf:
            pages = [FakePage()]

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, traceback):
                return False

        with patch("pdfplumber.open", return_value=FakePdf()):
            result = extract(b"%PDF-test", "table.pdf", "application/pdf")

        self.assertEqual(result.status, ExtractionStatus.EXTRACTED)
        table = next(item for item in result.segments if item.kind == "pdf_table")
        self.assertEqual(table.value[1], ["Paper", "50"])
        self.assertEqual(table.locator["page"], 1)
        self.assertEqual(table.locator["bbox"], ["10.5", "20.25", "300.75", "400.125"])
        self.assertEqual(table.locator_type, "pdf_table_region")

    def test_docx_extracts_headings_paragraphs_and_table_cells(self):
        document = Document()
        document.add_heading("Contract", level=1)
        document.add_paragraph("Original obligation text.")
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "Quantity"
        table.cell(0, 1).text = "500"
        stream = io.BytesIO()
        document.save(stream)

        result = extract(
            stream.getvalue(),
            "contract.docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
        self.assertEqual(result.status, ExtractionStatus.EXTRACTED)
        self.assertTrue(any(item.kind == "heading" and item.value == "Contract" for item in result.segments))
        heading = next(item for item in result.segments if item.kind == "heading")
        self.assertEqual(heading.locator_type, "docx_paragraph")
        cells = [item for item in result.segments if item.kind == "docx_table_cell"]
        self.assertEqual([item.value for item in cells], ["Quantity", "500"])
        self.assertEqual(cells[1].locator, {"table": 1, "row": 1, "column": 2})

    def test_xlsx_preserves_sheet_cell_and_formula_value_distinction(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Payments"
        sheet["A1"] = "Amount"
        sheet["A2"] = 125
        sheet["A3"] = 125.25
        sheet["B2"] = "=A2*2"
        stream = io.BytesIO()
        workbook.save(stream)

        result = extract(
            stream.getvalue(),
            "ledger.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        self.assertEqual(result.status, ExtractionStatus.EXTRACTED)
        formula = next(item for item in result.segments if item.locator.get("cell") == "B2")
        self.assertEqual(formula.value, "=A2*2")
        self.assertTrue(formula.metadata["is_formula"])
        self.assertIsNone(formula.metadata["cached_value"])
        self.assertEqual(formula.locator["sheet"], "Payments")
        self.assertEqual(formula.locator_type, "xlsx_cell")
        decimal_cell = next(item for item in result.segments if item.locator.get("cell") == "A3")
        self.assertEqual(decimal_cell.value, "125.25")
        self.assertIsInstance(decimal_cell.value, str)
        self.assertTrue(result.metadata["formula_values_are_not_recalculated"])

    def test_csv_preserves_rows_columns_delimiter_and_encoding(self):
        data = "name;city\nJos\u00e9;Aden\n".encode("cp1252")
        result = extract(data, "people.csv", "text/csv")
        self.assertEqual(result.status, ExtractionStatus.EXTRACTED)
        self.assertEqual(result.metadata["delimiter"], ";")
        self.assertIn(result.metadata["encoding"], {"cp1250", "cp1252"})
        self.assertEqual(result.segments[1].value, ["Jos\u00e9", "Aden"])
        self.assertEqual(result.segments[1].locator["row"], 2)
        self.assertEqual(result.segments[1].locator_type, "csv_row")
        self.assertFalse(result.metadata["header_row_inferred"])

    def test_xlsx_cell_scan_limit_is_reported_as_partial(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet["A1"] = "first"
        sheet["B1"] = "second"
        sheet["C1"] = "third"
        stream = io.BytesIO()
        workbook.save(stream)

        result = extract(
            stream.getvalue(),
            "bounded.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            max_cells=1,
        )
        self.assertEqual(result.status, ExtractionStatus.PARTIAL)
        self.assertEqual(result.metadata["scanned_cell_count"], 1)
        self.assertEqual(result.failure_code, "XLSX_CELL_SCAN_LIMIT_REACHED")
        self.assertEqual(result.warnings[0]["limit"], 1)

    def test_csv_locator_tracks_physical_lines_for_multiline_quoted_fields(self):
        data = b'header,description\nitem,"first physical line\nsecond physical line"\nnext,complete\n'
        result = extract(data, "multiline.csv", "text/csv")
        self.assertEqual(result.status, ExtractionStatus.EXTRACTED)
        self.assertEqual(result.segments[1].locator["physical_line_start"], 2)
        self.assertEqual(result.segments[1].locator["physical_line_end"], 3)
        self.assertEqual(result.segments[2].locator["physical_line_start"], 4)
        self.assertEqual(result.segments[2].locator["physical_line_end"], 4)

    def test_html_extracts_title_headings_blocks_tables_and_links(self):
        html = b"""<!doctype html><html><head><title>Evidence</title>
        <link rel="canonical" href="https://example.test/canonical"></head>
        <body><main><h1>Delivery</h1><p>Delivered 50 units.</p>
        <table><tr><th>Item</th><th>Qty</th></tr><tr><td>Paper</td><td>50</td></tr></table>
        <a href="/invoice/1">Invoice</a></main></body></html>"""
        result = extract(html, "page.html", "text/html")
        self.assertEqual(result.status, ExtractionStatus.EXTRACTED)
        self.assertEqual(result.metadata["title"], "Evidence")
        self.assertEqual(result.metadata["canonical_url"], "https://example.test/canonical")
        kinds = {item.kind for item in result.segments}
        self.assertTrue({"html_title", "html_heading", "html_text_block", "html_table_row", "html_link"} <= kinds)
        paragraph = next(item for item in result.segments if item.kind == "html_text_block")
        self.assertIn("selector", paragraph.locator)
        self.assertEqual(paragraph.locator_type, "html_css_selector")
        from bs4 import BeautifulSoup
        parsed = BeautifulSoup(html, "html.parser")
        self.assertEqual(
            parsed.select(paragraph.locator["selector"])[0].get_text(" ", strip=True),
            "Delivered 50 units.",
        )
        table_row = next(
            item for item in result.segments
            if item.kind == "html_table_row" and "Paper" in item.value
        )
        self.assertEqual(table_row.value, ["Paper", "50"])

    def test_json_decimal_numbers_keep_exact_decimal_text_and_are_canonical(self):
        result = extract(
            b'{"ratio":12.345678901234567890,"integer":12}',
            "decimal.json",
            "application/json",
        )
        ratio = next(item for item in result.segments if item.locator["json_path"] == '$["ratio"]')
        self.assertEqual(ratio.value, "12.345678901234567890")
        self.assertEqual(ratio.metadata["value_type"], "decimal")
        # The helper already hashes it; this assertion makes the numeric
        # representation contract visible to future adapter maintainers.
        self.assertIsInstance(ratio.value, str)

    def test_json_emits_stable_json_paths_and_rejects_duplicate_keys(self):
        result = extract(
            b'{"contract":{"quantity":500,"unit":"kg"},"active":true}',
            "record.json",
            "application/json",
        )
        self.assertEqual(result.status, ExtractionStatus.EXTRACTED)
        quantity = next(item for item in result.segments if item.value == 500)
        self.assertEqual(quantity.locator["json_path"], '$["contract"]["quantity"]')
        self.assertEqual(quantity.locator_type, "json_path")

        # Structured object segments are appended after the existing leaf sequence.
        leaf_ids = [
            item.segment_id for item in result.segments
            if item.kind == "json_value"
        ]
        structured = next(
            item for item in result.segments
            if item.kind == "json_object"
            and item.locator["json_path"] == '$["contract"]'
        )
        self.assertEqual(structured.value, {"quantity": 500, "unit": "kg"})
        self.assertEqual(structured.locator_type, "json_path")
        self.assertGreater(
            int(structured.segment_id.rsplit("-", 1)[1]),
            max(int(item.rsplit("-", 1)[1]) for item in leaf_ids),
        )
        self.assertEqual(result.extractor_version.split(";")[0], "adapter/1.1.0")

        malformed = extract(b'{"x":1,"x":2}', "bad.json", "application/json")
        self.assertEqual(malformed.status, ExtractionStatus.UNREADABLE)
        self.assertEqual(malformed.failure_code, "JSON_PARSE_ERROR")

    def test_txt_offsets_are_stable_unicode_code_point_positions(self):
        result = extract("Aden\nYemen\n".encode(), "notes.txt", "text/plain")
        self.assertEqual(result.status, ExtractionStatus.EXTRACTED)
        self.assertEqual([item.value for item in result.segments], ["Aden", "Yemen"])
        self.assertEqual(result.segments[1].locator["char_start"], 5)
        self.assertEqual(result.segments[1].locator["offset_unit"], "unicode_code_points")
        self.assertEqual(result.segments[1].locator_type, "text_line")

    def test_unsupported_and_unreadable_are_distinct_from_empty(self):
        unsupported = extract(b"\x00\x01\x02", "scan.bin", "application/octet-stream")
        unreadable = extract(b"%PDF-not-a-real-pdf", "bad.pdf", "application/pdf")
        empty = extract(b"", "blank.txt", "text/plain")
        self.assertEqual(unsupported.status, ExtractionStatus.UNSUPPORTED)
        self.assertEqual(unreadable.status, ExtractionStatus.UNREADABLE)
        self.assertEqual(empty.status, ExtractionStatus.EMPTY)

    def test_segment_limit_returns_partial_result_with_warning(self):
        data = b"one\ntwo\nthree\n"
        result = extract(data, "many.txt", "text/plain", max_segments=2)
        self.assertEqual(result.status, ExtractionStatus.PARTIAL)
        self.assertEqual(len(result.segments), 2)
        self.assertEqual(result.failure_code, "SEGMENT_LIMIT_REACHED")
        self.assertIn("SEGMENT_LIMIT_REACHED", {item["code"] for item in result.warnings})

    def test_custom_adapter_can_extend_registry_without_changing_core(self):
        class MarkdownAdapter:
            extractor_id = "custom-markdown"
            version = "9.1"
            runtime_dependencies = ()

            def matches(self, data, filename, media_type):
                return filename.endswith(".mdx")

            def extract(self, data, *, filename, media_type, options, collector):
                collector.add(
                    "markdown_document",
                    data.decode(),
                    {"char_start": 0, "char_end": len(data)},
                    locator_type="markdown_character_range",
                )
                return AdapterOutput(metadata={"extension": "md"})

        registry = build_default_registry(include_ocr=False)
        registry.register(MarkdownAdapter())
        result = registry.extract(
            b"# Custom",
            source_artifact_id="a",
            source_observation_id="source-mdx-test",
            source_sha256="b" * 64,
            filename="custom.mdx",
            media_type="application/octet-stream",
        )
        self.assertEqual(result.extractor_id, "custom-markdown")
        self.assertEqual(result.segments[0].value, "# Custom")
        self.assertEqual(result.segments[0].locator_type, "markdown_character_range")

    def test_registry_requires_runtime_dependency_declaration(self):
        class UndeclaredAdapter:
            extractor_id = "undeclared"
            version = "1.0"

            def matches(self, data, filename, media_type):
                return filename.endswith(".none")

            def extract(self, data, *, filename, media_type, options, collector):
                return AdapterOutput()

        registry = ExtractionAdapterRegistry()
        with self.assertRaisesRegex(ValueError, "runtime_dependencies"):
            registry.register(UndeclaredAdapter())

    def test_image_ocr_is_marked_as_ocr_derived(self):
        image = Image.new("RGB", (40, 20), "white")
        stream = io.BytesIO()
        image.save(stream, format="PNG")
        registry = build_default_registry(include_ocr=True)
        tesseract_data = {
            "text": ["Recognized", "text"],
            "conf": ["91", "81"],
            "block_num": [1, 1],
            "par_num": [1, 1],
            "line_num": [1, 1],
        }
        with patch("pytesseract.image_to_data", return_value=tesseract_data):
            with patch("pytesseract.get_tesseract_version", return_value="5.3.0"):
                result = registry.extract(
                    stream.getvalue(),
                    source_artifact_id="image-source",
                    source_observation_id="source-image-test",
                    source_sha256="c" * 64,
                    filename="scan.png",
                    media_type="image/png",
                    options={"ocr": True, "ocr_language": "eng+deu"},
                )
        self.assertEqual(result.status, ExtractionStatus.EXTRACTED)
        self.assertEqual(result.extractor_id, "tesseract-ocr")
        self.assertEqual(result.segments[0].value, "Recognized text")
        metadata = result.segments[0].metadata
        self.assertEqual(metadata["extraction_method"], "ocr")
        self.assertEqual(metadata["text_provenance"], "ocr")
        self.assertEqual(metadata["ocr_language"], "eng+deu")
        self.assertEqual(metadata["ocr_engine_version"], "5.3.0")
        self.assertEqual(metadata["ocr_confidence"]["mean"], "86.00")
        self.assertEqual(metadata["ocr_confidence"]["median"], "86.00")
        self.assertEqual(metadata["ocr_confidence"]["minimum"], "81.00")
        self.assertEqual(metadata["ocr_confidence"]["maximum"], "91.00")
        self.assertEqual(metadata["ocr_confidence"]["word_count"], 2)
        self.assertFalse(metadata["ocr_confidence"]["is_calibrated_probability"])
        self.assertIn("pytesseract", result.extractor_version)
        self.assertIn("tesseract/5.3.0", result.extractor_version)
        self.assertEqual(result.extraction_id[:11], "extraction-")
        self.assertEqual(result.source_observation_id, "source-image-test")
        self.assertEqual(result.to_dict()["extraction_id"], result.extraction_id)
        self.assertEqual(result.to_dict()["source"]["source_id"], "source-image-test")
        canonical_bytes(result.to_dict())


if __name__ == "__main__":
    unittest.main()

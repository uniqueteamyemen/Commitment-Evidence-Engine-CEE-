"""Built-in source-located extractors for common document and web formats."""

from __future__ import annotations

import csv
from datetime import date, datetime, time
from decimal import Decimal
from io import BytesIO, StringIO
import json
import mimetypes
from pathlib import PurePosixPath
import re
import zipfile
from typing import Any
from urllib.parse import urlsplit

from .registry import (
    AdapterOutput,
    ExtractionAdapterRegistry,
    SegmentCollector,
    UnreadableDocumentError,
)
from .models import ExtractionStatus


def _extension(filename: str) -> str:
    path = urlsplit(filename).path
    return PurePosixPath(path).suffix.lower()


def _safe_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, float):
        # CEE canonical serialization rejects binary floats. Preserve the
        # extracted numeric representation as text instead of making the
        # result impossible to hash or persist.
        return str(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, bytes):
        return {"encoding": "hex", "value": value.hex()}
    if isinstance(value, (list, tuple)):
        return [_safe_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _safe_value(item) for key, item in value.items()}
    return str(value)


def _check_zip_budget(data: bytes, *, max_entries: int, max_uncompressed_bytes: int) -> zipfile.ZipFile:
    try:
        archive = zipfile.ZipFile(BytesIO(data))
        entries = archive.infolist()
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        raise UnreadableDocumentError("Office document is not a readable ZIP package.") from exc
    if len(entries) > max_entries:
        archive.close()
        raise UnreadableDocumentError(
            f"Office package contains more than {max_entries} entries.",
            code="ARCHIVE_ENTRY_LIMIT",
        )
    total = sum(item.file_size for item in entries)
    if total > max_uncompressed_bytes:
        archive.close()
        raise UnreadableDocumentError(
            f"Office package expands beyond {max_uncompressed_bytes} bytes.",
            code="ARCHIVE_SIZE_LIMIT",
        )
    for item in entries:
        if item.compress_size and item.file_size / item.compress_size > 500:
            archive.close()
            raise UnreadableDocumentError(
                "Office package contains an excessive compression ratio.",
                code="ARCHIVE_COMPRESSION_RATIO_LIMIT",
            )
    return archive


def _zip_names(data: bytes) -> set[str]:
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            return set(archive.namelist())
    except (zipfile.BadZipFile, OSError, ValueError):
        return set()


def _decode_text(data: bytes) -> tuple[str, str, bool]:
    if not data:
        return "", "utf-8", False
    candidates = []
    if data.startswith(b"\xef\xbb\xbf"):
        candidates.append("utf-8-sig")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        candidates.append("utf-16")
    if data.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        candidates.insert(0, "utf-32")
    candidates.extend(("utf-8",))
    for encoding in candidates:
        try:
            return data.decode(encoding, errors="strict"), encoding, False
        except UnicodeDecodeError:
            continue

    if b"\x00" in data:
        raise UnreadableDocumentError("Text source contains binary NUL bytes.")

    try:
        from charset_normalizer import from_bytes

        match = from_bytes(data).best()
        if match is not None and match.encoding:
            decoded = str(match)
            controls = sum(
                1 for char in decoded
                if ord(char) < 32 and char not in "\n\r\t\f"
            )
            if decoded and controls / len(decoded) > 0.02:
                raise UnreadableDocumentError("Detected text encoding produced excessive control characters.")
            return decoded, match.encoding, True
    except ImportError:
        pass
    except UnreadableDocumentError:
        raise
    except Exception:
        pass

    try:
        return data.decode("cp1252", errors="strict"), "cp1252", True
    except UnicodeDecodeError as exc:
        raise UnreadableDocumentError("Text encoding could not be identified.") from exc


class PDFExtractor:
    extractor_id = "pdf-text"
    version = "1.0.0"
    runtime_dependencies = (
        "pdfplumber", "pdfminer.six", "Pillow", "pypdfium2",
        "cryptography", "cffi", "pycparser", "charset-normalizer",
    )

    def matches(self, data: bytes, filename: str, media_type: str) -> bool:
        return data.startswith(b"%PDF-") or _extension(filename) == ".pdf" or media_type == "application/pdf"

    def extract(self, data, *, filename, media_type, options, collector):
        try:
            import pdfplumber
        except ImportError as exc:
            raise UnreadableDocumentError("PDF extraction requires the 'extraction' optional dependencies.", code="EXTRACTOR_DEPENDENCY_MISSING") from exc

        warnings = []
        page_count = 0
        scanned_pages = []
        ocr_enabled = options.get("ocr", False)
        try:
            with pdfplumber.open(BytesIO(data)) as pdf:
                page_count = len(pdf.pages)
                for page_index, page in enumerate(pdf.pages, start=1):
                    page_text = ""
                    try:
                        page_text = page.extract_text() or ""
                    except Exception as exc:
                        warnings.append({
                            "code": "PDF_PAGE_TEXT_ERROR",
                            "page": page_index,
                            "detail": type(exc).__name__,
                        })
                    if page_text.strip():
                        collector.add(
                            "pdf_page_text",
                            page_text,
                            {"page": page_index, "page_index": page_index - 1},
                            {"extraction_method": "native_text"},
                        )
                    try:
                        table_objects = page.find_tables() or []
                    except Exception as exc:
                        table_objects = []
                        warnings.append({
                            "code": "PDF_TABLE_EXTRACTION_ERROR",
                            "page": page_index,
                            "detail": type(exc).__name__,
                        })
                    for table_index, table_object in enumerate(table_objects, start=1):
                        try:
                            table = table_object.extract() or []
                            bbox = [str(value) for value in table_object.bbox]
                        except Exception as exc:
                            warnings.append({
                                "code": "PDF_TABLE_REGION_ERROR",
                                "page": page_index,
                                "table": table_index,
                                "detail": type(exc).__name__,
                            })
                            continue
                        cleaned = [
                            [cell if cell is not None else "" for cell in row]
                            for row in table
                        ]
                        if any(any(str(cell).strip() for cell in row) for row in cleaned):
                            collector.add(
                                "pdf_table",
                                cleaned,
                                {"page": page_index, "table": table_index, "bbox": bbox},
                                {"row_count": len(cleaned), "bbox_coordinate_system": "pdf_points"},
                            )

                    if not page_text.strip() and getattr(page, "images", []):
                        if ocr_enabled:
                            try:
                                from .ocr import TesseractOCRAdapter
                                image = page.to_image(resolution=int(options.get("ocr_dpi", 180))).original
                                recognized, ocr_meta = TesseractOCRAdapter.recognize_image(
                                    image,
                                    language=options.get("ocr_language", "eng"),
                                )
                                if recognized.strip():
                                    collector.add(
                                        "pdf_page_text",
                                        recognized,
                                        {"page": page_index, "page_index": page_index - 1},
                                        {"extraction_method": "ocr", **ocr_meta},
                                    )
                                else:
                                    warnings.append({"code": "OCR_NO_TEXT", "page": page_index})
                            except Exception as exc:
                                warnings.append({
                                    "code": "PDF_PAGE_OCR_ERROR",
                                    "page": page_index,
                                    "detail": str(exc)[:300],
                                })
                                scanned_pages.append(page_index)
                        else:
                            scanned_pages.append(page_index)
        except UnreadableDocumentError:
            raise
        except Exception as exc:
            raise UnreadableDocumentError(
                f"PDF parser could not read the document ({type(exc).__name__}).",
                code="PDF_PARSE_ERROR",
            ) from exc

        if scanned_pages:
            warnings.append({
                "code": "OCR_REQUIRED",
                "pages": scanned_pages,
                "detail": "Scanned pages contain images but no extractable text; enable the OCR adapter to read them.",
            })
            return AdapterOutput(
                metadata={"page_count": page_count, "scanned_pages": scanned_pages},
                warnings=tuple(warnings),
                status=ExtractionStatus.PARTIAL if collector.segments else ExtractionStatus.UNREADABLE,
                failure_code="OCR_REQUIRED",
            )
        return AdapterOutput(
            metadata={"page_count": page_count, "table_extraction": "pdfplumber"},
            warnings=tuple(warnings),
        )


class DOCXExtractor:
    extractor_id = "docx-structure"
    version = "1.0.0"
    runtime_dependencies = ("python-docx", "lxml")

    def matches(self, data, filename, media_type):
        names = _zip_names(data) if data.startswith(b"PK") else set()
        return (
            _extension(filename) == ".docx"
            or media_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            or "word/document.xml" in names
        )

    def extract(self, data, *, filename, media_type, options, collector):
        archive = _check_zip_budget(
            data,
            max_entries=int(options.get("max_archive_entries", 20_000)),
            max_uncompressed_bytes=int(options.get("max_archive_uncompressed_bytes", 500 * 1024 * 1024)),
        )
        archive.close()
        try:
            from docx import Document
            from docx.oxml.table import CT_Tbl
            from docx.oxml.text.paragraph import CT_P
            from docx.table import Table
            from docx.text.paragraph import Paragraph

            document = Document(BytesIO(data))
        except Exception as exc:
            raise UnreadableDocumentError(
                f"DOCX parser could not read the document ({type(exc).__name__}).",
                code="DOCX_PARSE_ERROR",
            ) from exc

        paragraph_index = 0
        table_index = 0
        cell_count = 0
        body = document.element.body
        for child in body.iterchildren():
            if isinstance(child, CT_P):
                paragraph = Paragraph(child, document)
                paragraph_index += 1
                text = paragraph.text or ""
                if text.strip():
                    style_name = paragraph.style.name if paragraph.style is not None else "Normal"
                    kind = "heading" if style_name.lower().startswith("heading") or style_name.lower() == "title" else "paragraph"
                    locator = {"paragraph": paragraph_index}
                    paragraph_id = child.get("{http://schemas.microsoft.com/office/word/2010/wordml}paraId")
                    if paragraph_id:
                        locator["paragraph_id"] = paragraph_id
                    collector.add(
                        kind,
                        text,
                        locator,
                        {"style": style_name},
                    )
            elif isinstance(child, CT_Tbl):
                table = Table(child, document)
                table_index += 1
                for row_index, row in enumerate(table.rows, start=1):
                    row_values = []
                    for column_index, cell in enumerate(row.cells, start=1):
                        value = cell.text or ""
                        row_values.append(value)
                        if value.strip():
                            cell_count += 1
                            collector.add(
                                "docx_table_cell",
                                value,
                                {
                                    "table": table_index,
                                    "row": row_index,
                                    "column": column_index,
                                },
                            )
                    if collector.truncated:
                        break
                if collector.truncated:
                    break
        return AdapterOutput(metadata={
            "paragraph_count": paragraph_index,
            "table_count": table_index,
            "non_empty_cell_count": cell_count,
        })


class XLSXExtractor:
    extractor_id = "xlsx-workbook"
    version = "1.0.0"
    runtime_dependencies = ("openpyxl", "et-xmlfile")

    def matches(self, data, filename, media_type):
        names = _zip_names(data) if data.startswith(b"PK") else set()
        return (
            _extension(filename) == ".xlsx"
            or media_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            or ("xl/workbook.xml" in names and "[Content_Types].xml" in names)
        )

    def extract(self, data, *, filename, media_type, options, collector):
        archive = _check_zip_budget(
            data,
            max_entries=int(options.get("max_archive_entries", 20_000)),
            max_uncompressed_bytes=int(options.get("max_archive_uncompressed_bytes", 500 * 1024 * 1024)),
        )
        archive.close()
        try:
            from openpyxl import load_workbook

            formulas_book = load_workbook(BytesIO(data), read_only=True, data_only=False)
            values_book = load_workbook(BytesIO(data), read_only=True, data_only=True)
        except Exception as exc:
            raise UnreadableDocumentError(
                f"XLSX parser could not read the workbook ({type(exc).__name__}).",
                code="XLSX_PARSE_ERROR",
            ) from exc

        cell_count = 0
        formula_count = 0
        sheet_names = list(formulas_book.sheetnames)
        max_cells = int(options.get("max_cells", 1_000_000))
        scanned_cells = 0
        cell_limit_reached = False
        try:
            for formula_sheet, value_sheet in zip(formulas_book.worksheets, values_book.worksheets):
                for row_index, (formula_row, value_row) in enumerate(
                    zip(formula_sheet.iter_rows(), value_sheet.iter_rows()), start=1
                ):
                    for formula_cell, value_cell in zip(formula_row, value_row):
                        if scanned_cells >= max_cells:
                            cell_limit_reached = True
                            break
                        scanned_cells += 1
                        raw_value = formula_cell.value
                        if raw_value is None:
                            continue
                        cached_value = value_cell.value
                        is_formula = (
                            isinstance(raw_value, str)
                            and raw_value.startswith("=")
                        )
                        if is_formula:
                            formula_count += 1
                        collector.add(
                            "xlsx_cell",
                            _safe_value(raw_value),
                            {
                                "sheet": formula_sheet.title,
                                "cell": formula_cell.coordinate,
                                "row": row_index,
                                "column": formula_cell.column,
                            },
                            {
                                "data_type": formula_cell.data_type,
                                "is_formula": is_formula,
                                "cached_value": _safe_value(cached_value) if is_formula else None,
                            },
                        )
                        cell_count += 1
                        if collector.truncated:
                            break
                    if collector.truncated or cell_limit_reached:
                        break
                if collector.truncated or cell_limit_reached:
                    break
        finally:
            formulas_book.close()
            values_book.close()
        warnings = ()
        if cell_limit_reached:
            warnings = ({
                "code": "XLSX_CELL_SCAN_LIMIT_REACHED",
                "limit": max_cells,
                "partial": True,
                "detail": "Workbook scan stopped at the configured cell limit.",
            },)
        return AdapterOutput(
            metadata={
                "sheet_names": sheet_names,
                "non_empty_cell_count": cell_count,
                "scanned_cell_count": scanned_cells,
                "formula_count": formula_count,
                "formula_values_are_not_recalculated": True,
            },
            warnings=warnings,
            status=ExtractionStatus.PARTIAL if cell_limit_reached else None,
            failure_code="XLSX_CELL_SCAN_LIMIT_REACHED" if cell_limit_reached else None,
        )


class CSVExtractor:
    extractor_id = "csv-table"
    version = "1.0.0"
    runtime_dependencies = ("charset-normalizer",)

    def matches(self, data, filename, media_type):
        return (
            _extension(filename) == ".csv"
            or media_type in {"text/csv", "application/csv", "application/vnd.ms-excel"}
        )

    def extract(self, data, *, filename, media_type, options, collector):
        text, encoding, detected = _decode_text(data)
        sample = text[:65_536]
        delimiter = options.get("delimiter")
        quotechar = options.get("quotechar", '"')
        if delimiter is None:
            try:
                delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
            except csv.Error:
                delimiter = ","
        if not isinstance(delimiter, str) or len(delimiter) != 1:
            raise UnreadableDocumentError("CSV delimiter must be one character.", code="CSV_INVALID_DELIMITER")
        try:
            reader = csv.reader(StringIO(text, newline=""), delimiter=delimiter, quotechar=quotechar)
            row_count = 0
            max_columns = 0
            previous_physical_line = 0
            for row_index, row in enumerate(reader, start=1):
                row_count += 1
                physical_line_end = reader.line_num
                physical_line_start = previous_physical_line + 1
                previous_physical_line = physical_line_end
                max_columns = max(max_columns, len(row))
                if row:
                    collector.add(
                        "csv_row",
                        row,
                        {
                            "row": row_index,
                            "physical_line_start": physical_line_start,
                            "physical_line_end": physical_line_end,
                            "column_start": 1,
                            "column_end": len(row),
                        },
                        {"column_count": len(row)},
                    )
                if collector.truncated:
                    break
        except (csv.Error, UnicodeError) as exc:
            raise UnreadableDocumentError(
                f"CSV parser could not read the file ({type(exc).__name__}).",
                code="CSV_PARSE_ERROR",
            ) from exc
        warnings = ()
        if detected:
            warnings = ({"code": "TEXT_ENCODING_DETECTED", "encoding": encoding, "partial": False},)
        return AdapterOutput(
            metadata={
                "encoding": encoding,
                "delimiter": delimiter,
                "quotechar": quotechar,
                "row_count": row_count,
                "maximum_column_count": max_columns,
                "header_row_inferred": False,
            },
            warnings=warnings,
        )


def _css_locator(element) -> str:
    parts = []
    current = element
    while current is not None and getattr(current, "name", None) not in {None, "[document]"}:
        name = current.name
        siblings = [
            item for item in current.parent.find_all(name, recursive=False)
        ] if current.parent is not None and hasattr(current.parent, "find_all") else []
        ordinal = siblings.index(current) + 1 if current in siblings else 1
        part = f"{name}:nth-of-type({ordinal})"
        parts.append(part)
        current = current.parent
    return " > ".join(reversed(parts))


class HTMLExtractor:
    extractor_id = "html-dom"
    version = "1.0.0"
    runtime_dependencies = ("beautifulsoup4", "soupsieve")

    def matches(self, data, filename, media_type):
        start = data[:4096].lstrip().lower()
        return (
            _extension(filename) in {".html", ".htm", ".xhtml"}
            or media_type in {"text/html", "application/xhtml+xml"}
            or start.startswith(b"<!doctype html")
            or b"<html" in start
        )

    def extract(self, data, *, filename, media_type, options, collector):
        try:
            from bs4 import BeautifulSoup

            soup = BeautifulSoup(data, "html.parser")
        except Exception as exc:
            raise UnreadableDocumentError(
                f"HTML parser could not read the page ({type(exc).__name__}).",
                code="HTML_PARSE_ERROR",
            ) from exc

        # Preserve the original parsed DOM: CSS nth-of-type locators must refer
        # to source positions, not a cleaned tree with nodes removed.
        title = soup.title.get_text(" ", strip=True) if soup.title else ""
        canonical = soup.find("link", rel=lambda value: value and "canonical" in value)
        canonical_url = canonical.get("href") if canonical else None
        headings = 0
        text_blocks = 0
        tables = 0
        links = 0

        if title:
            collector.add("html_title", title, {"selector": "head > title"})
        for node in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6"]):
            value = node.get_text(" ", strip=True)
            if value:
                headings += 1
                collector.add(
                    "html_heading",
                    value,
                    {"selector": _css_locator(node), "tag": node.name},
                )
                if collector.truncated:
                    break
        for node in soup.find_all(["p", "blockquote", "pre", "address"]):
            value = node.get_text(" ", strip=True)
            if value:
                text_blocks += 1
                collector.add(
                    "html_text_block",
                    value,
                    {"selector": _css_locator(node), "tag": node.name},
                )
                if collector.truncated:
                    break

        for table_index, table in enumerate(soup.find_all("table"), start=1):
            tables += 1
            table_selector = _css_locator(table)
            for row_index, row in enumerate(table.find_all("tr"), start=1):
                cells = row.find_all(["th", "td"], recursive=False)
                values = [cell.get_text(" ", strip=True) for cell in cells]
                if values:
                    collector.add(
                        "html_table_row",
                        values,
                        {
                            "table_selector": table_selector,
                            "row": row_index,
                            "columns": len(values),
                        },
                    )
                if collector.truncated:
                    break
            if collector.truncated:
                break

        for link_index, node in enumerate(soup.find_all("a", href=True), start=1):
            links += 1
            collector.add(
                "html_link",
                {
                    "text": node.get_text(" ", strip=True),
                    "href": node.get("href"),
                },
                {"selector": _css_locator(node), "link_index": link_index},
            )
            if collector.truncated:
                break

        return AdapterOutput(metadata={
            "title": title,
            "canonical_url": canonical_url,
            "heading_count": headings,
            "text_block_count": text_blocks,
            "table_count": tables,
            "link_count": links,
            "original_encoding": getattr(soup, "original_encoding", None),
        })


def _reject_duplicate_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON object key: {key}")
        result[key] = value
    return result


def _json_path(parent: str, key: str | int) -> str:
    if isinstance(key, int):
        return f"{parent}[{key}]"
    return parent + "[" + json.dumps(key, ensure_ascii=False) + "]"


class JSONExtractor:
    extractor_id = "json-structure"
    # 1.1.0 appends object segments after existing leaves to preserve leaf IDs.
    version = "1.1.0"
    runtime_dependencies = ()

    def matches(self, data, filename, media_type):
        prefix = data.lstrip()[:1]
        return (
            _extension(filename) == ".json"
            or media_type in {"application/json", "text/json", "application/ld+json"}
            or prefix in {b"{", b"["}
        )

    def extract(self, data, *, filename, media_type, options, collector):
        try:
            text, encoding, detected = _decode_text(data)
            document = json.loads(
                text,
                object_pairs_hook=_reject_duplicate_pairs,
                parse_float=Decimal,
                parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f"invalid JSON constant: {value}")),
            )
        except Exception as exc:
            raise UnreadableDocumentError(
                f"JSON parser could not read the document ({type(exc).__name__}).",
                code="JSON_PARSE_ERROR",
            ) from exc

        stack = [("$", document, 0)]
        leaf_count = 0
        object_segments: list[tuple[str, dict[str, Any]]] = []
        max_depth = int(options.get("max_json_depth", 256))
        while stack:
            path, value, depth = stack.pop()
            if depth > max_depth:
                raise UnreadableDocumentError(
                    f"JSON nesting exceeds configured depth {max_depth}.",
                    code="JSON_DEPTH_LIMIT",
                )
            if isinstance(value, dict):
                if not value:
                    collector.add("json_container", {}, {"json_path": path}, {"container_type": "object"})
                else:
                    object_segments.append((path, value))
                    for key in reversed(list(value.keys())):
                        stack.append((_json_path(path, key), value[key], depth + 1))
            elif isinstance(value, list):
                if not value:
                    collector.add("json_container", [], {"json_path": path}, {"container_type": "array"})
                else:
                    for index in range(len(value) - 1, -1, -1):
                        stack.append((_json_path(path, index), value[index], depth + 1))
            else:
                collector.add(
                    "json_value",
                    _safe_value(value),
                    {"json_path": path},
                    {"value_type": "decimal" if isinstance(value, Decimal) else type(value).__name__},
                )
                leaf_count += 1
            if collector.truncated:
                break
        # Append after leaf traversal so existing scalar segment IDs remain stable.
        if not collector.truncated:
            for path, value in object_segments:
                collector.add(
                    "json_object",
                    _safe_value(value),
                    {"json_path": path},
                    {"container_type": "object", "child_count": len(value)},
                )
                if collector.truncated:
                    break
        warnings = ()
        if detected:
            warnings = ({"code": "TEXT_ENCODING_DETECTED", "encoding": encoding},)
        return AdapterOutput(
            metadata={"root_type": type(document).__name__, "leaf_count": leaf_count, "encoding": encoding},
            warnings=warnings,
        )


class TXTExtractor:
    extractor_id = "text-lines"
    version = "1.0.0"
    runtime_dependencies = ("charset-normalizer",)

    def matches(self, data, filename, media_type):
        return (
            _extension(filename) in {".txt", ".text", ".md", ".markdown", ".log"}
            or media_type in {"text/plain", "text/markdown", "text/x-log"}
        )

    def extract(self, data, *, filename, media_type, options, collector):
        text, encoding, detected = _decode_text(data)
        offset = 0
        line_count = 0
        for line_number, raw_line in enumerate(text.splitlines(keepends=True), start=1):
            start = offset
            offset += len(raw_line)
            value = raw_line.rstrip("\r\n")
            if value:
                line_count += 1
                collector.add(
                    "text_line",
                    value,
                    {
                        "line": line_number,
                        "char_start": start,
                        "char_end": start + len(value),
                        "offset_unit": "unicode_code_points",
                    },
                )
            if collector.truncated:
                break
        warnings = ()
        if detected:
            warnings = ({"code": "TEXT_ENCODING_DETECTED", "encoding": encoding},)
        return AdapterOutput(
            metadata={
                "encoding": encoding,
                "character_count": len(text),
                "line_count": line_count,
                "offset_unit": "unicode_code_points",
            },
            warnings=warnings,
        )


class TesseractImageExtractor:
    """Optional OCR adapter. Output is always labeled as OCR-derived."""

    extractor_id = "tesseract-ocr"
    version = "1.0.0"
    runtime_dependencies = ("Pillow", "pytesseract", "packaging")

    def matches(self, data, filename, media_type):
        return (
            _extension(filename) in {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".gif"}
            or media_type in {
                "image/png", "image/jpeg", "image/tiff", "image/bmp",
                "image/webp", "image/gif",
            }
        )

    def extract(self, data, *, filename, media_type, options, collector):
        if not options.get("ocr", True):
            return AdapterOutput(
                status=ExtractionStatus.UNREADABLE,
                warnings=({"code": "OCR_DISABLED", "detail": "Image source requires OCR; set options.ocr=true to enable it."},),
                failure_code="OCR_DISABLED",
            )
        try:
            from PIL import Image, ImageSequence
            from .ocr import TesseractOCRAdapter
            image = Image.open(BytesIO(data))
        except Exception as exc:
            raise UnreadableDocumentError(
                f"Image could not be opened for OCR ({type(exc).__name__}).",
                code="IMAGE_PARSE_ERROR",
            ) from exc

        frame_count = 0
        try:
            for frame_index, frame in enumerate(ImageSequence.Iterator(image), start=1):
                frame_count += 1
                recognized, details = TesseractOCRAdapter.recognize_image(
                    frame.copy(),
                    language=options.get("ocr_language", "eng"),
                )
                if recognized.strip():
                    collector.add(
                        "ocr_text",
                        recognized,
                        {"frame": frame_index},
                        {"extraction_method": "ocr", **details},
                    )
                if collector.truncated:
                    break
        except UnreadableDocumentError:
            raise
        except Exception as exc:
            raise UnreadableDocumentError(
                f"OCR engine could not process the image ({type(exc).__name__}).",
                code="OCR_PROCESSING_ERROR",
            ) from exc
        return AdapterOutput(
            metadata={"frame_count": frame_count, "extraction_method": "ocr"},
            warnings=(),
        )


def build_default_registry(*, include_ocr: bool = True) -> ExtractionAdapterRegistry:
    registry = ExtractionAdapterRegistry()
    for adapter in (
        PDFExtractor(),
        DOCXExtractor(),
        XLSXExtractor(),
        CSVExtractor(),
        HTMLExtractor(),
        JSONExtractor(),
        TXTExtractor(),
    ):
        registry.register(adapter)
    if include_ocr:
        registry.register(TesseractImageExtractor())
    return registry


def register_extractor_modules(
    registry: ExtractionAdapterRegistry,
    module_names: tuple[str, ...] | list[str],
) -> None:
    """Load explicitly configured extensions exposing register_extractors(registry)."""
    import importlib

    for module_name in module_names:
        if not isinstance(module_name, str) or not module_name.strip():
            raise ValueError("extractor module names must be non-empty strings")
        module = importlib.import_module(module_name.strip())
        register = getattr(module, "register_extractors", None)
        if not callable(register):
            raise ValueError(
                f"extractor module {module_name!r} must expose register_extractors(registry)"
            )
        register(registry)

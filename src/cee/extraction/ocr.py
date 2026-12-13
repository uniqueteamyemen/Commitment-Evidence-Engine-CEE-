"""Optional Tesseract OCR processor with page-level confidence provenance."""

from __future__ import annotations

import re
import statistics
from typing import Any

from .registry import UnreadableDocumentError


class TesseractOCRAdapter:
    """Call Tesseract and retain per-page confidence as a measured OCR diagnostic."""

    extractor_id = "tesseract-ocr"
    version = "1.0.0"
    runtime_dependencies = ("Pillow", "pytesseract")

    @staticmethod
    def engine_dependency() -> dict[str, str]:
        """Return the installed system Tesseract engine version, if available."""
        try:
            import pytesseract

            engine_version = str(pytesseract.get_tesseract_version())
        except Exception:
            engine_version = "unavailable"
        return {
            "name": "tesseract",
            "version": engine_version,
            "kind": "system-executable",
        }

    @staticmethod
    def recognize_image(
        image: Any,
        *,
        language: str = "eng",
    ) -> tuple[str, dict[str, Any]]:
        if (
            not isinstance(language, str)
            or not re.fullmatch(r"[A-Za-z0-9_+\-]{2,64}", language)
        ):
            raise UnreadableDocumentError(
                "OCR language must contain 2-64 letters, digits, underscores, plus signs, or hyphens.",
                code="OCR_LANGUAGE_INVALID",
            )
        try:
            import pytesseract
            from importlib.metadata import version as package_version

            data = pytesseract.image_to_data(
                image,
                lang=language,
                config="--psm 6",
                output_type=pytesseract.Output.DICT,
            )
            engine_version = str(pytesseract.get_tesseract_version())
            words: list[str] = []
            line_words: dict[tuple[str, str, str], list[str]] = {}
            confidence_values: list[float] = []

            texts = data.get("text", [])
            confidences = data.get("conf", [])
            block_numbers = data.get("block_num", [])
            paragraph_numbers = data.get("par_num", [])
            line_numbers = data.get("line_num", [])

            for index, raw_text in enumerate(texts):
                word = str(raw_text or "").strip()
                if not word:
                    continue
                words.append(word)
                key = (
                    str(block_numbers[index]) if index < len(block_numbers) else "0",
                    str(paragraph_numbers[index]) if index < len(paragraph_numbers) else "0",
                    str(line_numbers[index]) if index < len(line_numbers) else "0",
                )
                line_words.setdefault(key, []).append(word)
                if index < len(confidences):
                    try:
                        confidence = float(confidences[index])
                    except (TypeError, ValueError):
                        confidence = -1.0
                    # Tesseract uses -1 for non-word structural rows.
                    if 0.0 <= confidence <= 100.0:
                        confidence_values.append(confidence)

            recognized = "\n".join(" ".join(group) for group in line_words.values())
            if confidence_values:
                confidence = {
                    "scale": "tesseract_0_100",
                    "aggregation": "word_confidence_mean_median_min_max",
                    "mean": format(statistics.fmean(confidence_values), ".2f"),
                    "median": format(statistics.median(confidence_values), ".2f"),
                    "minimum": format(min(confidence_values), ".2f"),
                    "maximum": format(max(confidence_values), ".2f"),
                    "word_count": len(confidence_values),
                    "is_calibrated_probability": False,
                }
            else:
                confidence = {
                    "scale": "tesseract_0_100",
                    "aggregation": "unavailable",
                    "mean": None,
                    "median": None,
                    "minimum": None,
                    "maximum": None,
                    "word_count": 0,
                    "is_calibrated_probability": False,
                }

            return recognized, {
                "text_provenance": "ocr",
                "extraction_method": "ocr",
                "ocr_engine": "tesseract",
                "ocr_engine_version": engine_version,
                "ocr_library_version": package_version("pytesseract"),
                "image_library_version": package_version("Pillow"),
                "ocr_language": language,
                "ocr_confidence": confidence,
            }
        except UnreadableDocumentError:
            raise
        except ImportError as exc:
            raise UnreadableDocumentError(
                "OCR requires the 'ocr' optional dependencies and a Tesseract executable.",
                code="OCR_DEPENDENCY_MISSING",
            ) from exc
        except Exception as exc:
            raise UnreadableDocumentError(
                f"Tesseract OCR failed ({type(exc).__name__}).",
                code="OCR_PROCESSING_ERROR",
            ) from exc

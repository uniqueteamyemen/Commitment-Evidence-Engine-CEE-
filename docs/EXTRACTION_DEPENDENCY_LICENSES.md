# Extraction Dependency and License Review

**Review date:** 2026-12-13  
**Scope:** Python distributions and external parser/OCR components declared or invoked by Phase D.  
**Purpose:** avoid introducing a strong-copyleft dependency into the CEE product without an explicit product/legal decision.

## Decision

The PDF adapter uses **pdfplumber**, built on **pdfminer.six**. It does not use PyMuPDF or import the PyMuPDF package. PyPI identifies pdfplumber as MIT and pdfminer.six as MIT. The current pdfplumber dependency chain also includes Pillow and pypdfium2; pypdfium2 and its PDFium binaries are permissively licensed, with separate bundled notices that must be preserved when distributing the binary wheel. See the upstream package metadata and release dependencies:
- https://pypi.org/project/pdfplumber/
- https://pypi.org/project/pdfminer.six/
- https://pypi.org/project/pypdfium2/
- https://github.com/jsvine/pdfplumber/releases

No PyMuPDF package is declared in the CEE optional dependencies or imported by the extractor code. PyMuPDF is intentionally not added.

## Reviewed components

The following table covers the format adapters and the directly identified parser/runtime dependencies used by this implementation. It is a focused review, not a generated SBOM of a specific deployment image.

| Component | Role in Phase D | License expression / notice | Source |
|---|---|---|---|
| pdfplumber | PDF text and table-region extraction | MIT | https://pypi.org/project/pdfplumber/ |
| pdfminer.six | PDF text/layout parser used by pdfplumber | MIT | https://pypi.org/project/pdfminer.six/ |
| Pillow | Image handling and PDF page image conversion | MIT-CMU | https://pypi.org/project/pillow/ |
| pypdfium2 | PDFium rendering backend used by current pdfplumber releases | Apache-2.0 OR BSD-3-Clause; PDFium is BSD-style, with additional notices in wheel builds | https://pypi.org/project/pypdfium2/ |
| cryptography | Encrypted-PDF support in the pdfminer dependency path | Apache-2.0 OR BSD-3-Clause | https://pypi.org/project/cryptography/ |
| cffi | Native binding dependency in the cryptography path | MIT-0 | https://pypi.org/project/cffi/ |
| pycparser | C parser dependency in the cffi path | BSD-3-Clause | https://pypi.org/project/pycparser/ |
| charset-normalizer | Text encoding detection | MIT | https://pypi.org/project/charset-normalizer/ |
| python-docx | DOCX structure and text extraction | MIT | https://pypi.org/project/python-docx/ |
| lxml | XML processing used by python-docx | BSD-3-Clause | https://pypi.org/project/lxml/ |
| openpyxl | XLSX workbook and cell extraction | MIT | https://pypi.org/project/openpyxl/ |
| et-xmlfile | XML writing dependency used by openpyxl | MIT | https://pypi.org/project/et-xmlfile/ |
| beautifulsoup4 | HTML parsing | MIT | https://pypi.org/project/beautifulsoup4/ |
| soupsieve | CSS selector implementation used by Beautiful Soup | MIT | https://pypi.org/project/soupsieve/ |
| pytesseract | Python wrapper for the Tesseract OCR engine | Apache-2.0 | https://pypi.org/project/pytesseract/ |
| packaging | Runtime dependency of pytesseract | Apache-2.0 OR BSD-2-Clause | https://pypi.org/project/packaging/ |
| Tesseract OCR | External OCR executable | Apache-2.0 | https://github.com/tesseract-ocr/tesseract |
| Leptonica | Image-processing library used by Tesseract | BSD-2-Clause (upstream describes its licensing as BSD-style) | https://github.com/tesseract-ocr/tesseract |

The separate pypdf project is BSD-3-Clause, but it is **not** the PDF implementation used in this branch:
https://github.com/py-pdf/pypdf/blob/main/pyproject.toml

## Runtime provenance

Each built-in adapter declares its parser/runtime distributions. The extraction result stores the installed distribution version of each declared dependency, the adapter code version, the Python runtime version, and (when OCR executes) the installed Tesseract executable version. The composite extractor_version is also part of the deterministic extraction identity.

The API and worker compare the declared Python adapter/runtime manifest when registering and executing a job. OCR-specific result metadata records the actual Tesseract engine version used for the extraction. This allows Phase E to anchor a quote to a specific extraction result and parser-runtime fingerprint rather than an unqualified adapter label.

## Distribution obligations and release gate

1. Include the license/copyright texts shipped with the exact wheels and executable packages in the distributed product notices.
2. Preserve the pypdfium2 wheel's PDFium and other bundled dependency notices (the wheel contains its own build-license material).
3. Preserve Tesseract and Leptonica notices when the OCR executable is distributed with CEE. Tesseract language/trained-data packages must be reviewed for the exact selected packages; do not infer their license solely from the engine license.
4. Generate and retain a complete SBOM plus license scan from the exact locked production environment/container image. This review does not claim to enumerate every transitive package, platform-specific wheel component, operating-system library, or optional dependency.
5. Re-run the scan whenever dependency lock files, Python version, platform wheel selection, or OCR engine/trained-data packages change.

## Explicit non-claim

This review finds no PyMuPDF/AGPL dependency in the CEE Phase D package declarations and documented parser chain reviewed above. It is not a legal opinion and does not replace the exact-build SBOM and license review required before commercial distribution.

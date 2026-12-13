"""CEE source-located extraction subsystem.

Format adapters and result contracts are importable without the optional
persistence/backend stack. MySQL-backed orchestration exports are loaded lazily.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

from .adapters import build_default_registry, register_extractor_modules
from .models import (
    EXTRACTION_CONTRACT_VERSION,
    EXTRACTION_RESULT_MEDIA_TYPE,
    ExtractedSegment,
    ExtractionResult,
    ExtractionStatus,
)
from .registry import (
    ExtractionAdapterRegistry,
    UnreadableDocumentError,
    UnsupportedFormatError,
)


_LAZY_EXPORTS = {
    "ExtractionRepository": (".repository", "ExtractionRepository"),
    "ExtractionService": (".service", "ExtractionService"),
    "build_extraction_service": (".service", "build_extraction_service"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute_name = target
    module = import_module(module_name, __name__)
    value = getattr(module, attribute_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_LAZY_EXPORTS))


__all__ = [
    "EXTRACTION_CONTRACT_VERSION",
    "EXTRACTION_RESULT_MEDIA_TYPE",
    "ExtractedSegment",
    "ExtractionAdapterRegistry",
    "ExtractionRepository",
    "ExtractionResult",
    "ExtractionService",
    "ExtractionStatus",
    "UnreadableDocumentError",
    "UnsupportedFormatError",
    "build_default_registry",
    "build_extraction_service",
    "register_extractor_modules",
]

"""Extensible source-acquisition adapters and services.

Lightweight HTTP, Sitemap and adapter-registry utilities are importable without
loading the optional SQLAlchemy persistence/worker layer. Persistence-backed
exports are resolved only when explicitly requested.
"""
from __future__ import annotations

from importlib import import_module

from .adapters import SourceAdapterRegistry, register_adapter_modules
from .http import AcquisitionError, FetchedResource, SafeHTTPFetcher, normalize_http_uri
from .sitemap import SitemapParseError, host_is_allowed, parse_sitemap_document

_LAZY_EXPORTS = {
    "SourcePersistenceConflict": (".repository", "SourcePersistenceConflict"),
    "SourceRegistration": (".repository", "SourceRegistration"),
    "SourceRegistrationConflict": (".repository", "SourceRegistrationConflict"),
    "SourceRepository": (".repository", "SourceRepository"),
    "SourceAcquisitionService": (".service", "SourceAcquisitionService"),
}

__all__ = [
    "AcquisitionError",
    "FetchedResource",
    "SafeHTTPFetcher",
    "SitemapParseError",
    "SourceAcquisitionService",
    "SourceAdapterRegistry",
    "SourcePersistenceConflict",
    "SourceRegistration",
    "SourceRegistrationConflict",
    "SourceRepository",
    "host_is_allowed",
    "normalize_http_uri",
    "parse_sitemap_document",
    "register_adapter_modules",
]


def __getattr__(name: str):
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute_name = target
    module = import_module(module_name, __name__)
    value = getattr(module, attribute_name)
    globals()[name] = value
    return value

"""Extensible source-acquisition adapters and services."""
from .http import AcquisitionError, FetchedResource, SafeHTTPFetcher, normalize_http_uri
from .repository import (
    SourcePersistenceConflict,
    SourceRegistration,
    SourceRegistrationConflict,
    SourceRepository,
)
from .service import (
    SourceAcquisitionService,
    SourceAdapterRegistry,
    register_adapter_modules,
)
from .sitemap import SitemapParseError, host_is_allowed, parse_sitemap_document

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

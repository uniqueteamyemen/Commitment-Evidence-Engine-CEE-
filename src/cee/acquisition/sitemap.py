"""Sitemap XML parsing and configurable host-boundary helpers."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit

from .http import normalize_http_uri


class SitemapParseError(ValueError):
    """The response is not a supported, safe Sitemap XML document."""


def parse_sitemap_document(content: bytes) -> tuple[str, list[str]]:
    """Return the Sitemap document kind and normalized locations.

    DTDs and entity declarations are rejected before invoking the XML parser.
    The fetcher enforces a configured byte limit before this function receives
    the response.
    """
    if not content:
        raise SitemapParseError("Sitemap document is empty")
    if re.search(rb"<!\s*(DOCTYPE|ENTITY)\b", content, flags=re.IGNORECASE):
        raise SitemapParseError("DTD and entity declarations are not accepted")
    try:
        root = ET.fromstring(content)
    except (ET.ParseError, ValueError) as exc:
        raise SitemapParseError("Sitemap XML is malformed") from exc

    root_kind = root.tag.rsplit("}", 1)[-1].lower()
    if root_kind not in {"sitemapindex", "urlset"}:
        raise SitemapParseError("XML root must be sitemapindex or urlset")

    values: list[str] = []
    seen: set[str] = set()
    expected_entry = "sitemap" if root_kind == "sitemapindex" else "url"
    for entry in list(root):
        if entry.tag.rsplit("}", 1)[-1].lower() != expected_entry:
            continue
        for child in list(entry):
            if child.tag.rsplit("}", 1)[-1].lower() != "loc" or not child.text:
                continue
            candidate = child.text.strip()
            try:
                normalized = normalize_http_uri(candidate)
            except ValueError as exc:
                raise SitemapParseError("Sitemap contains an invalid location URL") from exc
            if normalized not in seen:
                seen.add(normalized)
                values.append(normalized)
    return ("index" if root_kind == "sitemapindex" else "urlset", values)


def host_is_allowed(uri: str, allowed_domains: list[str]) -> bool:
    """Match an exact configured hostname or one of its subdomains."""
    host = (urlsplit(uri).hostname or "").lower().rstrip(".")
    for configured in allowed_domains:
        domain = configured.lower().strip().rstrip(".")
        if domain and (host == domain or host.endswith("." + domain)):
            return True
    return False

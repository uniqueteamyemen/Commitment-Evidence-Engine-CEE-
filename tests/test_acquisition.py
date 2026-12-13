from __future__ import annotations

from io import BytesIO
import socket
import sys
import types
import unittest
from unittest import mock
from types import SimpleNamespace
from datetime import datetime, timezone

from cee.acquisition.http import (
    AcquisitionError,
    SafeHTTPFetcher,
    normalize_http_uri,
    resolve_public_addresses,
)
from cee.acquisition.adapters import SourceAdapterRegistry, register_adapter_modules
from cee.acquisition.sitemap import (
    SitemapParseError,
    host_is_allowed,
    parse_sitemap_document,
)
from cee.runtime.contracts import InputRegistration, InputState


def dns_record(address: str, port: int = 80):
    return (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))


class FakeSocket:
    def __init__(self, response: bytes):
        self.response = response
        self.sent = b""
        self.closed = False

    def settimeout(self, _timeout):
        return None

    def sendall(self, value: bytes):
        self.sent += value

    def makefile(self, _mode):
        return BytesIO(self.response)

    def close(self):
        self.closed = True


class AcquisitionUnitTests(unittest.TestCase):
    def test_normalizes_bare_hostname_and_removes_fragment(self):
        self.assertEqual(
            normalize_http_uri("Example.COM/reports?q=1#section"),
            "https://example.com/reports?q=1",
        )

    def test_rejects_embedded_credentials_and_non_http_schemes(self):
        for value in ("https://user:pass@example.com/a", "file:///etc/passwd", "javascript:alert(1)"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    normalize_http_uri(value)

    def test_dns_resolution_rejects_private_and_mixed_public_private_answers(self):
        with self.assertRaises(AcquisitionError) as private:
            resolve_public_addresses(
                "example.test", 80,
                resolver=lambda *_args, **_kwargs: [dns_record("127.0.0.1")],
            )
        self.assertEqual(private.exception.code, "UNSAFE_DESTINATION")

        with self.assertRaises(AcquisitionError) as mixed:
            resolve_public_addresses(
                "example.test", 80,
                resolver=lambda *_args, **_kwargs: [
                    dns_record("8.8.8.8"), dns_record("10.0.0.5")
                ],
            )
        self.assertEqual(mixed.exception.code, "UNSAFE_DESTINATION")

    def test_fetch_connects_to_the_validated_ip_and_preserves_response_bytes(self):
        sockets = []

        def connector(address, timeout):
            self.assertEqual(address, ("8.8.8.8", 80))
            self.assertGreater(timeout, 0)
            sock = FakeSocket(
                b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\n"
                b"Content-Type: text/plain\r\nConnection: close\r\n\r\nDATA"
            )
            sockets.append(sock)
            return sock

        fetcher = SafeHTTPFetcher(
            resolver=lambda *_args, **_kwargs: [dns_record("8.8.8.8")],
            connector=connector,
        )
        result = fetcher.fetch("http://example.test/source", allowed_domains=["example.test"])
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.body, b"DATA")
        self.assertEqual(result.headers["content-type"], "text/plain")
        self.assertTrue(sockets[0].closed)
        self.assertIn(b"Connection: close", sockets[0].sent)

    def test_redirect_is_revalidated_before_a_second_connection(self):
        calls = []

        def connector(address, timeout):
            calls.append(address)
            return FakeSocket(
                b"HTTP/1.1 302 Found\r\nContent-Length: 0\r\n"
                b"Location: http://127.0.0.1/private\r\nConnection: close\r\n\r\n"
            )

        fetcher = SafeHTTPFetcher(
            resolver=lambda *_args, **_kwargs: [dns_record("8.8.8.8")],
            connector=connector,
        )
        with self.assertRaises(AcquisitionError) as blocked:
            fetcher.fetch("http://example.test/start", allowed_domains=["example.test"])
        self.assertEqual(blocked.exception.code, "UNSAFE_REDIRECT")
        self.assertEqual(len(calls), 1)

    def test_redirect_follows_allowlisted_cross_authority_and_reports_each_hop(self):
        origin_url = "http://example.test/robots.txt"
        policy_url = "http://policy.example.net/robots.txt"
        resolved_hosts = []
        connected_addresses = []
        requested_hops = []
        policy_body = b"User-agent: *\\nDisallow: /private\\n"

        def resolver(host, port, type):
            resolved_hosts.append((host, port))
            address = "8.8.8.8" if host == "example.test" else "9.9.9.9"
            return [dns_record(address, port)]

        def connector(address, timeout):
            connected_addresses.append(address)
            if address[0] == "8.8.8.8":
                response = (
                    b"HTTP/1.1 302 Found\\r\\n"
                    b"Location: http://policy.example.net/robots.txt\\r\\n"
                    b"Content-Length: 0\\r\\nConnection: close\\r\\n\\r\\n"
                )
            else:
                response = (
                    b"HTTP/1.1 200 OK\\r\\n"
                    + f"Content-Length: {len(policy_body)}\\r\\n".encode("ascii")
                    + b"Content-Type: text/plain\\r\\nConnection: close\\r\\n\\r\\n"
                    + policy_body
                )
            return FakeSocket(response)

        fetcher = SafeHTTPFetcher(resolver=resolver, connector=connector)
        result = fetcher.fetch(
            origin_url,
            allowed_domains=["example.test", "policy.example.net"],
            request_hook=requested_hops.append,
        )

        self.assertEqual(result.requested_url, origin_url)
        self.assertEqual(result.final_url, policy_url)
        self.assertEqual(result.redirects, (origin_url,))
        self.assertEqual(result.body, policy_body)
        self.assertEqual(
            resolved_hosts,
            [("example.test", 80), ("policy.example.net", 80)],
        )
        self.assertEqual(
            connected_addresses,
            [("8.8.8.8", 80), ("9.9.9.9", 80)],
        )
        self.assertEqual(requested_hops, [origin_url, policy_url])

    def test_redirect_to_authority_outside_allowlist_is_rejected_before_dns(self):
        resolver_hosts = []
        connector_calls = []

        def resolver(host, port, type):
            resolver_hosts.append(host)
            return [dns_record("8.8.8.8", port)]

        def connector(address, timeout):
            connector_calls.append(address)
            return FakeSocket(
                b"HTTP/1.1 302 Found\\r\\n"
                b"Location: http://policy.example.net/robots.txt\\r\\n"
                b"Content-Length: 0\\r\\nConnection: close\\r\\n\\r\\n"
            )

        fetcher = SafeHTTPFetcher(resolver=resolver, connector=connector)
        with self.assertRaises(AcquisitionError) as blocked:
            fetcher.fetch(
                "http://example.test/robots.txt",
                allowed_domains=["example.test"],
            )

        self.assertEqual(blocked.exception.code, "UNSAFE_REDIRECT")
        self.assertEqual(resolver_hosts, ["example.test"])
        self.assertEqual(connector_calls, [("8.8.8.8", 80)])

    def test_nonstandard_http_port_requires_explicit_server_configuration(self):
        fetcher = SafeHTTPFetcher(
            resolver=lambda *_args, **_kwargs: self.fail("DNS must not run for a blocked port"),
            connector=lambda *_args, **_kwargs: self.fail("no socket may be opened"),
        )
        with self.assertRaises(AcquisitionError) as blocked:
            fetcher.fetch("http://example.test:8080/source", allowed_domains=["example.test"])
        self.assertEqual(blocked.exception.code, "UNSAFE_PORT")

    def test_external_adapter_can_use_non_http_source_references(self):
        registry = SourceAdapterRegistry()
        adapter = lambda source, context, options: "acquired"
        registry.register("external-feed", adapter)
        self.assertIs(registry.get("external-feed"), adapter)
        self.assertIsNone(registry.get_uri_normalizer("external-feed"))

        registry.register(
            "url",
            adapter,
            source_uri_normalizer=normalize_http_uri,
        )
        normalizer = registry.get_uri_normalizer("url")
        self.assertEqual(normalizer("Example.COM/path"), "https://example.com/path")

    def test_optional_adapter_modules_register_extensions(self):
        registry = SourceAdapterRegistry()
        service = SimpleNamespace(adapters=registry)
        module_name = "cee_test_external_source_adapter"
        module = types.ModuleType(module_name)
        adapter = lambda source, context, options: "acquired"
        module.register_adapters = lambda target_registry, target_service: (
            target_registry.register("external-feed", adapter)
        )
        with mock.patch.dict(sys.modules, {module_name: module}):
            register_adapter_modules(service, (module_name,))
        self.assertIs(registry.get("external-feed"), adapter)

    def test_rejects_port_zero_and_invalid_http_limits(self):
        with self.assertRaises(ValueError):
            normalize_http_uri("https://example.test:0/path")
        with self.assertRaises(ValueError):
            SafeHTTPFetcher(timeout_seconds=float("nan"))
        with self.assertRaises(ValueError):
            SafeHTTPFetcher(max_redirects=True)
        with self.assertRaises(ValueError):
            SafeHTTPFetcher(max_bytes=True)

    def test_http_port_policy_is_validated(self):
        with self.assertRaises(ValueError):
            SafeHTTPFetcher(allowed_ports=())
        with self.assertRaises(ValueError):
            SafeHTTPFetcher(allowed_ports=(80, 0))
        with self.assertRaises(ValueError):
            SafeHTTPFetcher(allowed_ports=(80, True, 443))

    def test_response_size_is_bounded_by_content_length(self):
        fetcher = SafeHTTPFetcher(
            resolver=lambda *_args, **_kwargs: [dns_record("8.8.8.8")],
            connector=lambda *_args, **_kwargs: FakeSocket(
                b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n"
            ),
        )
        with self.assertRaises(AcquisitionError) as large:
            fetcher.fetch("http://example.test/large", max_bytes=10)
        self.assertEqual(large.exception.code, "RESOURCE_TOO_LARGE")

    def test_sitemap_parser_reads_urlsets_and_indexes(self):
        urlset = b"""<?xml version="1.0"?>
        <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <url><loc>https://example.test/a</loc></url>
          <url><loc>https://example.test/b</loc></url>
          <url><loc>https://example.test/a</loc></url>
        </urlset>"""
        kind, urls = parse_sitemap_document(urlset)
        self.assertEqual(kind, "urlset")
        self.assertEqual(urls, ["https://example.test/a", "https://example.test/b"])

        index = b"""<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <sitemap><loc>https://example.test/child.xml</loc></sitemap>
        </sitemapindex>"""
        kind, urls = parse_sitemap_document(index)
        self.assertEqual(kind, "index")
        self.assertEqual(urls, ["https://example.test/child.xml"])

    def test_sitemap_parser_rejects_dtd_and_unexpected_roots(self):
        with self.assertRaises(SitemapParseError):
            parse_sitemap_document(
                b'<!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><urlset/>'
            )
        with self.assertRaises(SitemapParseError):
            parse_sitemap_document(b"<html><body>not a sitemap</body></html>")

    def test_host_scope_uses_dns_label_boundaries(self):
        self.assertTrue(host_is_allowed("https://sub.example.test/a", ["example.test"]))
        self.assertTrue(host_is_allowed("https://example.test/a", ["example.test"]))
        self.assertFalse(host_is_allowed("https://example.test.attacker/a", ["example.test"]))

    def test_runtime_input_contract_accepts_extensible_source_kinds_and_opaque_refs(self):
        source = InputRegistration(
            input_id="input-external-1",
            case_id="case-1",
            submitted_by="actor-1",
            kind="external-feed",
            submitted_at=datetime(2026, 12, 12, tzinfo=timezone.utc),
            source_uri="feed://provider.example/accounts/42",
            state=InputState.QUEUED,
        )
        self.assertEqual(source.to_dict()["kind"], "external-feed")
        self.assertEqual(
            source.to_dict()["source_uri"],
            "feed://provider.example/accounts/42",
        )

    def test_source_adapter_registry_can_add_and_replace_types(self):
        registry = SourceAdapterRegistry()
        first = lambda source, context, options: "first"
        second = lambda source, context, options: "second"
        registry.register("custom-feed", first)
        self.assertIs(registry.get("CUSTOM-FEED"), first)
        with self.assertRaises(ValueError):
            registry.register("custom-feed", second)
        registry.register("custom-feed", second, replace=True)
        self.assertIs(registry.get("custom-feed"), second)
        self.assertEqual(registry.types(), ("custom-feed",))


if __name__ == "__main__":
    unittest.main()

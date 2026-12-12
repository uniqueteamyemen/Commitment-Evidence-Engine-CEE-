"""Bounded HTTP acquisition with DNS pinning and redirect revalidation."""
from __future__ import annotations

from dataclasses import dataclass
import http.client
import ipaddress
import math
import socket
import ssl
from typing import Callable
from urllib.parse import quote, urljoin, urlsplit, urlunsplit


class AcquisitionError(RuntimeError):
    """A classified source-acquisition failure."""

    def __init__(
        self,
        code: str,
        detail: str,
        *,
        retryable: bool = False,
        status_code: int | None = None,
        byte_count: int | None = None,
    ) -> None:
        super().__init__(detail)
        self.code = code[:160]
        self.retryable = retryable
        self.status_code = status_code
        self.byte_count = byte_count


@dataclass(frozen=True)
class FetchedResource:
    requested_url: str
    final_url: str
    status_code: int
    headers: dict[str, str]
    body: bytes
    redirects: tuple[str, ...]


def normalize_http_uri(value: str) -> str:
    """Normalize an absolute HTTP(S) URL or a bare hostname."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("source_uri must be a non-empty string")
    raw = value.strip()
    if any(ord(char) < 32 or ord(char) == 127 for char in raw):
        raise ValueError("source_uri contains control characters")
    if "://" not in raw:
        raw = "https://" + raw
    try:
        parsed = urlsplit(raw)
        port = parsed.port
        host = parsed.hostname
    except ValueError as exc:
        raise ValueError("source_uri is malformed") from exc
    if parsed.scheme.lower() not in {"http", "https"} or not host:
        raise ValueError("source_uri must use HTTP or HTTPS")
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("source port must be between 1 and 65535")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("embedded URL credentials are not accepted")
    if "%" in host:
        raise ValueError("scoped IP literals are not accepted")
    try:
        normalized_host = host.encode("idna").decode("ascii").lower().rstrip(".")
    except UnicodeError as exc:
        raise ValueError("source hostname is invalid") from exc
    if not normalized_host:
        raise ValueError("source hostname is invalid")
    authority = f"[{normalized_host}]" if ":" in normalized_host else normalized_host
    if port is not None:
        authority = f"{authority}:{port}"
    return urlunsplit(
        (parsed.scheme.lower(), authority, parsed.path or "/", parsed.query, "")
    )


def resolve_public_addresses(
    host: str,
    port: int,
    *,
    resolver: Callable[..., list] | None = None,
) -> tuple[str, ...]:
    """Resolve once, reject non-global results, and return pinned IP addresses."""
    lookup = resolver or socket.getaddrinfo
    try:
        records = lookup(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise AcquisitionError(
            "DNS_RESOLUTION_FAILED",
            f"Could not resolve source host: {host}",
            retryable=True,
        ) from exc
    addresses: list[str] = []
    for record in records:
        try:
            address = ipaddress.ip_address(record[4][0].split("%", 1)[0])
        except (ValueError, IndexError, TypeError) as exc:
            raise AcquisitionError(
                "DNS_INVALID_ADDRESS", "DNS returned an invalid address"
            ) from exc
        if not address.is_global:
            raise AcquisitionError(
                "UNSAFE_DESTINATION",
                f"Source host resolved to a non-public address: {address}",
            )
        value = str(address)
        if value not in addresses:
            addresses.append(value)
    if not addresses:
        raise AcquisitionError(
            "DNS_NO_ADDRESS",
            f"Source host has no usable address: {host}",
            retryable=True,
        )
    return tuple(addresses)


def _domain_matches(host: str, allowed_domains: list[str]) -> bool:
    normalized_host = host.lower().rstrip(".")
    for item in allowed_domains:
        if not isinstance(item, str) or not item.strip():
            continue
        try:
            domain = item.strip().encode("idna").decode("ascii").lower().rstrip(".")
        except UnicodeError:
            continue
        if normalized_host == domain or normalized_host.endswith("." + domain):
            return True
    return False


class SafeHTTPFetcher:
    """Fetch bounded HTTP resources without ambient proxy or automatic redirects."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 15.0,
        max_redirects: int = 5,
        max_bytes: int = 10 * 1024 * 1024,
        allowed_ports: tuple[int, ...] | list[int] | set[int] = (80, 443),
        user_agent: str = "CEE-Source-Acquisition/0.2",
        resolver: Callable[..., list] | None = None,
        connector: Callable[..., socket.socket] | None = None,
    ) -> None:
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(timeout_seconds)
            or timeout_seconds <= 0
            or isinstance(max_redirects, bool)
            or not isinstance(max_redirects, int)
            or max_redirects < 0
            or isinstance(max_bytes, bool)
            or not isinstance(max_bytes, int)
            or max_bytes < 1
        ):
            raise ValueError("invalid HTTP acquisition limits")
        if not isinstance(user_agent, str) or not user_agent.strip():
            raise ValueError("user_agent must be a non-empty string")
        if not isinstance(allowed_ports, (tuple, list, set)) or not allowed_ports:
            raise ValueError("allowed_ports must be a non-empty collection")
        if any(
            isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535
            for port in allowed_ports
        ):
            raise ValueError("allowed_ports must contain valid TCP port numbers")
        self.timeout_seconds = float(timeout_seconds)
        self.max_redirects = int(max_redirects)
        self.max_bytes = int(max_bytes)
        self.allowed_ports = frozenset(allowed_ports)
        self.user_agent = user_agent.replace("\r", "").replace("\n", "")[:256]
        self.resolver = resolver or socket.getaddrinfo
        self.connector = connector or socket.create_connection
        self.ssl_context = ssl.create_default_context()

    def fetch(
        self,
        uri: str,
        *,
        max_bytes: int | None = None,
        allowed_domains: list[str] | None = None,
        request_hook: Callable[[str], None] | None = None,
    ) -> FetchedResource:
        limit = self.max_bytes if max_bytes is None else max_bytes
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("max_bytes must be a positive integer")
        if allowed_domains is not None and (
            not isinstance(allowed_domains, list) or not allowed_domains
        ):
            raise ValueError("allowed_domains must be a non-empty list")
        requested = normalize_http_uri(uri)
        current = requested
        redirects: list[str] = []

        for hop in range(self.max_redirects + 1):
            parsed = urlsplit(current)
            host = parsed.hostname or ""
            if allowed_domains is not None and not _domain_matches(host, allowed_domains):
                raise AcquisitionError(
                    "UNSAFE_REDIRECT" if hop else "DOMAIN_NOT_ALLOWED",
                    f"Source host is outside allowed_domains: {host}",
                )
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            if port not in self.allowed_ports:
                raise AcquisitionError(
                    "UNSAFE_PORT",
                    f"Source port {port} is not enabled by the acquisition policy",
                )
            if request_hook is not None:
                request_hook(current)
            addresses = resolve_public_addresses(host, port, resolver=self.resolver)
            response_data: tuple[int, dict[str, str], bytes, str | None] | None = None
            last_error: Exception | None = None

            for address in addresses:
                raw_socket: socket.socket | None = None
                active_socket: socket.socket | None = None
                response: http.client.HTTPResponse | None = None
                try:
                    raw_socket = self.connector((address, port), timeout=self.timeout_seconds)
                    raw_socket.settimeout(self.timeout_seconds)
                    active_socket = (
                        self.ssl_context.wrap_socket(raw_socket, server_hostname=host)
                        if parsed.scheme == "https"
                        else raw_socket
                    )
                    request_path = quote(
                        parsed.path or "/",
                        safe="/%:@!$&()*+,;=-._~",
                    )
                    request_query = quote(
                        parsed.query,
                        safe="=&;%:+,/?@-._~!$()*",
                    )
                    target = request_path + (f"?{request_query}" if request_query else "")
                    host_header = f"[{host}]" if ":" in host else host
                    if parsed.port is not None:
                        host_header = f"{host_header}:{parsed.port}"
                    request = (
                        f"GET {target} HTTP/1.1\r\n"
                        f"Host: {host_header}\r\n"
                        f"User-Agent: {self.user_agent}\r\n"
                        "Accept: */*\r\n"
                        "Accept-Encoding: identity\r\n"
                        "Connection: close\r\n\r\n"
                    )
                    active_socket.sendall(request.encode("ascii"))
                    response = http.client.HTTPResponse(active_socket)
                    response.begin()
                    status = int(response.status)
                    headers = {
                        name.lower(): value
                        for name, value in response.getheaders()
                    }
                    location = headers.get("location")
                    if status in {301, 302, 303, 307, 308} and location:
                        response_data = (status, headers, b"", location)
                    else:
                        declared_length = headers.get("content-length")
                        if declared_length is not None:
                            try:
                                declared_size = int(declared_length)
                            except ValueError as exc:
                                raise AcquisitionError(
                                    "INVALID_CONTENT_LENGTH",
                                    "HTTP Content-Length is invalid",
                                ) from exc
                            if declared_size < 0:
                                raise AcquisitionError(
                                    "INVALID_CONTENT_LENGTH",
                                    "HTTP Content-Length cannot be negative",
                                )
                            if declared_size > limit:
                                raise AcquisitionError(
                                    "RESOURCE_TOO_LARGE",
                                    f"HTTP resource exceeds {limit} bytes",
                                )
                        body = response.read(limit + 1)
                        if len(body) > limit:
                            raise AcquisitionError(
                                "RESOURCE_TOO_LARGE",
                                f"HTTP resource exceeds {limit} bytes",
                            )
                        response_data = (status, headers, body, None)
                    break
                except AcquisitionError:
                    raise
                except (OSError, http.client.HTTPException, EOFError, ssl.SSLError) as exc:
                    last_error = exc
                finally:
                    if response is not None:
                        response.close()
                    if active_socket is not None:
                        active_socket.close()
                    elif raw_socket is not None:
                        raw_socket.close()

            if response_data is None:
                raise AcquisitionError(
                    "HTTP_CONNECTION_FAILED",
                    f"Could not connect to source host {host}: {last_error or 'no address worked'}",
                    retryable=True,
                ) from last_error

            status, headers, body, location = response_data
            if location is None:
                return FetchedResource(
                    requested_url=requested,
                    final_url=current,
                    status_code=status,
                    headers=headers,
                    body=body,
                    redirects=tuple(redirects),
                )
            if hop >= self.max_redirects:
                raise AcquisitionError(
                    "REDIRECT_LIMIT_EXCEEDED", "HTTP redirect limit was exceeded"
                )
            redirects.append(current)
            try:
                current = normalize_http_uri(urljoin(current, location))
            except ValueError as exc:
                raise AcquisitionError(
                    "INVALID_REDIRECT_TARGET", "HTTP redirect target is invalid"
                ) from exc

        raise AcquisitionError(
            "REDIRECT_LIMIT_EXCEEDED", "HTTP redirect limit was exceeded"
        )

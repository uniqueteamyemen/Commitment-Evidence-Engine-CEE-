"""Extensible source adapters and deterministic acquisition orchestration."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import logging
import math
from pathlib import Path
import re
from typing import Any, Callable
from urllib.parse import urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser
from uuid import uuid4

from ..artifacts.store import ArtifactStore
from ..jobs.repository import JobCancellationRequested
from ..jobs.worker import PermanentJobError
from ..persistence.models import ArtifactRow, SourceObservationRow
from ..runtime.contracts import InputState
from ..schema import canonical_bytes
from ..storage import ArtifactStorage
from .adapters import SourceAdapterRegistry, register_adapter_modules
from .http import AcquisitionError, FetchedResource, SafeHTTPFetcher, normalize_http_uri
from .repository import SourceRepository
from .sitemap import SitemapParseError, host_is_allowed, parse_sitemap_document


logger = logging.getLogger(__name__)
@dataclass(frozen=True)
class AdapterResult:
    state: str
    failure_code: str | None = None
    failure_detail: str | None = None


@dataclass
class RobotsPolicy:
    parser: RobotFileParser
    sitemap_locations: tuple[str, ...]
    outcome: str
    status_code: int | None


class SourceAcquisitionService:
    """Acquisition coordinator shared by the API and registered worker handler.

    The initial registry contains direct-URL and Sitemap adapters. Additional
    strategies can be registered or replaced without changing the API contract,
    source repository, or job worker.
    """

    def __init__(
        self,
        *,
        repository: SourceRepository,
        storage: ArtifactStorage,
        fetcher: SafeHTTPFetcher | None = None,
        adapters: SourceAdapterRegistry | None = None,
        default_max_pages: int = 50,
        max_pages_ceiling: int = 500,
        default_max_requests_per_host: int = 100,
        max_requests_per_host_ceiling: int = 1000,
        default_max_sitemaps: int = 20,
        max_sitemaps_ceiling: int = 100,
        default_max_depth: int = 5,
        max_depth_ceiling: int = 20,
        default_resource_bytes: int = 10 * 1024 * 1024,
        max_resource_bytes_ceiling: int = 50 * 1024 * 1024,
        fetch_timeout_seconds: float = 15.0,
        max_redirects: int = 5,
        allowed_http_ports: tuple[int, ...] = (80, 443),
        max_attempts_ceiling: int = 10,
        user_agent: str = "CEE-Source-Acquisition/0.2",
    ) -> None:
        for name, value in (
            ("default_max_pages", default_max_pages),
            ("max_pages_ceiling", max_pages_ceiling),
            ("default_max_requests_per_host", default_max_requests_per_host),
            ("max_requests_per_host_ceiling", max_requests_per_host_ceiling),
            ("default_max_sitemaps", default_max_sitemaps),
            ("max_sitemaps_ceiling", max_sitemaps_ceiling),
            ("default_max_depth", default_max_depth),
            ("max_depth_ceiling", max_depth_ceiling),
            ("default_resource_bytes", default_resource_bytes),
            ("max_resource_bytes_ceiling", max_resource_bytes_ceiling),
            ("max_attempts_ceiling", max_attempts_ceiling),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if default_max_pages > max_pages_ceiling:
            raise ValueError("default_max_pages cannot exceed max_pages_ceiling")
        if default_max_requests_per_host > max_requests_per_host_ceiling:
            raise ValueError(
                "default_max_requests_per_host cannot exceed max_requests_per_host_ceiling"
            )
        if default_max_sitemaps > max_sitemaps_ceiling:
            raise ValueError("default_max_sitemaps cannot exceed max_sitemaps_ceiling")
        if default_max_depth > max_depth_ceiling:
            raise ValueError("default_max_depth cannot exceed max_depth_ceiling")
        if default_resource_bytes > max_resource_bytes_ceiling:
            raise ValueError("default_resource_bytes cannot exceed max_resource_bytes_ceiling")

        self.repository = repository
        self.store = ArtifactStore(storage)
        if (
            isinstance(fetch_timeout_seconds, bool)
            or not isinstance(fetch_timeout_seconds, (int, float))
            or not math.isfinite(fetch_timeout_seconds)
            or fetch_timeout_seconds <= 0
        ):
            raise ValueError("fetch_timeout_seconds must be a finite positive number")
        if isinstance(max_redirects, bool) or not isinstance(max_redirects, int) or max_redirects < 0:
            raise ValueError("max_redirects must be a non-negative integer")
        self.fetcher = fetcher or SafeHTTPFetcher(
            max_bytes=default_resource_bytes,
            timeout_seconds=fetch_timeout_seconds,
            max_redirects=max_redirects,
            allowed_ports=allowed_http_ports,
            user_agent=user_agent,
        )
        self.adapters = adapters if adapters is not None else SourceAdapterRegistry()
        if self.adapters.get("url") is None:
            self.adapters.register(
                "url", self._acquire_direct_url,
                source_uri_normalizer=normalize_http_uri,
            )
        if self.adapters.get("sitemap") is None:
            self.adapters.register(
                "sitemap", self._acquire_sitemap,
                source_uri_normalizer=normalize_http_uri,
            )
        self.default_max_pages = default_max_pages
        self.max_pages_ceiling = max_pages_ceiling
        self.default_max_requests_per_host = default_max_requests_per_host
        self.max_requests_per_host_ceiling = max_requests_per_host_ceiling
        self.default_max_sitemaps = default_max_sitemaps
        self.max_sitemaps_ceiling = max_sitemaps_ceiling
        self.default_max_depth = default_max_depth
        self.max_depth_ceiling = max_depth_ceiling
        self.default_resource_bytes = default_resource_bytes
        self.max_resource_bytes_ceiling = max_resource_bytes_ceiling
        self.max_attempts_ceiling = max_attempts_ceiling
        self.user_agent = user_agent

    def register_source(
        self, *, tenant_id: str, case_id: str, actor_id: str,
        source_type: str, source_uri: str, options: dict[str, Any] | None = None,
        idempotency_key: str | None = None, max_attempts: int = 3,
    ):
        if not isinstance(source_type, str) or not source_type.strip():
            raise ValueError("source_type must be a non-empty string")
        if (
            isinstance(max_attempts, bool)
            or not isinstance(max_attempts, int)
            or not 1 <= max_attempts <= self.max_attempts_ceiling
        ):
            raise ValueError(
                f"max_attempts must be between 1 and {self.max_attempts_ceiling}"
            )
        adapter = self.adapters.get(source_type)
        if adapter is None:
            raise ValueError(f"no source adapter is registered for {source_type!r}")
        if options is not None and not isinstance(options, dict):
            raise ValueError("options must be a JSON object")
        source_type_key = source_type.strip().lower()
        source_options = dict(options or {})
        if source_type_key in {"url", "sitemap"}:
            max_requests = source_options.get(
                "max_requests_per_host", self.default_max_requests_per_host
            )
            if (
                isinstance(max_requests, bool)
                or not isinstance(max_requests, int)
                or not 1 <= max_requests <= self.max_requests_per_host_ceiling
            ):
                raise ValueError(
                    "max_requests_per_host must be an integer from "
                    f"1 to {self.max_requests_per_host_ceiling}"
                )
            source_options["max_requests_per_host"] = max_requests
        if not isinstance(source_uri, str) or not source_uri.strip():
            raise ValueError("source_uri must be a non-empty string")
        source_reference = source_uri.strip()
        if len(source_reference) > 2048:
            raise ValueError("source_uri exceeds 2048 characters")
        if any(ord(char) < 32 or ord(char) == 127 for char in source_reference):
            raise ValueError("source_uri contains control characters")
        normalizer = self.adapters.get_uri_normalizer(source_type_key)
        normalized_uri = (
            normalizer(source_reference) if normalizer else source_reference
        )
        return self.repository.register_source(
            tenant_id=tenant_id, case_id=case_id, actor_id=actor_id,
            source_type=source_type_key,
            source_uri=normalized_uri, options=source_options,
            idempotency_key=idempotency_key, max_attempts=max_attempts,
        )

    def handle_job(self, context: Any, payload: dict[str, Any]) -> None:
        input_id = payload.get("input_id")
        if not isinstance(input_id, str) or not input_id:
            raise PermanentJobError("INVALID_SOURCE_JOB", "Acquisition job has no input_id.")
        job = context.job
        source = self.repository.get_input(
            tenant_id=job.tenant_id, case_id=job.case_id, input_id=input_id
        )
        if source is None:
            raise PermanentJobError("SOURCE_INPUT_NOT_FOUND", "The registered source input no longer exists.")
        if source.state in {InputState.ACQUIRED.value, InputState.EMPTY.value}:
            context.update_progress(990)
            return
        adapter = self.adapters.get(source.kind)
        if adapter is None:
            self.repository.set_input_state(
                tenant_id=job.tenant_id, case_id=job.case_id, input_id=input_id,
                state=InputState.UNSUPPORTED.value, failure_code="SOURCE_ADAPTER_NOT_REGISTERED",
                failure_detail=f"No adapter is registered for source type {source.kind!r}.",
            )
            raise PermanentJobError(
                "SOURCE_ADAPTER_NOT_REGISTERED",
                f"No source adapter is registered for {source.kind!r}.",
            )

        self.repository.set_input_state(
            tenant_id=job.tenant_id, case_id=job.case_id, input_id=input_id,
            state=InputState.PROCESSING.value,
        )
        options = source.source_options_json or {}
        try:
            context.check_cancelled()
            result_state = adapter(source, context, dict(options))
        except JobCancellationRequested as exc:
            self.repository.record_observation(
                tenant_id=job.tenant_id, case_id=job.case_id,
                input_id=input_id, source_kind="source_request",
                requested_uri=source.source_uri, final_uri=None,
                outcome="cancelled", failure_code="JOB_CANCELLED",
                observation={"detail": str(exc)[:1000]},
            )
            self.repository.set_input_state(
                tenant_id=job.tenant_id, case_id=job.case_id, input_id=input_id,
                state=InputState.CANCELLED.value,
                failure_code="JOB_CANCELLED", failure_detail=str(exc),
            )
            raise
        except AcquisitionError as exc:
            self._observe_failure(
                tenant_id=job.tenant_id, case_id=job.case_id, input_id=input_id,
                source_kind="source_request", requested_uri=source.source_uri,
                code=exc.code, detail=str(exc), retryable=exc.retryable,
                http_status=exc.status_code, byte_count=exc.byte_count,
            )
            blocked_codes = {
                "ROBOTS_DENIED", "UNSAFE_DESTINATION", "UNSAFE_REDIRECT", "HOST_REQUEST_LIMIT_REACHED",
                "UNSAFE_PORT", "DOMAIN_NOT_ALLOWED", "NO_ALLOWED_SITEMAP", "SOURCE_BLOCKED",
            }
            if exc.retryable and job.attempt < job.max_attempts:
                self.repository.set_input_state(
                    tenant_id=job.tenant_id, case_id=job.case_id, input_id=input_id,
                    state=InputState.QUEUED.value,
                    failure_code=exc.code, failure_detail=str(exc),
                )
                raise
            terminal_state = (
                InputState.BLOCKED.value
                if exc.code in blocked_codes
                else InputState.UNAVAILABLE.value
                if exc.code in {"SOURCE_UNAVAILABLE", "ROBOTS_UNAVAILABLE", "DNS_NO_ADDRESS", "DNS_RESOLUTION_FAILED"}
                else InputState.UNAVAILABLE.value
                if exc.retryable
                else InputState.FAILED.value
            )
            self.repository.set_input_state(
                tenant_id=job.tenant_id, case_id=job.case_id, input_id=input_id,
                state=terminal_state,
                failure_code=exc.code, failure_detail=str(exc),
            )
            raise PermanentJobError(exc.code, str(exc)) from exc
        except (SitemapParseError, ValueError) as exc:
            self._observe_failure(
                tenant_id=job.tenant_id, case_id=job.case_id, input_id=input_id,
                source_kind="source_request", requested_uri=source.source_uri,
                code="SOURCE_INVALID", detail=str(exc), retryable=False,
            )
            self.repository.set_input_state(
                tenant_id=job.tenant_id, case_id=job.case_id, input_id=input_id,
                state=InputState.FAILED.value, failure_code="SOURCE_INVALID",
                failure_detail=str(exc),
            )
            raise PermanentJobError("SOURCE_INVALID", str(exc)) from exc
        except Exception as exc:
            failure_detail = f"{type(exc).__name__}: {exc}"[:1000]
            self._observe_failure(
                tenant_id=job.tenant_id, case_id=job.case_id, input_id=input_id,
                source_kind="source_request", requested_uri=source.source_uri,
                code="ACQUISITION_INTERNAL_ERROR", detail=failure_detail,
                retryable=job.attempt < job.max_attempts,
            )
            if job.attempt < job.max_attempts:
                self.repository.set_input_state(
                    tenant_id=job.tenant_id, case_id=job.case_id, input_id=input_id,
                    state=InputState.QUEUED.value,
                    failure_code="ACQUISITION_INTERNAL_ERROR",
                    failure_detail=failure_detail,
                )
                raise
            self.repository.set_input_state(
                tenant_id=job.tenant_id, case_id=job.case_id, input_id=input_id,
                state=InputState.FAILED.value,
                failure_code="ACQUISITION_INTERNAL_ERROR",
                failure_detail=failure_detail,
            )
            raise PermanentJobError(
                "ACQUISITION_INTERNAL_ERROR", failure_detail
            ) from exc

        self.repository.set_input_state(
            tenant_id=job.tenant_id, case_id=job.case_id, input_id=input_id,
            state=result_state,
        )
        context.update_progress(990)

    def _observe_failure(
        self, *, tenant_id: str, case_id: str, input_id: str,
        source_kind: str, requested_uri: str | None, code: str,
        detail: str, retryable: bool, http_status: int | None = None,
        byte_count: int | None = None,
    ) -> None:
        if code in {
            "ROBOTS_DENIED", "ROBOTS_DISALLOWED", "UNSAFE_DESTINATION",
            "UNSAFE_REDIRECT", "UNSAFE_PORT", "HOST_REQUEST_LIMIT_REACHED", "DOMAIN_NOT_ALLOWED", "NO_ALLOWED_SITEMAP",
            "SOURCE_BLOCKED",
        }:
            outcome = "blocked"
        elif retryable or code in {
            "SOURCE_UNAVAILABLE", "ROBOTS_UNAVAILABLE",
            "DNS_RESOLUTION_FAILED", "DNS_NO_ADDRESS",
        }:
            outcome = "unavailable"
        else:
            outcome = "failed"
        self.repository.record_observation(
            tenant_id=tenant_id, case_id=case_id, input_id=input_id,
            source_kind=source_kind, requested_uri=requested_uri, final_uri=None,
            outcome=outcome, http_status=http_status, byte_count=byte_count,
            failure_code=code,
            observation={"detail": detail[:1000], "retryable": retryable},
        )

    def _options(
        self, source_uri: str, options: dict[str, Any], *,
        include_sitemap_limits: bool,
    ) -> dict[str, Any]:
        allowed = options.get("allowed_domains")
        if allowed is None:
            allowed_domains = [urlsplit(source_uri).hostname or ""]
        else:
            if not isinstance(allowed, list) or not allowed:
                raise ValueError("allowed_domains must be a non-empty list when supplied")
            allowed_domains = []
            for item in allowed:
                if not isinstance(item, str) or not item.strip():
                    raise ValueError("allowed_domains entries must be non-empty hostnames")
                host = item.strip().lower().rstrip(".")
                if "://" in host or "/" in host or ":" in host:
                    raise ValueError("allowed_domains entries must be hostnames, not URLs")
                try:
                    host = host.encode("idna").decode("ascii")
                except UnicodeError as exc:
                    raise ValueError("allowed_domains contains an invalid hostname") from exc
                if host not in allowed_domains:
                    allowed_domains.append(host)
        if not host_is_allowed(source_uri, allowed_domains):
            raise ValueError("the submitted source host is outside allowed_domains")

        max_resource_bytes = options.get("max_resource_bytes", self.default_resource_bytes)
        if (
            isinstance(max_resource_bytes, bool)
            or not isinstance(max_resource_bytes, int)
            or not 1 <= max_resource_bytes <= self.max_resource_bytes_ceiling
        ):
            raise ValueError(
                f"max_resource_bytes must be an integer from 1 to {self.max_resource_bytes_ceiling}"
            )
        max_requests = options.get(
            "max_requests_per_host", self.default_max_requests_per_host
        )
        if (
            isinstance(max_requests, bool)
            or not isinstance(max_requests, int)
            or not 1 <= max_requests <= self.max_requests_per_host_ceiling
        ):
            raise ValueError(
                "max_requests_per_host must be an integer from "
                f"1 to {self.max_requests_per_host_ceiling}"
            )
        result: dict[str, Any] = {
            "allowed_domains": allowed_domains,
            "max_resource_bytes": max_resource_bytes,
            "max_requests_per_host": max_requests,
        }
        if include_sitemap_limits:
            for name, default, ceiling in (
                ("max_pages", self.default_max_pages, self.max_pages_ceiling),
                ("max_sitemaps", self.default_max_sitemaps, self.max_sitemaps_ceiling),
                ("max_depth", self.default_max_depth, self.max_depth_ceiling),
            ):
                value = options.get(name, default)
                if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= ceiling:
                    raise ValueError(f"{name} must be an integer between 0 and {ceiling}")
                if name != "max_depth" and value < 1:
                    raise ValueError(f"{name} must be at least 1")
                result[name] = value
            respect = options.get("respect_robots", True)
            if not isinstance(respect, bool):
                raise ValueError("respect_robots must be boolean")
            result["respect_robots"] = respect
        return result

    def _fetch(
        self, uri: str, *, allowed_domains: list[str], max_bytes: int | None = None,
        request_hook: Callable[[str], None] | None = None,
    ) -> FetchedResource:
        kwargs: dict[str, Any] = {
            "max_bytes": max_bytes or self.default_resource_bytes,
            "allowed_domains": allowed_domains,
        }
        if request_hook is not None:
            kwargs["request_hook"] = request_hook
        return self.fetcher.fetch(uri, **kwargs)

    def _request_guard(
        self, *, tenant_id: str, case_id: str, input_id: str,
        limit: int, observations: list[SourceObservationRow],
    ) -> Callable[[str], None]:
        """Reserve and persist every outbound HTTP hop before connecting.

        The request ledger is durable across worker crashes. Legacy completed
        observations are counted only when they have no corresponding request
        reservation, avoiding double-counting after an upgrade.
        """
        counts: dict[str, int] = {}
        reserved_uris: set[str] = set()

        def add(uri: str | None) -> None:
            if not isinstance(uri, str) or not uri:
                return
            host = (urlsplit(uri).hostname or "").lower().rstrip(".")
            if not host:
                return
            counts[host] = counts.get(host, 0) + 1

        for observation in observations:
            if observation.source_kind == "http_request" and observation.outcome == "requested":
                uri = observation.requested_uri
                if isinstance(uri, str) and uri:
                    reserved_uris.add(uri)
                    add(uri)

        legacy_kinds = {
            "robots", "direct_url", "sitemap_document", "discovered_page"
        }
        for observation in observations:
            if observation.source_kind not in legacy_kinds:
                continue
            if (
                observation.http_status is None
                and observation.outcome not in {"acquired", "empty"}
            ):
                continue
            if observation.requested_uri not in reserved_uris:
                add(observation.requested_uri)
            details = observation.observation_json or {}
            redirects = details.get("redirects", [])
            if isinstance(redirects, list):
                for redirect_uri in redirects:
                    if redirect_uri not in reserved_uris:
                        add(redirect_uri)

        def reserve(uri: str) -> None:
            host = (urlsplit(uri).hostname or "").lower().rstrip(".")
            if not host:
                raise AcquisitionError("INVALID_REQUEST_HOST", "HTTP request has no hostname")
            used = counts.get(host, 0)
            if used >= limit:
                raise AcquisitionError(
                    "HOST_REQUEST_LIMIT_REACHED",
                    f"Per-host request limit ({limit}) reached for {host}",
                )
            # Persist before DNS resolution/socket activity. A crash after this
            # point consumes the request budget rather than allowing a retry
            # to exceed the configured per-host ceiling.
            self.repository.record_observation(
                tenant_id=tenant_id, case_id=case_id, input_id=input_id,
                source_kind="http_request", requested_uri=uri, final_uri=None,
                outcome="requested",
                observation={"host": host, "ordinal": used + 1},
            )
            counts[host] = used + 1
            reserved_uris.add(uri)

        return reserve

    def _new_observation(
        self, *, tenant_id: str, case_id: str, input_id: str,
        source_kind: str, requested_uri: str | None, final_uri: str | None,
        outcome: str, status: int | None, record_count: int | None,
        byte_count: int | None, failure_code: str | None,
        details: dict[str, Any], extracted_char_count: int | None = None,
    ) -> SourceObservationRow:
        now = datetime.now(timezone.utc)
        return SourceObservationRow(
            source_id=f"source-{uuid4().hex}",
            tenant_id=tenant_id, case_id=case_id, input_id=input_id,
            source_kind=source_kind[:32],
            requested_uri=requested_uri, final_uri=final_uri,
            outcome=outcome[:40], checked_at=now, http_status=status,
            record_count=record_count, byte_count=byte_count,
            extracted_char_count=extracted_char_count,
            failure_code=failure_code[:160] if failure_code else None,
            observation_json=details, created_at=now,
        )

    def _capture(
        self, *, source: Any, resource: FetchedResource,
        source_kind: str, parent_artifact_id: str | None,
        record_count: int | None = None,
        source_locator: dict[str, Any] | None = None,
    ) -> tuple[str | None, bool]:
        tenant_id, case_id, input_id = source.tenant_id, source.case_id, source.input_id
        body = resource.body
        if not body:
            self.repository.record_observation(
                tenant_id=tenant_id, case_id=case_id, input_id=input_id,
                source_kind=source_kind, requested_uri=resource.requested_url,
                final_uri=resource.final_url, outcome="empty",
                http_status=resource.status_code, record_count=record_count,
                byte_count=0,
                observation={
                    "redirects": list(resource.redirects),
                    "content_type": resource.headers.get("content-type"),
                },
            )
            return None, False

        sha256 = hashlib.sha256(body).hexdigest()
        content_type = resource.headers.get("content-type", "application/octet-stream")
        media_type = content_type.split(";", 1)[0].strip().lower()[:160] or "application/octet-stream"
        existing = self.repository.find_artifact_by_digest(
            tenant_id=tenant_id, case_id=case_id, sha256=sha256
        )
        artifact_id = existing.artifact_id if existing is not None else f"artifact-{uuid4().hex}"
        tenant_storage_id = hashlib.sha256(tenant_id.encode("utf-8")).hexdigest()
        storage_key = (
            existing.storage_key if existing is not None else
            f"tenants/{tenant_storage_id}/cases/{case_id}/artifacts/{artifact_id}"
        )
        artifact = existing or ArtifactRow(
            artifact_id=artifact_id, tenant_id=tenant_id, case_id=case_id,
            artifact_sha256=sha256, storage_key=storage_key,
            artifact_kind="source_capture", media_type=media_type,
            byte_length=len(body), source_uri=resource.final_url,
            source_locator={
                "requested_uri": resource.requested_url,
                "final_uri": resource.final_url,
                "redirects": list(resource.redirects),
                "source_kind": source_kind,
                "input_id": input_id,
                **(source_locator or {}),
            },
            parent_artifact_id=parent_artifact_id,
            created_at=datetime.now(timezone.utc),
        )
        wrote_storage = False
        if existing is None:
            import io
            self.store.put_verified(
                storage_key, io.BytesIO(body),
                expected_sha256=sha256, expected_byte_length=len(body),
            )
            wrote_storage = True

        observation = self._new_observation(
            tenant_id=tenant_id, case_id=case_id, input_id=input_id,
            source_kind=source_kind, requested_uri=resource.requested_url,
            final_uri=resource.final_url, outcome="acquired",
            status=resource.status_code, record_count=record_count,
            byte_count=len(body), failure_code=None,
            details={
                "sha256": sha256, "byte_length": len(body),
                "content_type": media_type, "redirects": list(resource.redirects),
                "artifact_id": artifact_id,
                "parent_artifact_id": parent_artifact_id,
                **(source_locator or {}),
            },
        )
        try:
            persisted, reused = self.repository.persist_source_capture(
                tenant_id=tenant_id, case_id=case_id, input_id=input_id,
                artifact=artifact, observation=observation,
            )
        except Exception:
            if wrote_storage:
                try:
                    self.store.delete(storage_key)
                except Exception:
                    logger.exception("Could not compensate uncommitted source artifact %s", storage_key)
            raise
        if wrote_storage and reused:
            self.store.delete(storage_key)
        return persisted.artifact_id, reused

    def _check_http_status(self, resource: FetchedResource) -> None:
        if 200 <= resource.status_code < 300:
            return
        if resource.status_code in {401, 403, 451}:
            raise AcquisitionError(
                "SOURCE_BLOCKED",
                f"Source access was blocked by HTTP {resource.status_code}",
                status_code=resource.status_code,
                byte_count=len(resource.body),
            )
        if resource.status_code in {404, 410}:
            raise AcquisitionError(
                "SOURCE_UNAVAILABLE",
                f"Source returned HTTP {resource.status_code}",
                status_code=resource.status_code,
                byte_count=len(resource.body),
            )
        raise AcquisitionError(
            "SOURCE_HTTP_ERROR",
            f"Source returned HTTP {resource.status_code}",
            retryable=resource.status_code in {408, 425, 429, 500, 502, 503, 504},
            status_code=resource.status_code,
            byte_count=len(resource.body),
        )

    def _acquire_direct_url(
        self, source: Any, context: Any, options: dict[str, Any]
    ) -> str:
        source_uri = source.source_uri
        config = self._options(source_uri, options, include_sitemap_limits=False)
        prior_observations = self.repository.list_observations(
            tenant_id=source.tenant_id, case_id=source.case_id,
            input_id=source.input_id,
        )
        completed = [
            item for item in prior_observations
            if item.source_kind == "direct_url" and item.outcome in {"acquired", "empty"}
        ]
        if completed:
            return (
                InputState.EMPTY.value
                if completed[-1].outcome == "empty"
                else InputState.ACQUIRED.value
            )
        request_hook = self._request_guard(
            tenant_id=source.tenant_id, case_id=source.case_id,
            input_id=source.input_id, limit=config["max_requests_per_host"],
            observations=prior_observations,
        )
        resource = self._fetch(
            source_uri, allowed_domains=config["allowed_domains"],
            max_bytes=config["max_resource_bytes"], request_hook=request_hook,
        )
        self._check_http_status(resource)
        self._capture(
            source=source, resource=resource, source_kind="direct_url",
            parent_artifact_id=None,
            source_locator={"discovery_method": "user_supplied_url"},
        )
        return InputState.EMPTY.value if not resource.body else InputState.ACQUIRED.value

    def _robots_policy(
        self, *, source: Any, uri: str, cache: dict[str, RobotsPolicy],
        allowed_domains: list[str],
        request_hook: Callable[[str], None] | None = None,
    ) -> RobotsPolicy:
        parsed = urlsplit(uri)
        origin = urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))
        if origin in cache:
            return cache[origin]
        robots_url = origin + "/robots.txt"
        resource = self._fetch(
            robots_url, allowed_domains=allowed_domains, request_hook=request_hook
        )
        if resource.status_code in {404, 410}:
            # A robots redirect is evaluated in the context of its initial
            # authority (RFC 9309 §2.3.1.2), not the redirect destination.
            parser = RobotFileParser(robots_url)
            parser.parse([])
            policy = RobotsPolicy(parser, (), "missing", resource.status_code)
        elif resource.status_code == 200:
            text = resource.body.decode("utf-8", errors="replace")
            # Preserve the requesting origin even when robots.txt is served
            # after a cross-authority redirect (RFC 9309 §2.3.1.2).
            parser = RobotFileParser(robots_url)
            parser.parse(text.splitlines())
            policy = RobotsPolicy(
                parser, tuple(parser.site_maps() or ()), "acquired", 200
            )
        else:
            code = (
                "ROBOTS_UNAVAILABLE"
                if resource.status_code in {408, 425, 429, 500, 502, 503, 504}
                else "ROBOTS_DENIED"
            )
            self.repository.record_observation(
                tenant_id=source.tenant_id, case_id=source.case_id,
                input_id=source.input_id, source_kind="robots",
                requested_uri=robots_url, final_uri=resource.final_url,
                outcome="unavailable" if code == "ROBOTS_UNAVAILABLE" else "blocked",
                http_status=resource.status_code, byte_count=len(resource.body),
                failure_code=code,
                observation={
                    "detail": f"robots.txt returned HTTP {resource.status_code}",
                    "redirects": list(resource.redirects),
                },
            )
            raise AcquisitionError(
                code, f"robots.txt returned HTTP {resource.status_code}",
                retryable=resource.status_code in {408, 425, 429, 500, 502, 503, 504},
                status_code=resource.status_code,
                byte_count=len(resource.body),
            )
        self.repository.record_observation(
            tenant_id=source.tenant_id, case_id=source.case_id,
            input_id=source.input_id, source_kind="robots",
            requested_uri=robots_url, final_uri=resource.final_url,
            outcome=(
                "acquired" if policy.outcome == "acquired"
                else "empty" if policy.outcome == "missing"
                else "unavailable"
            ),
            http_status=resource.status_code, record_count=len(policy.parser.entries),
            byte_count=len(resource.body),
            observation={
                "policy": policy.outcome,
                "sitemap_locations": list(policy.sitemap_locations),
                "redirects": list(resource.redirects),
            },
        )
        cache[origin] = policy
        return policy

    def _robots_allows(
        self, *, source: Any, uri: str, cache: dict[str, RobotsPolicy],
        allowed_domains: list[str],
        request_hook: Callable[[str], None] | None = None,
    ) -> bool:
        policy = self._robots_policy(
            source=source, uri=uri, cache=cache, allowed_domains=allowed_domains,
            request_hook=request_hook,
        )
        return policy.parser.can_fetch(self.user_agent, uri)

    def _acquire_sitemap(
        self, source: Any, context: Any, options: dict[str, Any]
    ) -> str:
        source_uri = source.source_uri
        config = self._options(source_uri, options, include_sitemap_limits=True)
        allowed_domains = config["allowed_domains"]
        prior_observations = self.repository.list_observations(
            tenant_id=source.tenant_id, case_id=source.case_id,
            input_id=source.input_id,
        )
        completed_pages = {
            item.requested_uri: item.outcome
            for item in prior_observations
            if item.source_kind == "discovered_page"
            and item.outcome in {"acquired", "empty"}
            and item.requested_uri
        }
        completed_sitemaps = {
            item.requested_uri: item
            for item in prior_observations
            if item.source_kind == "sitemap_document"
            and item.outcome in {"acquired", "empty"}
            and item.requested_uri
        }
        request_hook = self._request_guard(
            tenant_id=source.tenant_id, case_id=source.case_id,
            input_id=source.input_id, limit=config["max_requests_per_host"],
            observations=prior_observations,
        )
        robots_cache: dict[str, RobotsPolicy] = {}
        parsed_start = urlsplit(source_uri)
        is_domain_root = parsed_start.path in {"", "/"} and not parsed_start.query
        if is_domain_root:
            root_policy = self._robots_policy(
                source=source, uri=source_uri, cache=robots_cache,
                allowed_domains=allowed_domains, request_hook=request_hook,
            )
            sitemap_uris = list(root_policy.sitemap_locations)
            if not sitemap_uris:
                self.repository.record_observation(
                    tenant_id=source.tenant_id, case_id=source.case_id,
                    input_id=source.input_id, source_kind="sitemap_discovery",
                    requested_uri=source_uri, final_uri=source_uri, outcome="empty",
                    record_count=0,
                    observation={"reason": "robots.txt did not advertise a Sitemap location"},
                )
                return InputState.EMPTY.value
        else:
            sitemap_uris = [source_uri]

        sitemap_uris = [
            normalize_http_uri(uri) for uri in sitemap_uris
            if host_is_allowed(uri, allowed_domains)
        ]
        if not sitemap_uris:
            self.repository.record_observation(
                tenant_id=source.tenant_id, case_id=source.case_id,
                input_id=source.input_id, source_kind="sitemap_discovery",
                requested_uri=source_uri, final_uri=None, outcome="blocked",
                failure_code="NO_ALLOWED_SITEMAP",
                observation={"reason": "No advertised Sitemap location matched allowed_domains"},
            )
            return InputState.BLOCKED.value

        visited: set[str] = set()
        sitemap_queue: list[tuple[str, int, str | None]] = [
            (uri, 0, None) for uri in sitemap_uris
        ]
        discovered_pages: list[tuple[str, str | None]] = []
        captured_sitemaps = 0
        processed_sitemaps = 0
        successful_pages = 0
        failed_resources = 0
        blocked_resources = 0
        unsupported_resources = 0
        empty_resources = 0
        sitemap_limit_reached = False
        page_limit_reached = False

        while sitemap_queue and processed_sitemaps < config["max_sitemaps"]:
            context.check_cancelled()
            processed_sitemaps += 1
            sitemap_uri, depth, parent_artifact_id = sitemap_queue.pop(0)
            if sitemap_uri in visited:
                continue
            visited.add(sitemap_uri)
            if depth > config["max_depth"]:
                self.repository.record_observation(
                    tenant_id=source.tenant_id, case_id=source.case_id,
                    input_id=source.input_id, source_kind="sitemap_document",
                    requested_uri=sitemap_uri, final_uri=None, outcome="blocked",
                    failure_code="SITEMAP_DEPTH_LIMIT",
                    observation={"depth": depth, "limit": config["max_depth"]},
                )
                failed_resources += 1
                blocked_resources += 1
                continue
            if not host_is_allowed(sitemap_uri, allowed_domains):
                self.repository.record_observation(
                    tenant_id=source.tenant_id, case_id=source.case_id,
                    input_id=source.input_id, source_kind="sitemap_document",
                    requested_uri=sitemap_uri, final_uri=None, outcome="blocked",
                    failure_code="DOMAIN_NOT_ALLOWED",
                    observation={"reason": "Sitemap host is outside allowed_domains"},
                )
                failed_resources += 1
                blocked_resources += 1
                continue
            if config["respect_robots"] and not self._robots_allows(
                source=source, uri=sitemap_uri, cache=robots_cache,
                allowed_domains=allowed_domains, request_hook=request_hook,
            ):
                self.repository.record_observation(
                    tenant_id=source.tenant_id, case_id=source.case_id,
                    input_id=source.input_id, source_kind="sitemap_document",
                    requested_uri=sitemap_uri, final_uri=None, outcome="blocked",
                    failure_code="ROBOTS_DISALLOWED",
                    observation={"reason": "robots.txt disallows this Sitemap URL"},
                )
                failed_resources += 1
                blocked_resources += 1
                continue
            try:
                checkpoint = completed_sitemaps.get(sitemap_uri)
                if checkpoint is not None and checkpoint.outcome == "empty":
                    empty_resources += 1
                    continue
                if checkpoint is not None:
                    checkpoint_details = checkpoint.observation_json or {}
                    checkpoint_artifact_id = checkpoint_details.get("artifact_id")
                    if not isinstance(checkpoint_artifact_id, str) or not checkpoint_artifact_id:
                        raise AcquisitionError(
                            "CHECKPOINT_ARTIFACT_MISSING",
                            "A completed Sitemap checkpoint has no artifact reference",
                        )
                    checkpoint_artifact = self.repository.get_artifact(
                        tenant_id=source.tenant_id,
                        case_id=source.case_id,
                        artifact_id=checkpoint_artifact_id,
                    )
                    if checkpoint_artifact is None:
                        raise AcquisitionError(
                            "CHECKPOINT_ARTIFACT_MISSING",
                            "A completed Sitemap checkpoint artifact is unavailable",
                        )
                    with self.store.open_verified(
                        checkpoint_artifact.storage_key,
                        expected_sha256=checkpoint_artifact.artifact_sha256,
                        expected_byte_length=checkpoint_artifact.byte_length,
                    ) as stored:
                        sitemap_body = stored.read()
                    document_kind, locations = parse_sitemap_document(sitemap_body)
                    artifact_id = checkpoint_artifact.artifact_id
                else:
                    resource = self._fetch(
                        sitemap_uri, allowed_domains=allowed_domains,
                        max_bytes=config["max_resource_bytes"], request_hook=request_hook,
                    )
                    self._check_http_status(resource)
                    if not resource.body:
                        self._capture(
                            source=source, resource=resource,
                            source_kind="sitemap_document",
                            parent_artifact_id=parent_artifact_id,
                            source_locator={"depth": depth},
                        )
                        empty_resources += 1
                        continue
                    document_kind, locations = parse_sitemap_document(resource.body)
                    artifact_id, _ = self._capture(
                        source=source, resource=resource,
                        source_kind="sitemap_document",
                        parent_artifact_id=parent_artifact_id,
                        record_count=len(locations),
                        source_locator={"depth": depth, "document_kind": document_kind},
                    )
                captured_sitemaps += 1
                if document_kind == "index":
                    for child_uri in locations:
                        if len(visited) + len(sitemap_queue) >= config["max_sitemaps"]:
                            sitemap_limit_reached = True
                            break
                        if host_is_allowed(child_uri, allowed_domains):
                            sitemap_queue.append((child_uri, depth + 1, artifact_id))
                        else:
                            self.repository.record_observation(
                                tenant_id=source.tenant_id, case_id=source.case_id,
                                input_id=source.input_id, source_kind="sitemap_reference",
                                requested_uri=child_uri, final_uri=None, outcome="blocked",
                                failure_code="DOMAIN_NOT_ALLOWED",
                                observation={"parent_sitemap": sitemap_uri},
                            )
                            failed_resources += 1
                            blocked_resources += 1
                else:
                    for page_uri in locations:
                        if len(discovered_pages) >= config["max_pages"]:
                            page_limit_reached = True
                            break
                        discovered_pages.append((page_uri, artifact_id))
            except SitemapParseError as exc:
                self.repository.record_observation(
                    tenant_id=source.tenant_id, case_id=source.case_id,
                    input_id=source.input_id, source_kind="sitemap_document",
                    requested_uri=sitemap_uri, final_uri=None, outcome="unsupported",
                    failure_code="SITEMAP_PARSE_ERROR",
                    observation={"detail": str(exc)},
                )
                failed_resources += 1
                unsupported_resources += 1
            except AcquisitionError as exc:
                self._observe_failure(
                    tenant_id=source.tenant_id, case_id=source.case_id,
                    input_id=source.input_id, source_kind="sitemap_document",
                    requested_uri=sitemap_uri, code=exc.code, detail=str(exc),
                    retryable=exc.retryable, http_status=exc.status_code,
                    byte_count=exc.byte_count,
                )
                if exc.retryable and captured_sitemaps == 0:
                    raise
                failed_resources += 1
                if exc.code in {
                    "ROBOTS_DENIED", "UNSAFE_DESTINATION", "UNSAFE_REDIRECT", "HOST_REQUEST_LIMIT_REACHED",
                    "UNSAFE_PORT", "DOMAIN_NOT_ALLOWED", "NO_ALLOWED_SITEMAP",
                    "SOURCE_BLOCKED",
                }:
                    blocked_resources += 1

        if sitemap_queue:
            sitemap_limit_reached = True
        if sitemap_limit_reached:
            self.repository.record_observation(
                tenant_id=source.tenant_id, case_id=source.case_id,
                input_id=source.input_id, source_kind="sitemap_limit",
                requested_uri=source_uri, final_uri=None, outcome="partial",
                failure_code="SITEMAP_LIMIT_REACHED",
                observation={
                    "configured_limit": config["max_sitemaps"],
                    "processed": processed_sitemaps,
                },
            )
            failed_resources += 1
        if page_limit_reached:
            self.repository.record_observation(
                tenant_id=source.tenant_id, case_id=source.case_id,
                input_id=source.input_id, source_kind="page_limit",
                requested_uri=source_uri, final_uri=None, outcome="partial",
                failure_code="PAGE_LIMIT_REACHED",
                record_count=len(discovered_pages),
                observation={
                    "configured_limit": config["max_pages"],
                    "discovered_within_limit": len(discovered_pages),
                },
            )
            failed_resources += 1

        unique_pages: list[tuple[str, str | None]] = []
        seen_pages: set[str] = set()
        for page_uri, parent_id in discovered_pages:
            if page_uri not in seen_pages:
                seen_pages.add(page_uri)
                unique_pages.append((page_uri, parent_id))

        for page_index, (page_uri, parent_id) in enumerate(unique_pages):
            context.check_cancelled()
            previous_outcome = completed_pages.get(page_uri)
            if previous_outcome is not None:
                if previous_outcome == "acquired":
                    successful_pages += 1
                else:
                    empty_resources += 1
                progress = min(
                    990,
                    int(100 + 890 * (page_index + 1) / max(1, len(unique_pages))),
                )
                context.update_progress(progress)
                continue
            if not host_is_allowed(page_uri, allowed_domains):
                self.repository.record_observation(
                    tenant_id=source.tenant_id, case_id=source.case_id,
                    input_id=source.input_id, source_kind="discovered_page",
                    requested_uri=page_uri, final_uri=None, outcome="blocked",
                    failure_code="DOMAIN_NOT_ALLOWED",
                    observation={"reason": "Page host is outside allowed_domains"},
                )
                failed_resources += 1
                blocked_resources += 1
                continue
            if config["respect_robots"]:
                try:
                    allowed = self._robots_allows(
                        source=source, uri=page_uri, cache=robots_cache,
                        allowed_domains=allowed_domains, request_hook=request_hook,
                    )
                except AcquisitionError as exc:
                    failed_resources += 1
                    if exc.code in {
                        "ROBOTS_DENIED", "UNSAFE_DESTINATION", "UNSAFE_REDIRECT", "HOST_REQUEST_LIMIT_REACHED",
                        "UNSAFE_PORT", "DOMAIN_NOT_ALLOWED", "NO_ALLOWED_SITEMAP",
                        "SOURCE_BLOCKED",
                    }:
                        blocked_resources += 1
                    continue
                if not allowed:
                    self.repository.record_observation(
                        tenant_id=source.tenant_id, case_id=source.case_id,
                        input_id=source.input_id, source_kind="discovered_page",
                        requested_uri=page_uri, final_uri=None, outcome="blocked",
                        failure_code="ROBOTS_DISALLOWED",
                        observation={"reason": "robots.txt disallows this page"},
                    )
                    failed_resources += 1
                    blocked_resources += 1
                    continue
            try:
                resource = self._fetch(
                    page_uri, allowed_domains=allowed_domains,
                    max_bytes=config["max_resource_bytes"], request_hook=request_hook,
                )
                self._check_http_status(resource)
                self._capture(
                    source=source, resource=resource, source_kind="discovered_page",
                    parent_artifact_id=parent_id,
                    source_locator={
                        "discovery_method": "sitemap",
                        "discovered_from_artifact_id": parent_id,
                    },
                )
                if resource.body:
                    successful_pages += 1
                else:
                    empty_resources += 1
            except AcquisitionError as exc:
                self._observe_failure(
                    tenant_id=source.tenant_id, case_id=source.case_id,
                    input_id=source.input_id, source_kind="discovered_page",
                    requested_uri=page_uri, code=exc.code, detail=str(exc),
                    retryable=exc.retryable, http_status=exc.status_code,
                    byte_count=exc.byte_count,
                )
                failed_resources += 1
                if exc.code in {
                    "ROBOTS_DENIED", "UNSAFE_DESTINATION", "UNSAFE_REDIRECT", "HOST_REQUEST_LIMIT_REACHED",
                    "UNSAFE_PORT", "DOMAIN_NOT_ALLOWED", "NO_ALLOWED_SITEMAP",
                    "SOURCE_BLOCKED",
                }:
                    blocked_resources += 1

            progress = min(
                990,
                int(100 + 890 * (page_index + 1) / max(1, len(unique_pages))),
            )
            context.update_progress(progress)

        if successful_pages:
            return InputState.PARTIAL.value if failed_resources else InputState.ACQUIRED.value
        if empty_resources or captured_sitemaps:
            return InputState.PARTIAL.value if failed_resources else InputState.EMPTY.value
        if failed_resources:
            if unsupported_resources == failed_resources:
                return InputState.UNSUPPORTED.value
            if blocked_resources == failed_resources:
                return InputState.BLOCKED.value
            return InputState.FAILED.value
        return InputState.EMPTY.value

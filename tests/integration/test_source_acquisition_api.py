from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select

from cee.acquisition.http import FetchedResource
from cee.acquisition.service import SourceAdapterRegistry
from cee.acquisition.repository import SourceRepository
from cee.api import RequestContext, create_app
from cee.jobs.repository import JobCancellationRequested, PipelineJobRepository
from cee.jobs.worker import JobHandlerRegistry, JobWorker
from cee.runtime.contracts import JobStage
from cee.persistence.database import build_engine, build_session_factory
from cee.persistence.models import (
    ArtifactRow,
    CaseInputRow,
    InputArtifactRow,
    SourceObservationRow,
    TenantRow,
)
from cee.storage import LocalFilesystemArtifactStorage


DATABASE_URL = os.environ.get("CEE_DATABASE_URL")
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc)


class FakeFetcher:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def fetch(self, uri, *, max_bytes=None, allowed_domains=None, request_hook=None):
        if request_hook is not None:
            request_hook(uri)
        self.calls.append((uri, max_bytes, tuple(allowed_domains or ())))
        if uri not in self.responses:
            raise AssertionError(f"unexpected fetch: {uri}")
        result = self.responses[uri]
        if len(result.body) > max_bytes:
            raise AssertionError("test response exceeds configured byte limit")
        if allowed_domains:
            from urllib.parse import urlsplit
            host = (urlsplit(uri).hostname or "").lower()
            if not any(host == d or host.endswith("." + d) for d in allowed_domains):
                raise AssertionError(f"host not allowed in test stub: {host}")
        return result


class ScopedJobRepository:
    """Constrain the worker under test to its own tenant/case queue slice."""

    def __init__(self, repository, *, tenant_id, case_id):
        self.repository = repository
        self.tenant_id = tenant_id
        self.case_id = case_id

    def claim_next(self, *, worker_id, lease_seconds=60):
        return self.repository.claim_next(
            worker_id=worker_id,
            lease_seconds=lease_seconds,
            tenant_id=self.tenant_id,
            case_id=self.case_id,
        )

    def __getattr__(self, name):
        return getattr(self.repository, name)


class FakeJobContext:
    def __init__(self, job, *, cancel_on_check=False):
        self.job = job
        self.progress = 0
        self.cancel_checks = 0
        self.cancel_on_check = cancel_on_check

    def check_cancelled(self):
        self.cancel_checks += 1
        if self.cancel_on_check:
            raise JobCancellationRequested("test cancellation requested")

    def update_progress(self, value):
        self.progress = value


@unittest.skipUnless(DATABASE_URL, "CEE_DATABASE_URL is required for source integration tests")
class SourceAcquisitionApiIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = build_engine(DATABASE_URL)
        cls.session_factory = build_session_factory(cls.engine)

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def setUp(self):
        self.tenant_id = f"tenant-{uuid4().hex}"
        self.actor_id = f"source-test-{uuid4().hex}"
        with self.session_factory() as session, session.begin():
            session.add(TenantRow(
                tenant_id=self.tenant_id,
                name="CEE source integration tenant",
                created_at=NOW,
            ))
        self.temp_root = tempfile.TemporaryDirectory(prefix="cee-source-storage-")
        self.storage = LocalFilesystemArtifactStorage(self.temp_root.name)
        self.app = create_app(
            session_factory=self.session_factory,
            storage=self.storage,
            context_provider=lambda: RequestContext(
                tenant_id=self.tenant_id,
                actor_id=self.actor_id,
            ),
        )
        self.client = TestClient(self.app)

    def tearDown(self):
        self.client.close()
        self.temp_root.cleanup()

    def create_case(self):
        response = self.client.post(
            "/cases",
            json={
                "title": "Source acquisition integration",
                "profile_id": "research.claim_source_review",
                "profile_version": "0.1",
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["case_id"]

    @staticmethod
    def resource(uri, body, *, content_type="text/html", status=200, headers=None):
        return FetchedResource(
            requested_url=uri,
            final_url=uri,
            status_code=status,
            headers={"content-type": content_type, **(headers or {})},
            body=body,
            redirects=(),
        )

    def process_registered_input(self, case_id, registration, *, expect_failure=False):
        job_repository = self.app.state.job_repository
        job = job_repository.get_job(
            tenant_id=self.tenant_id,
            case_id=case_id,
            job_id=registration["job_id"],
        )
        self.assertIsNotNone(job)
        context = FakeJobContext(job)
        if expect_failure:
            with self.assertRaises(Exception):
                self.app.state.source_acquisition_service.handle_job(
                    context, {"input_id": registration["input_id"]}
                )
            self.assertEqual(context.progress, 0)
        else:
            self.app.state.source_acquisition_service.handle_job(
                context, {"input_id": registration["input_id"]}
            )
            self.assertEqual(context.progress, 990)
        self.assertGreater(context.cancel_checks, 0)

    def test_runtime_source_adapter_registry_is_discoverable_and_accepts_opaque_ids(self):
        registry = SourceAdapterRegistry()
        registry.register(
            "external-feed",
            lambda source, context, options: "acquired",
        )
        app = create_app(
            session_factory=self.session_factory,
            storage=self.storage,
            context_provider=lambda: RequestContext(
                tenant_id=self.tenant_id,
                actor_id=self.actor_id,
            ),
            source_adapter_registry=registry,
            source_adapter_modules=(),
        )
        with TestClient(app) as client:
            adapters = client.get("/source-adapters")
            self.assertEqual(adapters.status_code, 200, adapters.text)
            self.assertEqual(
                adapters.json(),
                ["external-feed", "sitemap", "url"],
            )
            case_response = client.post(
                "/cases",
                json={
                    "title": "External source adapter",
                    "profile_id": "research.claim_source_review",
                    "profile_version": "0.1",
                },
            )
            self.assertEqual(case_response.status_code, 201, case_response.text)
            case_id = case_response.json()["case_id"]
            registered = client.post(
                f"/cases/{case_id}/sources",
                json={
                    "source_type": "external-feed",
                    "source_uri": "feed://provider.example/accounts/42",
                    "options": {"cursor": "opaque-token"},
                },
            )
            self.assertEqual(registered.status_code, 202, registered.text)
            self.assertEqual(
                registered.json()["source_uri"],
                "feed://provider.example/accounts/42",
            )

    def test_registration_is_atomic_idempotent_and_tenant_scoped(self):
        case_id = self.create_case()
        payload = {
            "source_type": "url",
            "source_uri": "https://example.test/report",
            "options": {"allowed_domains": ["example.test"], "max_resource_bytes": 4096},
            "idempotency_key": "source-once",
        }
        first = self.client.post(f"/cases/{case_id}/sources", json=payload)
        self.assertEqual(first.status_code, 202, first.text)
        first_result = first.json()
        self.assertEqual(first_result["state"], "queued")
        self.assertEqual(first_result["job_state"], "queued")
        self.assertEqual(first_result["job"]["stage"], "acquisition")
        self.assertFalse(first_result["idempotent_replay"])

        # A newer acquisition job for another input in the same case must not
        # be mistaken for this input's idempotent-registration job.
        self.app.state.job_repository.create_job(
            tenant_id=self.tenant_id,
            case_id=case_id,
            stage=JobStage.ACQUISITION,
            payload={"input_id": "unrelated-input"},
            now=datetime.now(timezone.utc) + timedelta(days=1),
        )

        replay = self.client.post(f"/cases/{case_id}/sources", json=payload)
        self.assertEqual(replay.status_code, 202, replay.text)
        replay_result = replay.json()
        self.assertTrue(replay_result["idempotent_replay"])
        self.assertEqual(replay_result["input_id"], first_result["input_id"])
        self.assertEqual(replay_result["job_id"], first_result["job_id"])

        changed = dict(payload, source_uri="https://example.test/changed")
        conflict = self.client.post(f"/cases/{case_id}/sources", json=changed)
        self.assertEqual(conflict.status_code, 409, conflict.text)

        changed_retry_policy = dict(payload, max_attempts=4)
        retry_conflict = self.client.post(
            f"/cases/{case_id}/sources", json=changed_retry_policy
        )
        self.assertEqual(retry_conflict.status_code, 409, retry_conflict.text)

        over_ceiling = dict(payload, max_attempts=11, idempotency_key="new-ceiling-key")
        ceiling_response = self.client.post(
            f"/cases/{case_id}/sources", json=over_ceiling
        )
        self.assertEqual(ceiling_response.status_code, 422, ceiling_response.text)

        listed = self.client.get(f"/cases/{case_id}/inputs")
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(len(listed.json()), 1)
        self.assertEqual(listed.json()[0]["source_uri"], payload["source_uri"])

        with self.session_factory() as session:
            input_rows = session.execute(
                select(CaseInputRow).where(
                    CaseInputRow.tenant_id == self.tenant_id,
                    CaseInputRow.case_id == case_id,
                )
            ).scalars().all()
        self.assertEqual(len(input_rows), 1)
        expected_options = dict(payload["options"])
        expected_options["max_requests_per_host"] = (
            self.app.state.source_acquisition_service.default_max_requests_per_host
        )
        self.assertEqual(input_rows[0].source_options_json, expected_options)

        foreign_tenant = f"tenant-{uuid4().hex}"
        with self.session_factory() as session, session.begin():
            session.add(TenantRow(
                tenant_id=foreign_tenant, name="Foreign tenant", created_at=NOW
            ))
        foreign_app = create_app(
            session_factory=self.session_factory,
            storage=self.storage,
            context_provider=lambda: RequestContext(
                tenant_id=foreign_tenant, actor_id="foreign-source-reader"
            ),
        )
        with TestClient(foreign_app) as foreign_client:
            denied = foreign_client.get(
                f"/cases/{case_id}/inputs/{first_result['input_id']}/observations"
            )
            self.assertEqual(denied.status_code, 404)

    def test_direct_url_acquisition_preserves_original_and_does_not_fetch_robots(self):
        case_id = self.create_case()
        uri = "https://example.test/report"
        body = b"<html><title>Evidence</title><p>Original bytes</p></html>"
        registered = self.client.post(
            f"/cases/{case_id}/sources",
            json={
                "source_type": "url",
                "source_uri": uri,
                "options": {"max_resource_bytes": 4096},
            },
        )
        self.assertEqual(registered.status_code, 202, registered.text)
        registration = registered.json()

        fetcher = FakeFetcher({
            uri: self.resource(uri, body, content_type="text/html; charset=utf-8")
        })
        self.app.state.source_acquisition_service.fetcher = fetcher
        self.process_registered_input(case_id, registration)

        self.assertEqual([call[0] for call in fetcher.calls], [uri])
        details = self.client.get(
            f"/cases/{case_id}/inputs/{registration['input_id']}"
        )
        self.assertEqual(details.status_code, 200, details.text)
        self.assertEqual(details.json()["state"], "acquired")
        artifact_id = details.json()["artifact_id"]
        self.assertIsNotNone(artifact_id)

        downloaded = self.client.get(
            f"/cases/{case_id}/artifacts/{artifact_id}/content"
        )
        self.assertEqual(downloaded.status_code, 200, downloaded.text)
        self.assertEqual(downloaded.content, body)

        observations = self.client.get(
            f"/cases/{case_id}/inputs/{registration['input_id']}/observations"
        )
        self.assertEqual(observations.status_code, 200, observations.text)
        request_rows = [
            item for item in observations.json()
            if item["source_kind"] == "http_request"
        ]
        capture_rows = [
            item for item in observations.json()
            if item["source_kind"] == "direct_url"
        ]
        self.assertEqual(len(request_rows), 1)
        self.assertEqual(request_rows[0]["outcome"], "requested")
        self.assertEqual(len(capture_rows), 1)
        self.assertEqual(capture_rows[0]["outcome"], "acquired")
        self.assertEqual(capture_rows[0]["byte_count"], len(body))
        self.assertIsNone(capture_rows[0]["extracted_char_count"])
        self.assertEqual(capture_rows[0]["details"]["artifact_id"], artifact_id)

    def test_sitemap_domain_root_discovers_pages_and_persists_parent_lineage(self):
        case_id = self.create_case()
        root = "https://example.test/"
        robots_uri = "https://example.test/robots.txt"
        sitemap_uri = "https://example.test/sitemap-index.xml"
        child_sitemap_uri = "https://example.test/sitemap-2026.xml"
        page_a = "https://example.test/a.html"
        page_b = "https://example.test/b.html"
        sitemap_index_body = (
            b'<?xml version="1.0"?>'
            b'<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            b"<sitemap><loc>https://example.test/sitemap-2026.xml</loc></sitemap>"
            b"</sitemapindex>"
        )
        child_sitemap_body = (
            b'<?xml version="1.0"?>'
            b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            b"<url><loc>https://example.test/a.html</loc></url>"
            b"<url><loc>https://example.test/b.html</loc></url>"
            b"</urlset>"
        )
        registered = self.client.post(
            f"/cases/{case_id}/sources",
            json={
                "source_type": "sitemap",
                "source_uri": root,
                "options": {
                    "max_pages": 10,
                    "max_sitemaps": 5,
                    "max_depth": 2,
                    "respect_robots": True,
                },
            },
        )
        self.assertEqual(registered.status_code, 202, registered.text)
        registration = registered.json()

        fetcher = FakeFetcher({
            robots_uri: self.resource(
                robots_uri,
                b"User-agent: *\nAllow: /\nSitemap: https://example.test/sitemap-index.xml\n",
                content_type="text/plain",
            ),
            sitemap_uri: self.resource(sitemap_uri, sitemap_index_body, content_type="application/xml"),
            child_sitemap_uri: self.resource(child_sitemap_uri, child_sitemap_body, content_type="application/xml"),
            page_a: self.resource(page_a, b"<html>Page A</html>"),
            page_b: self.resource(page_b, b"<html>Page B</html>"),
        })
        self.app.state.source_acquisition_service.fetcher = fetcher
        self.process_registered_input(case_id, registration)

        self.assertEqual(
            [call[0] for call in fetcher.calls],
            [robots_uri, sitemap_uri, child_sitemap_uri, page_a, page_b],
        )
        details = self.client.get(
            f"/cases/{case_id}/inputs/{registration['input_id']}"
        )
        self.assertEqual(details.status_code, 200, details.text)
        self.assertEqual(details.json()["state"], "acquired")

        observations = self.client.get(
            f"/cases/{case_id}/inputs/{registration['input_id']}/observations"
        )
        self.assertEqual(observations.status_code, 200, observations.text)
        rows = observations.json()
        input_list = self.client.get(f"/cases/{case_id}/inputs")
        self.assertEqual(input_list.status_code, 200, input_list.text)
        self.assertEqual(len(input_list.json()), 1)
        self.assertEqual(input_list.json()[0]["input_id"], registration["input_id"])
        self.assertEqual(input_list.json()[0]["source_uri"], root)
        self.assertEqual(
            sorted(item["source_kind"] for item in rows),
            [
                "discovered_page", "discovered_page", "http_request",
                "http_request", "http_request", "http_request", "http_request",
                "robots", "sitemap_document", "sitemap_document",
            ],
        )
        self.assertTrue(all(
            item["outcome"] == "requested"
            for item in rows if item["source_kind"] == "http_request"
        ))
        self.assertTrue(all(
            item["outcome"] == "acquired"
            for item in rows if item["source_kind"] != "http_request"
        ))
        robots_observation = next(item for item in rows if item["source_kind"] == "robots")
        self.assertEqual(robots_observation["byte_count"], len(
            b"User-agent: *\nAllow: /\nSitemap: https://example.test/sitemap-index.xml\n"
        ))
        self.assertIsNone(robots_observation["extracted_char_count"])
        sitemap_observations = [
            item for item in rows if item["source_kind"] == "sitemap_document"
        ]
        self.assertEqual(len(sitemap_observations), 2)
        root_sitemap_id = next(
            item["details"]["artifact_id"]
            for item in sitemap_observations
            if item["requested_uri"] == sitemap_uri
        )
        child_sitemap_id = next(
            item["details"]["artifact_id"]
            for item in sitemap_observations
            if item["requested_uri"] == child_sitemap_uri
        )

        with self.session_factory() as session:
            artifacts = session.execute(
                select(ArtifactRow).where(
                    ArtifactRow.tenant_id == self.tenant_id,
                    ArtifactRow.case_id == case_id,
                )
            ).scalars().all()
            input_links = session.execute(
                select(InputArtifactRow).where(
                    InputArtifactRow.tenant_id == self.tenant_id,
                    InputArtifactRow.case_id == case_id,
                )
            ).scalars().all()
        self.assertEqual(len(artifacts), 4)
        by_id = {item.artifact_id: item for item in artifacts}
        self.assertIsNone(by_id[root_sitemap_id].parent_artifact_id)
        self.assertEqual(by_id[child_sitemap_id].parent_artifact_id, root_sitemap_id)
        page_artifacts = [
            item for item in artifacts
            if item.artifact_id not in {root_sitemap_id, child_sitemap_id}
        ]
        self.assertEqual(len(page_artifacts), 2)
        self.assertTrue(all(item.parent_artifact_id == child_sitemap_id for item in page_artifacts))
        self.assertEqual(len(input_links), 4)

    def test_robots_redirect_policy_is_applied_to_initial_authority(self):
        case_id = self.create_case()
        root = "https://example.test/"
        robots_uri = "https://example.test/robots.txt"
        redirected_robots_uri = "https://policy.example.net/robots/example.txt"
        sitemap_uri = "https://example.test/sitemap.xml"
        public_page = "https://example.test/public.html"
        private_page = "https://example.test/private/record.html"
        robots_body = (
            b"User-agent: *\\n"
            b"Disallow: /private\\n"
            b"Sitemap: https://example.test/sitemap.xml\\n"
        )
        sitemap_body = (
            b'<?xml version="1.0"?>'
            b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            b"<url><loc>https://example.test/public.html</loc></url>"
            b"<url><loc>https://example.test/private/record.html</loc></url>"
            b"</urlset>"
        )
        registered = self.client.post(
            f"/cases/{case_id}/sources",
            json={
                "source_type": "sitemap",
                "source_uri": root,
                "options": {
                    "allowed_domains": ["example.test", "policy.example.net"],
                    "max_pages": 10,
                    "respect_robots": True,
                },
            },
        )
        self.assertEqual(registered.status_code, 202, registered.text)
        registration = registered.json()

        redirected_robots = FetchedResource(
            requested_url=robots_uri,
            final_url=redirected_robots_uri,
            status_code=200,
            headers={"content-type": "text/plain"},
            body=robots_body,
            redirects=(robots_uri,),
        )

        class RedirectingRobotsFetcher(FakeFetcher):
            def fetch(self, uri, *, max_bytes=None, allowed_domains=None, request_hook=None):
                if uri == robots_uri:
                    # Model both outbound requests performed by SafeHTTPFetcher:
                    # the original robots URL and the allowlisted redirect target.
                    for hop in (robots_uri, redirected_robots_uri):
                        if request_hook is not None:
                            request_hook(hop)
                        self.calls.append(
                            (hop, max_bytes, tuple(allowed_domains or ()))
                        )
                    return redirected_robots
                return super().fetch(
                    uri,
                    max_bytes=max_bytes,
                    allowed_domains=allowed_domains,
                    request_hook=request_hook,
                )

        fetcher = RedirectingRobotsFetcher({
            sitemap_uri: self.resource(
                sitemap_uri, sitemap_body, content_type="application/xml"
            ),
            public_page: self.resource(public_page, b"<html>Public</html>"),
        })
        self.app.state.source_acquisition_service.fetcher = fetcher
        self.process_registered_input(case_id, registration)

        self.assertEqual(
            [call[0] for call in fetcher.calls],
            [robots_uri, redirected_robots_uri, sitemap_uri, public_page],
        )
        observations = self.client.get(
            f"/cases/{case_id}/inputs/{registration['input_id']}/observations"
        ).json()
        robots_observation = next(
            item for item in observations if item["source_kind"] == "robots"
        )
        self.assertEqual(robots_observation["requested_uri"], robots_uri)
        self.assertEqual(robots_observation["final_uri"], redirected_robots_uri)
        self.assertEqual(robots_observation["details"]["redirects"], [robots_uri])

        blocked_page = next(
            item for item in observations
            if item["source_kind"] == "discovered_page"
            and item["requested_uri"] == private_page
        )
        self.assertEqual(blocked_page["outcome"], "blocked")
        self.assertEqual(blocked_page["failure_code"], "ROBOTS_DISALLOWED")
        self.assertFalse(any(call[0] == private_page for call in fetcher.calls))

        captured_page = next(
            item for item in observations
            if item["source_kind"] == "discovered_page"
            and item["requested_uri"] == public_page
        )
        self.assertEqual(captured_page["outcome"], "acquired")

    def test_sitemap_enforces_and_persists_per_host_request_limit(self):
        case_id = self.create_case()
        root = "https://example.test/"
        robots_uri = "https://example.test/robots.txt"
        sitemap_uri = "https://example.test/sitemap.xml"
        page_a = "https://example.test/a.html"
        page_b = "https://example.test/b.html"
        sitemap_body = (
            b'<?xml version="1.0"?>'
            b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            b"<url><loc>https://example.test/a.html</loc></url>"
            b"<url><loc>https://example.test/b.html</loc></url>"
            b"</urlset>"
        )
        registered = self.client.post(
            f"/cases/{case_id}/sources",
            json={
                "source_type": "sitemap",
                "source_uri": root,
                "options": {
                    "max_pages": 10,
                    "max_sitemaps": 5,
                    "max_requests_per_host": 3,
                },
            },
        )
        self.assertEqual(registered.status_code, 202, registered.text)
        registration = registered.json()
        fetcher = FakeFetcher({
            robots_uri: self.resource(
                robots_uri,
                b"User-agent: *\nAllow: /\nSitemap: https://example.test/sitemap.xml\n",
                content_type="text/plain",
            ),
            sitemap_uri: self.resource(sitemap_uri, sitemap_body, content_type="application/xml"),
            page_a: self.resource(page_a, b"<html>Page A</html>"),
            page_b: self.resource(page_b, b"<html>Page B</html>"),
        })
        self.app.state.source_acquisition_service.fetcher = fetcher
        self.process_registered_input(case_id, registration)

        self.assertEqual(
            [call[0] for call in fetcher.calls],
            [robots_uri, sitemap_uri, page_a],
        )
        source_row = self.app.state.source_repository.get_input(
            tenant_id=self.tenant_id,
            case_id=case_id,
            input_id=registration["input_id"],
        )
        self.assertEqual(
            source_row.source_options_json["max_requests_per_host"], 3
        )
        details = self.client.get(
            f"/cases/{case_id}/inputs/{registration['input_id']}"
        )
        self.assertEqual(details.json()["state"], "partial")
        observations = self.client.get(
            f"/cases/{case_id}/inputs/{registration['input_id']}/observations"
        ).json()
        self.assertTrue(any(
            item["failure_code"] == "HOST_REQUEST_LIMIT_REACHED"
            and item["outcome"] == "blocked"
            for item in observations
        ))

    def test_per_host_request_budget_survives_worker_retry(self):
        case_id = self.create_case()
        uri = "https://example.test/request-budget-retry"
        registration_response = self.client.post(
            f"/cases/{case_id}/sources",
            json={
                "source_type": "url",
                "source_uri": uri,
                "options": {"max_requests_per_host": 1},
                "max_attempts": 2,
            },
        )
        self.assertEqual(registration_response.status_code, 202, registration_response.text)
        registration = registration_response.json()

        class AlwaysUnavailableFetcher:
            def __init__(self):
                self.calls = []

            def fetch(self, requested_uri, *, max_bytes=None, allowed_domains=None, request_hook=None):
                if request_hook is not None:
                    request_hook(requested_uri)
                self.calls.append(requested_uri)
                return SourceAcquisitionApiIntegrationTests.resource(
                    requested_uri, b"temporarily unavailable", status=503
                )

        fetcher = AlwaysUnavailableFetcher()
        self.app.state.source_acquisition_service.fetcher = fetcher
        handlers = JobHandlerRegistry()
        handlers.register(
            JobStage.ACQUISITION,
            self.app.state.source_acquisition_service.handle_job,
        )
        worker = JobWorker(
            ScopedJobRepository(
                self.app.state.job_repository,
                tenant_id=self.tenant_id,
                case_id=case_id,
            ),
            handlers,
            worker_id=f"budget-worker-{uuid4().hex[:8]}",
            lease_seconds=30,
            retry_delay_seconds=0,
            heartbeat_interval_seconds=5,
        )

        self.assertTrue(worker.run_once())
        first_job = self.app.state.job_repository.get_job(
            tenant_id=self.tenant_id,
            case_id=case_id,
            job_id=registration["job_id"],
        )
        self.assertEqual(first_job.state, "queued")
        self.assertEqual(fetcher.calls, [uri])

        self.assertTrue(worker.run_once())
        terminal_job = self.app.state.job_repository.get_job(
            tenant_id=self.tenant_id,
            case_id=case_id,
            job_id=registration["job_id"],
        )
        # The generic durable worker uses FAILED for permanent handler errors;
        # the source input retains the more specific BLOCKED acquisition state.
        self.assertEqual(terminal_job.state, "failed")
        self.assertEqual(terminal_job.last_error_code, "HOST_REQUEST_LIMIT_REACHED")
        self.assertEqual(terminal_job.attempt, 2)
        self.assertEqual(fetcher.calls, [uri])

        input_details = self.client.get(
            f"/cases/{case_id}/inputs/{registration['input_id']}"
        )
        self.assertEqual(input_details.json()["state"], "blocked")
        observations = self.client.get(
            f"/cases/{case_id}/inputs/{registration['input_id']}/observations"
        ).json()
        requests = [
            item for item in observations
            if item["source_kind"] == "http_request"
        ]
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0]["outcome"], "requested")
        self.assertTrue(any(
            item["failure_code"] == "HOST_REQUEST_LIMIT_REACHED"
            and item["outcome"] == "blocked"
            for item in observations
        ))

    def test_sitemap_retry_resumes_without_refetching_completed_pages(self):
        case_id = self.create_case()
        root = "https://example.test/"
        robots_uri = "https://example.test/robots.txt"
        sitemap_uri = "https://example.test/sitemap.xml"
        page_a = "https://example.test/a.html"
        page_b = "https://example.test/b.html"
        sitemap_body = (
            b'<?xml version="1.0"?>'
            b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            b"<url><loc>https://example.test/a.html</loc></url>"
            b"<url><loc>https://example.test/b.html</loc></url>"
            b"</urlset>"
        )
        registered = self.client.post(
            f"/cases/{case_id}/sources",
            json={
                "source_type": "sitemap",
                "source_uri": root,
                "max_attempts": 2,
            },
        )
        self.assertEqual(registered.status_code, 202, registered.text)
        registration = registered.json()

        class FailOnceFetcher(FakeFetcher):
            def __init__(self, responses):
                super().__init__(responses)
                self.fail_page_b_once = True

            def fetch(self, uri, *, max_bytes=None, allowed_domains=None, request_hook=None):
                if uri == page_b and self.fail_page_b_once:
                    if request_hook is not None:
                        request_hook(uri)
                    self.calls.append((uri, max_bytes, tuple(allowed_domains or ())))
                    self.fail_page_b_once = False
                    raise RuntimeError("simulated worker interruption after page A")
                return super().fetch(
                    uri, max_bytes=max_bytes, allowed_domains=allowed_domains,
                    request_hook=request_hook,
                )

        fetcher = FailOnceFetcher({
            robots_uri: self.resource(
                robots_uri,
                b"User-agent: *\nAllow: /\nSitemap: https://example.test/sitemap.xml\n",
                content_type="text/plain",
            ),
            sitemap_uri: self.resource(sitemap_uri, sitemap_body, content_type="application/xml"),
            page_a: self.resource(page_a, b"<html>Page A</html>"),
            page_b: self.resource(page_b, b"<html>Page B</html>"),
        })
        self.app.state.source_acquisition_service.fetcher = fetcher
        handlers = JobHandlerRegistry()
        handlers.register(
            JobStage.ACQUISITION,
            self.app.state.source_acquisition_service.handle_job,
        )
        worker = JobWorker(
            ScopedJobRepository(
                self.app.state.job_repository,
                tenant_id=self.tenant_id,
                case_id=case_id,
            ),
            handlers,
            worker_id=f"resume-worker-{uuid4().hex[:8]}",
            lease_seconds=30,
            retry_delay_seconds=0,
            heartbeat_interval_seconds=5,
        )

        self.assertTrue(worker.run_once())
        queued_job = self.app.state.job_repository.get_job(
            tenant_id=self.tenant_id,
            case_id=case_id,
            job_id=registration["job_id"],
        )
        self.assertEqual(
            queued_job.state, "queued",
            f"last_error_code={queued_job.last_error_code}; last_error_detail={queued_job.last_error_detail}",
        )

        self.assertTrue(worker.run_once())
        completed_job = self.app.state.job_repository.get_job(
            tenant_id=self.tenant_id,
            case_id=case_id,
            job_id=registration["job_id"],
        )
        self.assertEqual(completed_job.state, "succeeded")
        self.assertEqual(completed_job.attempt, 2)
        self.assertEqual(sum(call[0] == page_a for call in fetcher.calls), 1)
        self.assertEqual(sum(call[0] == page_b for call in fetcher.calls), 2)
        self.assertEqual(sum(call[0] == sitemap_uri for call in fetcher.calls), 1)
        details = self.client.get(
            f"/cases/{case_id}/inputs/{registration['input_id']}"
        )
        self.assertEqual(details.json()["state"], "acquired")
        observations = self.client.get(
            f"/cases/{case_id}/inputs/{registration['input_id']}/observations"
        ).json()
        page_a_observations = [
            item for item in observations
            if item["source_kind"] == "discovered_page"
            and item["requested_uri"] == page_a
            and item["outcome"] == "acquired"
        ]
        self.assertEqual(len(page_a_observations), 1)

    def test_domain_root_does_not_guess_a_sitemap_location(self):
        case_id = self.create_case()
        root = "https://example.test/"
        robots_uri = "https://example.test/robots.txt"
        registered = self.client.post(
            f"/cases/{case_id}/sources",
            json={"source_type": "sitemap", "source_uri": root},
        )
        self.assertEqual(registered.status_code, 202, registered.text)

        fetcher = FakeFetcher({
            robots_uri: self.resource(
                robots_uri,
                b"User-agent: *\nAllow: /\n",
                content_type="text/plain",
            )
        })
        self.app.state.source_acquisition_service.fetcher = fetcher
        self.process_registered_input(case_id, registered.json())

        self.assertEqual([call[0] for call in fetcher.calls], [robots_uri])
        details = self.client.get(
            f"/cases/{case_id}/inputs/{registered.json()['input_id']}"
        )
        self.assertEqual(details.status_code, 200, details.text)
        self.assertEqual(details.json()["state"], "empty")
        observations = self.client.get(
            f"/cases/{case_id}/inputs/{registered.json()['input_id']}/observations"
        )
        self.assertEqual(
            [item["source_kind"] for item in observations.json()],
            ["http_request", "robots", "sitemap_discovery"],
        )
        self.assertFalse(any(
            item["requested_uri"] == "https://example.test/sitemap.xml"
            for item in observations.json()
        ))

    def test_acquisition_cancellation_marks_the_source_input_cancelled(self):
        case_id = self.create_case()
        uri = "https://example.test/cancel-me"
        registered = self.client.post(
            f"/cases/{case_id}/sources",
            json={"source_type": "url", "source_uri": uri},
        )
        self.assertEqual(registered.status_code, 202, registered.text)
        registration = registered.json()
        job = self.app.state.job_repository.get_job(
            tenant_id=self.tenant_id,
            case_id=case_id,
            job_id=registration["job_id"],
        )
        fetcher = FakeFetcher({})
        self.app.state.source_acquisition_service.fetcher = fetcher
        context = FakeJobContext(job, cancel_on_check=True)

        with self.assertRaises(JobCancellationRequested):
            self.app.state.source_acquisition_service.handle_job(
                context, {"input_id": registration["input_id"]}
            )
        self.assertEqual(fetcher.calls, [])

        details = self.client.get(
            f"/cases/{case_id}/inputs/{registration['input_id']}"
        )
        self.assertEqual(details.status_code, 200, details.text)
        self.assertEqual(details.json()["state"], "cancelled")
        observations = self.client.get(
            f"/cases/{case_id}/inputs/{registration['input_id']}/observations"
        )
        self.assertEqual(observations.status_code, 200, observations.text)
        self.assertEqual(observations.json()[0]["outcome"], "cancelled")
        self.assertEqual(observations.json()[0]["failure_code"], "JOB_CANCELLED")

    def test_acquisition_executes_through_the_durable_job_worker(self):
        case_id = self.create_case()
        uri = "https://example.test/worker-execution"
        body = b"<html>worker executed source acquisition</html>"
        registered = self.client.post(
            f"/cases/{case_id}/sources",
            json={
                "source_type": "url",
                "source_uri": uri,
                "max_attempts": 2,
            },
        )
        self.assertEqual(registered.status_code, 202, registered.text)
        registration = registered.json()
        self.app.state.source_acquisition_service.fetcher = FakeFetcher({
            uri: self.resource(uri, body)
        })

        handlers = JobHandlerRegistry()
        handlers.register(
            JobStage.ACQUISITION,
            self.app.state.source_acquisition_service.handle_job,
        )
        worker = JobWorker(
            ScopedJobRepository(
                self.app.state.job_repository,
                tenant_id=self.tenant_id,
                case_id=case_id,
            ),
            handlers,
            worker_id=f"source-worker-{uuid4().hex[:8]}",
            lease_seconds=30,
            retry_delay_seconds=0,
            heartbeat_interval_seconds=5,
        )
        self.assertTrue(worker.run_once())

        job = self.app.state.job_repository.get_job(
            tenant_id=self.tenant_id,
            case_id=case_id,
            job_id=registration["job_id"],
        )
        self.assertEqual(
            job.state,
            "succeeded",
            f"last_error_code={job.last_error_code}; last_error_detail={job.last_error_detail}",
        )
        self.assertEqual(job.attempt, 1)
        details = self.client.get(
            f"/cases/{case_id}/inputs/{registration['input_id']}"
        )
        self.assertEqual(details.status_code, 200, details.text)
        self.assertEqual(details.json()["state"], "acquired")
        self.assertIsNotNone(details.json()["artifact_id"])

    def test_retryable_source_failure_retries_same_source_through_worker(self):
        case_id = self.create_case()
        uri = "https://example.test/retry-same-source"
        body = b"source becomes available on the retry"
        registration_response = self.client.post(
            f"/cases/{case_id}/sources",
            json={
                "source_type": "url",
                "source_uri": uri,
                "max_attempts": 2,
            },
        )
        self.assertEqual(registration_response.status_code, 202, registration_response.text)
        registration = registration_response.json()

        class RetryFetcher:
            def __init__(self):
                self.calls = []

            def fetch(self, requested_uri, *, max_bytes=None, allowed_domains=None, request_hook=None):
                if request_hook is not None:
                    request_hook(requested_uri)
                self.calls.append(requested_uri)
                if len(self.calls) == 1:
                    return SourceAcquisitionApiIntegrationTests.resource(
                        requested_uri, b"temporarily unavailable", status=503
                    )
                return SourceAcquisitionApiIntegrationTests.resource(
                    requested_uri, body
                )

        fetcher = RetryFetcher()
        self.app.state.source_acquisition_service.fetcher = fetcher
        handlers = JobHandlerRegistry()
        handlers.register(
            JobStage.ACQUISITION,
            self.app.state.source_acquisition_service.handle_job,
        )
        worker = JobWorker(
            ScopedJobRepository(
                self.app.state.job_repository,
                tenant_id=self.tenant_id,
                case_id=case_id,
            ),
            handlers,
            worker_id=f"retry-worker-{uuid4().hex[:8]}",
            lease_seconds=30,
            retry_delay_seconds=0,
            heartbeat_interval_seconds=5,
        )

        self.assertTrue(worker.run_once())
        queued_job = self.app.state.job_repository.get_job(
            tenant_id=self.tenant_id,
            case_id=case_id,
            job_id=registration["job_id"],
        )
        self.assertEqual(
            queued_job.state, "queued",
            f"last_error_code={queued_job.last_error_code}; last_error_detail={queued_job.last_error_detail}",
        )
        queued_input = self.client.get(
            f"/cases/{case_id}/inputs/{registration['input_id']}"
        ).json()
        self.assertEqual(queued_input["state"], "queued")

        self.assertTrue(worker.run_once())
        finished_job = self.app.state.job_repository.get_job(
            tenant_id=self.tenant_id,
            case_id=case_id,
            job_id=registration["job_id"],
        )
        self.assertEqual(finished_job.state, "succeeded")
        self.assertEqual(finished_job.attempt, 2)
        self.assertEqual(fetcher.calls, [uri, uri])
        finished_input = self.client.get(
            f"/cases/{case_id}/inputs/{registration['input_id']}"
        ).json()
        self.assertEqual(finished_input["state"], "acquired")
        observations = self.client.get(
            f"/cases/{case_id}/inputs/{registration['input_id']}/observations"
        ).json()
        source_outcomes = [
            item for item in observations
            if item["source_kind"] in {"source_request", "direct_url"}
        ]
        self.assertEqual(
            [item["outcome"] for item in source_outcomes],
            ["unavailable", "acquired"],
        )
        self.assertEqual(source_outcomes[0]["http_status"], 503)
        self.assertEqual(source_outcomes[0]["byte_count"], len(b"temporarily unavailable"))
        self.assertEqual(
            sum(item["source_kind"] == "http_request" for item in observations), 2
        )

    def test_failed_direct_source_is_not_silently_replaced(self):
        case_id = self.create_case()
        requested = "https://example.test/missing"
        alternate = "https://example.test/robots.txt"
        registered = self.client.post(
            f"/cases/{case_id}/sources",
            json={"source_type": "url", "source_uri": requested},
        )
        self.assertEqual(registered.status_code, 202, registered.text)
        fetcher = FakeFetcher({
            requested: self.resource(requested, b"not found", status=404),
            alternate: self.resource(alternate, b"User-agent: *\nAllow: /\n", content_type="text/plain"),
        })
        self.app.state.source_acquisition_service.fetcher = fetcher
        self.process_registered_input(case_id, registered.json(), expect_failure=True)

        self.assertEqual([call[0] for call in fetcher.calls], [requested])
        details = self.client.get(
            f"/cases/{case_id}/inputs/{registered.json()['input_id']}"
        )
        self.assertEqual(details.json()["state"], "unavailable")
        observations = self.client.get(
            f"/cases/{case_id}/inputs/{registered.json()['input_id']}/observations"
        )
        source_failures = [
            item for item in observations.json()
            if item["source_kind"] == "source_request"
        ]
        self.assertEqual(len(source_failures), 1)
        self.assertEqual(source_failures[0]["failure_code"], "SOURCE_UNAVAILABLE")
        self.assertEqual(source_failures[0]["outcome"], "unavailable")
        self.assertEqual(
            sum(item["source_kind"] == "http_request" for item in observations.json()), 1
        )


if __name__ == "__main__":
    unittest.main()

"""Run a real CEE API process for restart-durability integration tests."""

from __future__ import annotations

import os

import uvicorn

from cee.api import RequestContext, create_app
from cee.artifacts.repository import ArtifactRepository
from cee.persistence.database import build_engine, build_session_factory
from cee.storage import LocalFilesystemArtifactStorage


def main() -> None:
    database_url = os.environ["CEE_DATABASE_URL"]
    tenant_id = os.environ["CEE_RESTART_TENANT_ID"]
    actor_id = os.environ["CEE_RESTART_ACTOR_ID"]
    storage_root = os.environ["CEE_ARTIFACT_ROOT"]
    host = os.environ.get("CEE_RESTART_HOST", "127.0.0.1")
    port = int(os.environ["CEE_RESTART_PORT"])

    engine = build_engine(database_url)
    session_factory = build_session_factory(engine)
    ArtifactRepository(session_factory).ensure_tenant(
        tenant_id, "CEE process restart integration tenant"
    )
    app = create_app(
        session_factory=session_factory,
        storage=LocalFilesystemArtifactStorage(storage_root),
        context_provider=lambda: RequestContext(
            tenant_id=tenant_id,
            actor_id=actor_id,
        ),
    )
    # FastAPI's recent versions expose shutdown handlers on the router.
    app.router.on_shutdown.append(engine.dispose)
    uvicorn.run(app, host=host, port=port, log_level="error", access_log=False)


if __name__ == "__main__":
    main()

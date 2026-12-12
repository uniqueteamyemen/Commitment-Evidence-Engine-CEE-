"""Force an abrupt process exit after the product store writes, before DB metadata commit."""

from __future__ import annotations

import io
import os

from cee.artifacts.repository import ArtifactRepository
from cee.artifacts.store import ArtifactStore
from cee.persistence.database import build_engine, build_session_factory
from cee.services.artifact_intake import ArtifactIntakeService
from cee.storage import LocalFilesystemArtifactStorage


def main() -> None:
    database_url = os.environ["CEE_DATABASE_URL"]
    tenant_id = os.environ["CEE_RESTART_TENANT_ID"]
    actor_id = os.environ["CEE_RESTART_ACTOR_ID"]
    case_id = os.environ["CEE_RESTART_CASE_ID"]
    storage_root = os.environ["CEE_ARTIFACT_ROOT"]

    engine = build_engine(database_url)
    session_factory = build_session_factory(engine)
    repository = ArtifactRepository(session_factory)
    storage = LocalFilesystemArtifactStorage(storage_root)
    store = ArtifactStore(storage)
    service = ArtifactIntakeService(repository=repository, store=store)

    def terminate_after_file_write(*, input_row, artifact_row):
        # The service has already written and read-verified this object.
        # Backdate it to represent an interrupted upload older than the
        # configured grace period, then emulate a hard process kill.
        orphan_path = storage.root / artifact_row.storage_key
        os.utime(orphan_path, (1_700_000_000, 1_700_000_000))
        os._exit(73)

    repository.persist_new_artifact = terminate_after_file_write
    service.upload_input(
        tenant_id=tenant_id,
        actor_id=actor_id,
        case_id=case_id,
        source=io.BytesIO(b"process interrupted before MySQL metadata commit"),
        original_name="interrupted.bin",
        media_type="application/octet-stream",
    )
    raise AssertionError("fault-injection path did not terminate the process")


if __name__ == "__main__":
    main()

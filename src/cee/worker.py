"""CLI entry point for the CEE database-backed worker."""
from __future__ import annotations

import argparse
import importlib
import logging
import os
import signal
import socket
from threading import Event
from uuid import uuid4

from .jobs.repository import PipelineJobRepository
from .jobs.worker import JobHandlerRegistry, JobWorker
from .persistence.database import build_engine, build_session_factory


def _load_handlers(reference: str) -> JobHandlerRegistry:
    if ":" not in reference:
        raise ValueError("CEE_JOB_HANDLERS_MODULE must use module:register_handlers")
    module_name, function_name = reference.split(":", 1)
    register = getattr(importlib.import_module(module_name), function_name)
    if not callable(register):
        raise TypeError("handler registration attribute is not callable")
    registry = JobHandlerRegistry()
    register(registry)
    if len(registry) == 0:
        raise ValueError("configured module registered no job stage handlers")
    return registry


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the CEE durable pipeline worker.")
    parser.add_argument("--once", action="store_true", help="claim and execute at most one job")
    parser.add_argument("--poll-interval", type=float, default=1.0)
    parser.add_argument("--lease-seconds", type=int, default=60)
    parser.add_argument(
        "--heartbeat-interval-seconds",
        type=float,
        default=None,
        help="automatic lease renewal interval (default: one-third of lease duration)",
    )
    parser.add_argument("--retry-delay-seconds", type=int, default=2)
    args = parser.parse_args(argv)

    logging.basicConfig(level=os.environ.get("CEE_LOG_LEVEL", "INFO").upper())
    database_url = os.environ.get("CEE_DATABASE_URL")
    handlers_ref = os.environ.get("CEE_JOB_HANDLERS_MODULE")
    if not database_url:
        parser.error("CEE_DATABASE_URL is required")
    if not handlers_ref:
        parser.error("CEE_JOB_HANDLERS_MODULE is required; no implicit handlers are installed")
    if (
        args.poll_interval <= 0
        or args.lease_seconds < 1
        or args.retry_delay_seconds < 0
        or (
            args.heartbeat_interval_seconds is not None
            and not 0 < args.heartbeat_interval_seconds < args.lease_seconds / 2
        )
    ):
        parser.error("poll interval, lease, heartbeat interval, or retry delay is invalid")

    handlers = _load_handlers(handlers_ref)
    engine = build_engine(database_url)
    try:
        worker = JobWorker(
            PipelineJobRepository(build_session_factory(engine)),
            handlers,
            worker_id=os.environ.get(
                "CEE_WORKER_ID",
                f"cee-{socket.gethostname()}-{uuid4().hex[:12]}",
            ),
            lease_seconds=args.lease_seconds,
            retry_delay_seconds=args.retry_delay_seconds,
            heartbeat_interval_seconds=args.heartbeat_interval_seconds,
        )
        if args.once:
            worker.run_once()
            return 0

        stop_event = Event()
        signal.signal(signal.SIGTERM, lambda *_: stop_event.set())
        signal.signal(signal.SIGINT, lambda *_: stop_event.set())
        worker.run_forever(stop_event, poll_interval_seconds=args.poll_interval)
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())

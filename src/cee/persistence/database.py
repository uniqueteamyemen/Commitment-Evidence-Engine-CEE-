"""Database engine and session construction."""

from __future__ import annotations

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker


def build_engine(database_url: str, **engine_options: object) -> Engine:
    """Create an SQLAlchemy engine without embedding credentials or defaults."""
    if not isinstance(database_url, str) or not database_url.strip():
        raise ValueError("database_url must be a non-empty connection URL")
    options = {"pool_pre_ping": True, "pool_recycle": 1800, "future": True}
    options.update(engine_options)
    return create_engine(database_url, **options)


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create sessions that keep returned records usable after commit."""
    return sessionmaker(
        bind=engine,
        class_=Session,
        autoflush=False,
        expire_on_commit=False,
        future=True,
    )

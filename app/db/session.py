"""SQLAlchemy engine and session management for SQLite and PostgreSQL."""

from __future__ import annotations

from collections.abc import Generator
from functools import lru_cache
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import get_settings, normalize_database_url
from app.db.base import Base


def is_sqlite_url(database_url: str) -> bool:
    """Return True when the SQLAlchemy URL targets SQLite."""
    return database_url.startswith("sqlite:")


def create_db_engine(database_url: str) -> Engine:
    """Create a SQLAlchemy engine configured for SQLite or PostgreSQL."""
    normalized = normalize_database_url(database_url)
    kwargs: dict[str, Any] = {"future": True}

    if is_sqlite_url(normalized):
        kwargs["connect_args"] = {"check_same_thread": False}
        if normalized in {"sqlite://", "sqlite:///:memory:"}:
            kwargs["poolclass"] = StaticPool
    else:
        kwargs["pool_pre_ping"] = True

    engine = create_engine(normalized, **kwargs)

    if is_sqlite_url(normalized):
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a sessionmaker bound to the provided engine."""
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def init_db(engine: Engine) -> None:
    """Register all ORM models and create missing tables."""
    import app.models  # noqa: F401  -- ensure all tables are registered on Base.metadata

    Base.metadata.create_all(bind=engine)


@lru_cache(maxsize=1)
def get_default_engine() -> Engine:
    """Return the cached default engine using current environment settings."""
    return create_db_engine(get_settings().database_url)


@lru_cache(maxsize=1)
def get_default_session_factory() -> sessionmaker[Session]:
    """Return the cached default sessionmaker."""
    return create_session_factory(get_default_engine())


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a database session per request."""
    session = get_default_session_factory()()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

"""Shared pytest fixtures using isolated temporary SQLite databases."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.db.session import create_db_engine, create_session_factory, get_db, init_db
from app.main import create_app
from app.scripts.seed import seed_database

LOCAL_DATA_DIR = Path(__file__).resolve().parent.parent / "data"


@pytest.fixture()
def db_engine(tmp_path: Path) -> Generator[Engine, None, None]:
    db_file = tmp_path / "test.db"
    engine = create_db_engine(f"sqlite:///{db_file}")
    init_db(engine)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def session_factory(db_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(db_engine)


@pytest.fixture()
def db_session(session_factory: sessionmaker[Session]) -> Generator[Session, None, None]:
    with session_factory() as session:
        yield session


@pytest.fixture()
def seeded_session_factory(
    session_factory: sessionmaker[Session],
) -> sessionmaker[Session]:
    if not (LOCAL_DATA_DIR / "restaurants.json").is_file():
        pytest.skip("Local competition dataset not present in ./data")
    with session_factory() as session:
        seed_database(session, data_dir=LOCAL_DATA_DIR)
    return session_factory


@pytest.fixture()
def client(seeded_session_factory: sessionmaker[Session]) -> Generator[TestClient, None, None]:
    app = create_app()

    def _override_get_db() -> Generator[Session, None, None]:
        with seeded_session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()

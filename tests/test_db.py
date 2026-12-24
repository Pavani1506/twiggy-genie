"""Tests for database initialization, ORM models, constraints, and Postgres compatibility."""

from __future__ import annotations

import pytest
from sqlalchemy import Engine, inspect
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateTable

from app.config import normalize_database_url
from app.db.base import Base
from app.models import DeliveryAddress, Dish, Restaurant, User, UserProfile


def test_tables_created(db_engine: Engine) -> None:
    tables = set(inspect(db_engine).get_table_names())
    assert {"users", "user_profiles", "delivery_addresses", "restaurants", "dishes"} <= tables


def test_postgres_url_normalization() -> None:
    assert (
        normalize_database_url("postgres://user:pass@localhost:5432/twiggy")
        == "postgresql+psycopg://user:pass@localhost:5432/twiggy"
    )
    assert (
        normalize_database_url("postgresql://user:pass@localhost:5432/twiggy")
        == "postgresql+psycopg://user:pass@localhost:5432/twiggy"
    )
    assert (
        normalize_database_url("postgresql+psycopg://u:p@host/db")
        == "postgresql+psycopg://u:p@host/db"
    )
    assert normalize_database_url("sqlite:///./local.db") == "sqlite:///./local.db"


def test_all_models_compile_for_postgresql() -> None:
    pg_dialect = postgresql.dialect()
    for table in Base.metadata.sorted_tables:
        ddl = str(CreateTable(table).compile(dialect=pg_dialect))
        assert f"CREATE TABLE {table.name}" in ddl


def test_user_profile_address_relationships_and_cascade(db_session: Session) -> None:
    user = User(email="alice@example.com", full_name="Alice")
    user.profile = UserProfile(
        diet="veg",
        allergens=["peanut"],
        city="Bengaluru",
        budget=500,
    )
    user.addresses.append(
        DeliveryAddress(
            label="Home",
            address_line="12 MG Road",
            city="Bengaluru",
            lat=12.975,
            lng=77.605,
            is_default=True,
        )
    )
    db_session.add(user)
    db_session.commit()

    fetched = db_session.get(User, user.id)
    assert fetched is not None
    assert fetched.profile is not None
    assert fetched.profile.allergens == ["peanut"]
    assert fetched.profile.budget == 500
    assert len(fetched.addresses) == 1
    assert fetched.addresses[0].label == "Home"

    db_session.delete(fetched)
    db_session.commit()
    assert db_session.query(UserProfile).count() == 0
    assert db_session.query(DeliveryAddress).count() == 0


def test_user_profile_check_constraints(db_session: Session) -> None:
    user = User(email="bob@example.com")
    db_session.add(user)
    db_session.flush()

    db_session.add(UserProfile(user_id=user.id, diet="invalid_diet", allergens=[], city="Pune"))
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_dish_foreign_key_enforced(db_session: Session) -> None:
    dish = Dish(
        id="D9999",
        restaurant_id="R999",
        name="Orphan Dish",
        veg_type="veg",
        jain_friendly=False,
        spice_level=1,
        allergens=[],
        price=100,
        prep_minutes=15,
        rating=4.0,
    )
    db_session.add(dish)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_restaurant_dish_cascade_delete(db_session: Session) -> None:
    restaurant = Restaurant(
        id="R001",
        name="Test Kitchen",
        city="Bengaluru",
        cuisine="South Indian",
        description="Fresh test food.",
        lat=12.97,
        lng=77.59,
        rating=4.5,
        open_hours="10:00-23:00",
        is_open=True,
        price_band=2,
    )
    restaurant.dishes.append(
        Dish(
            id="D0001",
            restaurant_id="R001",
            name="Dosa",
            veg_type="veg",
            jain_friendly=True,
            spice_level=0,
            allergens=[],
            price=120,
            prep_minutes=10,
            rating=4.2,
        )
    )
    db_session.add(restaurant)
    db_session.commit()

    db_session.delete(restaurant)
    db_session.commit()
    assert db_session.query(Dish).count() == 0

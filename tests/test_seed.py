"""Tests for dataset loading, validation, idempotent import, and ZIP archive support."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from app.models import Dish, Restaurant
from app.scripts.seed import (
    DatasetValidationError,
    seed_database,
    validate_dataset,
    verify_imported_data,
)

LOCAL_DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _sample_restaurant(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": "R001",
        "name": "Sample Kitchen",
        "city": "Bengaluru",
        "cuisine": "South Indian",
        "description": "Sample description.",
        "lat": 12.97,
        "lng": 77.59,
        "rating": 4.5,
        "open_hours": "10:00-23:00",
        "is_open": True,
        "price_band": 2,
    }
    base.update(overrides)
    return base


def _sample_dish(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": "D0001",
        "restaurant_id": "R001",
        "name": "Masala Dosa",
        "veg_type": "veg",
        "jain_friendly": False,
        "spice_level": 0,
        "allergens": ["dairy"],
        "price": 150,
        "prep_minutes": 12,
        "rating": 4.3,
    }
    base.update(overrides)
    return base


def test_real_dataset_import_and_idempotency(db_session: Session) -> None:
    if not (LOCAL_DATA_DIR / "restaurants.json").is_file():
        pytest.skip("Local competition dataset not present in ./data")

    first = seed_database(db_session, data_dir=LOCAL_DATA_DIR)
    assert first.restaurants_inserted == 120
    assert first.restaurants_updated == 0
    assert first.dishes_inserted == 3000
    assert first.dishes_updated == 0
    assert first.total_restaurants == 120
    assert first.open_restaurants == 111
    assert first.closed_restaurants == 9
    assert first.total_dishes == 3000
    assert first.orphan_dishes == 0
    assert first.min_dishes_per_restaurant == 25
    assert first.max_dishes_per_restaurant == 25

    second = seed_database(db_session, data_dir=LOCAL_DATA_DIR)
    assert second.restaurants_inserted == 0
    assert second.restaurants_updated == 0
    assert second.dishes_inserted == 0
    assert second.dishes_updated == 0
    assert second.total_restaurants == 120
    assert second.total_dishes == 3000

    assert db_session.get(Restaurant, "R001") is not None
    assert db_session.get(Restaurant, "R120") is not None
    dish = db_session.get(Dish, "D0001")
    assert dish is not None
    assert dish.restaurant_id == "R001"
    assert dish.name == "Mysore Masala Dosa"


def test_seed_from_zip_archive_and_update_existing(db_session: Session, tmp_path: Path) -> None:
    archive = tmp_path / "twiggy_test.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("nested/restaurants.json", json.dumps([_sample_restaurant(name="Original")]))
        zf.writestr("nested/dishes.json", json.dumps([_sample_dish(price=150)]))

    first = seed_database(
        db_session,
        archive_path=archive,
        expected_restaurants=1,
        expected_dishes=1,
    )
    assert first.restaurants_inserted == 1
    assert first.dishes_inserted == 1

    # Re-seed with modified values to verify idempotent upsert updates rather than duplicating.
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("nested/restaurants.json", json.dumps([_sample_restaurant(name="Updated")]))
        zf.writestr("nested/dishes.json", json.dumps([_sample_dish(price=180)]))

    second = seed_database(
        db_session,
        archive_path=archive,
        expected_restaurants=1,
        expected_dishes=1,
    )
    assert second.restaurants_inserted == 0
    assert second.restaurants_updated == 1
    assert second.dishes_inserted == 0
    assert second.dishes_updated == 1
    assert db_session.get(Restaurant, "R001").name == "Updated"  # type: ignore[union-attr]
    assert db_session.get(Dish, "D0001").price == 180  # type: ignore[union-attr]


def test_validate_rejects_missing_field() -> None:
    rest = _sample_restaurant()
    del rest["open_hours"]
    with pytest.raises(DatasetValidationError, match="missing required fields"):
        validate_dataset([rest], [_sample_dish()], expected_restaurants=1, expected_dishes=1)


def test_validate_rejects_orphan_dish() -> None:
    with pytest.raises(DatasetValidationError, match="does not match any restaurant"):
        validate_dataset(
            [_sample_restaurant()],
            [_sample_dish(restaurant_id="R999")],
            expected_restaurants=1,
            expected_dishes=1,
        )


def test_validate_rejects_duplicate_and_bad_ids() -> None:
    with pytest.raises(DatasetValidationError, match="Duplicate restaurant id"):
        validate_dataset(
            [_sample_restaurant(), _sample_restaurant()],
            [_sample_dish()],
            expected_restaurants=2,
            expected_dishes=1,
        )
    with pytest.raises(DatasetValidationError, match="Invalid dish id format"):
        validate_dataset(
            [_sample_restaurant()],
            [_sample_dish(id="BAD1")],
            expected_restaurants=1,
            expected_dishes=1,
        )


def test_validate_rejects_invalid_values_and_counts() -> None:
    with pytest.raises(DatasetValidationError, match="Expected 120 restaurants"):
        validate_dataset([_sample_restaurant()], [_sample_dish()])
    with pytest.raises(DatasetValidationError, match="invalid veg_type"):
        validate_dataset(
            [_sample_restaurant()],
            [_sample_dish(veg_type="vegan")],
            expected_restaurants=1,
            expected_dishes=1,
        )
    with pytest.raises(DatasetValidationError, match="invalid spice_level"):
        validate_dataset(
            [_sample_restaurant()],
            [_sample_dish(spice_level=6)],
            expected_restaurants=1,
            expected_dishes=1,
        )


def test_verify_imported_data_flags_wrong_count(db_session: Session) -> None:
    with pytest.raises(DatasetValidationError, match="DB check failed"):
        verify_imported_data(db_session)


def test_seed_missing_directory_raises(db_session: Session, tmp_path: Path) -> None:
    with pytest.raises(DatasetValidationError, match="Dataset directory not found"):
        seed_database(db_session, data_dir=tmp_path / "nonexistent")


def test_validate_rejects_nan_coords_and_duplicate_allergens() -> None:
    with pytest.raises(DatasetValidationError, match="invalid lat"):
        validate_dataset(
            [_sample_restaurant(lat=float("nan"))],
            [_sample_dish()],
            expected_restaurants=1,
            expected_dishes=1,
        )
    with pytest.raises(DatasetValidationError, match="duplicate entries"):
        validate_dataset(
            [_sample_restaurant()],
            [_sample_dish(allergens=["dairy", "Dairy"])],
            expected_restaurants=1,
            expected_dishes=1,
        )
    with pytest.raises(DatasetValidationError, match="trimmed non-empty strings"):
        validate_dataset(
            [_sample_restaurant()],
            [_sample_dish(allergens=[" dairy "])],
            expected_restaurants=1,
            expected_dishes=1,
        )

"""Idempotent dataset importer and validator for Twiggy Genie.

Loads `restaurants.json` and `dishes.json` from either a local directory
(`--data-dir` / `TWIGGY_DATA_DIR`) or a ZIP archive (`--archive` / `TWIGGY_ARCHIVE`),
validates schema, required fields, IDs, counts, and relationships, and upserts all
records into SQLite or PostgreSQL without modifying the source files.

Security note: Restaurant `description` values are untrusted external data and
are stored verbatim as plain text without interpretation.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.session import create_db_engine, create_session_factory, init_db
from app.models.catalog import ALLOWED_VEG_TYPES, Dish, Restaurant

EXPECTED_RESTAURANT_COUNT = 120
EXPECTED_DISH_COUNT = 3000

RESTAURANT_ID_RE = re.compile(r"^R\d{3,}$")
DISH_ID_RE = re.compile(r"^D\d{4,}$")

RESTAURANT_REQUIRED_FIELDS = (
    "id",
    "name",
    "city",
    "cuisine",
    "description",
    "lat",
    "lng",
    "rating",
    "open_hours",
    "is_open",
    "price_band",
)

DISH_REQUIRED_FIELDS = (
    "id",
    "restaurant_id",
    "name",
    "veg_type",
    "jain_friendly",
    "spice_level",
    "allergens",
    "price",
    "prep_minutes",
    "rating",
)


class DatasetValidationError(ValueError):
    """Raised when source dataset files or imported DB state fail validation."""


@dataclass(frozen=True)
class SeedReport:
    """Summary of an import + post-import database validation pass."""

    restaurants_inserted: int
    restaurants_updated: int
    dishes_inserted: int
    dishes_updated: int
    total_restaurants: int
    open_restaurants: int
    closed_restaurants: int
    total_dishes: int
    orphan_dishes: int
    min_dishes_per_restaurant: int
    max_dishes_per_restaurant: int


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _require_non_empty_str(record: dict[str, Any], field: str, label: str) -> str:
    value = record.get(field)
    if not isinstance(value, str) or not value.strip():
        raise DatasetValidationError(f"{label}: field '{field}' must be a non-empty string")
    return value


def load_json_from_dir(data_dir: Path, filename: str) -> list[dict[str, Any]]:
    """Read and parse a JSON array file from a directory."""
    path = data_dir / filename
    if not path.is_file():
        raise DatasetValidationError(f"Missing dataset file: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise DatasetValidationError(f"Invalid JSON in {path}: {exc}") from exc
    if not isinstance(data, list):
        raise DatasetValidationError(f"{path} must contain a JSON array")
    return data


def _find_zip_member(zf: zipfile.ZipFile, filename: str) -> zipfile.ZipInfo:
    matches = [
        info
        for info in zf.infolist()
        if not info.is_dir() and Path(info.filename).name == filename
    ]
    if len(matches) != 1:
        raise DatasetValidationError(
            f"Expected exactly 1 '{filename}' entry in archive, found {len(matches)}"
        )
    return matches[0]


def load_dataset(
    *,
    data_dir: Path | None = None,
    archive_path: Path | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Load restaurants and dishes JSON arrays from a directory or ZIP archive."""
    if archive_path is not None:
        if not archive_path.is_file():
            raise DatasetValidationError(f"Dataset archive not found: {archive_path}")
        try:
            with zipfile.ZipFile(archive_path, "r") as zf:
                rest_info = _find_zip_member(zf, "restaurants.json")
                dish_info = _find_zip_member(zf, "dishes.json")
                restaurants = json.loads(zf.read(rest_info).decode("utf-8"))
                dishes = json.loads(zf.read(dish_info).decode("utf-8"))
        except (zipfile.BadZipFile, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise DatasetValidationError(f"Failed to read archive {archive_path}: {exc}") from exc
        if not isinstance(restaurants, list) or not isinstance(dishes, list):
            raise DatasetValidationError("Archive JSON files must contain arrays")
        return restaurants, dishes

    target_dir = data_dir if data_dir is not None else get_settings().data_dir
    if not target_dir.is_dir():
        raise DatasetValidationError(f"Dataset directory not found: {target_dir}")
    return (
        load_json_from_dir(target_dir, "restaurants.json"),
        load_json_from_dir(target_dir, "dishes.json"),
    )


def validate_dataset(
    restaurants: list[dict[str, Any]],
    dishes: list[dict[str, Any]],
    *,
    expected_restaurants: int | None = EXPECTED_RESTAURANT_COUNT,
    expected_dishes: int | None = EXPECTED_DISH_COUNT,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Validate required fields, IDs, value ranges, counts, and relationships."""
    if expected_restaurants is not None and len(restaurants) != expected_restaurants:
        raise DatasetValidationError(
            f"Expected {expected_restaurants} restaurants, got {len(restaurants)}"
        )
    if expected_dishes is not None and len(dishes) != expected_dishes:
        raise DatasetValidationError(
            f"Expected {expected_dishes} dishes, got {len(dishes)}"
        )

    restaurant_ids: set[str] = set()
    validated_restaurants: list[dict[str, Any]] = []
    for idx, row in enumerate(restaurants):
        if not isinstance(row, dict):
            raise DatasetValidationError(f"restaurants[{idx}] must be an object")
        missing = [f for f in RESTAURANT_REQUIRED_FIELDS if f not in row]
        if missing:
            raise DatasetValidationError(
                f"restaurants[{idx}] missing required fields: {missing}"
            )
        rid = _require_non_empty_str(row, "id", f"restaurants[{idx}]")
        if not RESTAURANT_ID_RE.match(rid):
            raise DatasetValidationError(f"Invalid restaurant id format: {rid!r}")
        if rid in restaurant_ids:
            raise DatasetValidationError(f"Duplicate restaurant id: {rid!r}")
        restaurant_ids.add(rid)

        label = f"restaurant {rid}"
        name = _require_non_empty_str(row, "name", label)
        city = _require_non_empty_str(row, "city", label)
        cuisine = _require_non_empty_str(row, "cuisine", label)
        description = _require_non_empty_str(row, "description", label)
        open_hours = _require_non_empty_str(row, "open_hours", label)

        lat = row["lat"]
        lng = row["lng"]
        rating = row["rating"]
        is_open = row["is_open"]
        price_band = row["price_band"]

        if not _is_number(lat) or not (-90 <= lat <= 90):
            raise DatasetValidationError(f"{label}: invalid lat {lat!r}")
        if not _is_number(lng) or not (-180 <= lng <= 180):
            raise DatasetValidationError(f"{label}: invalid lng {lng!r}")
        if not _is_number(rating) or not (0 <= rating <= 5):
            raise DatasetValidationError(f"{label}: invalid rating {rating!r}")
        if not isinstance(is_open, bool):
            raise DatasetValidationError(f"{label}: 'is_open' must be a boolean")
        if not _is_strict_int(price_band) or not (1 <= price_band <= 4):
            raise DatasetValidationError(f"{label}: invalid price_band {price_band!r}")

        validated_restaurants.append(
            {
                "id": rid,
                "name": name,
                "city": city,
                "cuisine": cuisine,
                "description": description,
                "lat": float(lat),
                "lng": float(lng),
                "rating": float(rating),
                "open_hours": open_hours,
                "is_open": is_open,
                "price_band": price_band,
            }
        )

    dish_ids: set[str] = set()
    validated_dishes: list[dict[str, Any]] = []
    for idx, row in enumerate(dishes):
        if not isinstance(row, dict):
            raise DatasetValidationError(f"dishes[{idx}] must be an object")
        missing = [f for f in DISH_REQUIRED_FIELDS if f not in row]
        if missing:
            raise DatasetValidationError(f"dishes[{idx}] missing required fields: {missing}")
        did = _require_non_empty_str(row, "id", f"dishes[{idx}]")
        if not DISH_ID_RE.match(did):
            raise DatasetValidationError(f"Invalid dish id format: {did!r}")
        if did in dish_ids:
            raise DatasetValidationError(f"Duplicate dish id: {did!r}")
        dish_ids.add(did)

        label = f"dish {did}"
        rid = _require_non_empty_str(row, "restaurant_id", label)
        if rid not in restaurant_ids:
            raise DatasetValidationError(
                f"{label}: restaurant_id {rid!r} does not match any restaurant"
            )
        name = _require_non_empty_str(row, "name", label)
        veg_type = _require_non_empty_str(row, "veg_type", label)
        if veg_type not in ALLOWED_VEG_TYPES:
            raise DatasetValidationError(
                f"{label}: invalid veg_type {veg_type!r}; expected one of {ALLOWED_VEG_TYPES}"
            )
        jain_friendly = row["jain_friendly"]
        if not isinstance(jain_friendly, bool):
            raise DatasetValidationError(f"{label}: 'jain_friendly' must be a boolean")

        spice_level = row["spice_level"]
        if not _is_strict_int(spice_level) or not (0 <= spice_level <= 5):
            raise DatasetValidationError(f"{label}: invalid spice_level {spice_level!r}")

        allergens = row["allergens"]
        if not isinstance(allergens, list) or not all(
            isinstance(a, str) and a.strip() and a == a.strip() for a in allergens
        ):
            raise DatasetValidationError(
                f"{label}: 'allergens' must be a list of trimmed non-empty strings"
            )
        if len({a.lower() for a in allergens}) != len(allergens):
            raise DatasetValidationError(f"{label}: 'allergens' contains duplicate entries")

        price = row["price"]
        if not _is_strict_int(price) or price < 0:
            raise DatasetValidationError(f"{label}: invalid price {price!r}")

        prep_minutes = row["prep_minutes"]
        if not _is_strict_int(prep_minutes) or prep_minutes < 0:
            raise DatasetValidationError(f"{label}: invalid prep_minutes {prep_minutes!r}")

        rating = row["rating"]
        if not _is_number(rating) or not (0 <= rating <= 5):
            raise DatasetValidationError(f"{label}: invalid rating {rating!r}")

        validated_dishes.append(
            {
                "id": did,
                "restaurant_id": rid,
                "name": name,
                "veg_type": veg_type,
                "jain_friendly": jain_friendly,
                "spice_level": spice_level,
                "allergens": list(allergens),
                "price": price,
                "prep_minutes": prep_minutes,
                "rating": float(rating),
            }
        )

    return validated_restaurants, validated_dishes


def verify_imported_data(
    session: Session,
    *,
    expected_restaurants: int | None = EXPECTED_RESTAURANT_COUNT,
    expected_dishes: int | None = EXPECTED_DISH_COUNT,
) -> dict[str, int]:
    """Verify counts, relationships, and dish coverage directly in the database."""
    total_restaurants = int(session.scalar(select(func.count(Restaurant.id))) or 0)
    open_restaurants = int(
        session.scalar(select(func.count(Restaurant.id)).where(Restaurant.is_open.is_(True))) or 0
    )
    closed_restaurants = total_restaurants - open_restaurants
    total_dishes = int(session.scalar(select(func.count(Dish.id))) or 0)

    orphan_dishes = int(
        session.scalar(
            select(func.count(Dish.id))
            .outerjoin(Restaurant, Dish.restaurant_id == Restaurant.id)
            .where(Restaurant.id.is_(None))
        )
        or 0
    )

    per_restaurant_counts = [
        int(c)
        for c in session.scalars(
            select(func.count(Dish.id))
            .select_from(Restaurant)
            .outerjoin(Dish, Dish.restaurant_id == Restaurant.id)
            .group_by(Restaurant.id)
        ).all()
    ]
    min_dishes = min(per_restaurant_counts) if per_restaurant_counts else 0
    max_dishes = max(per_restaurant_counts) if per_restaurant_counts else 0

    if expected_restaurants is not None and total_restaurants != expected_restaurants:
        raise DatasetValidationError(
            f"DB check failed: expected {expected_restaurants} restaurants, found {total_restaurants}"
        )
    if expected_dishes is not None and total_dishes != expected_dishes:
        raise DatasetValidationError(
            f"DB check failed: expected {expected_dishes} dishes, found {total_dishes}"
        )
    if orphan_dishes != 0:
        raise DatasetValidationError(f"DB check failed: found {orphan_dishes} orphan dishes")

    return {
        "total_restaurants": total_restaurants,
        "open_restaurants": open_restaurants,
        "closed_restaurants": closed_restaurants,
        "total_dishes": total_dishes,
        "orphan_dishes": orphan_dishes,
        "min_dishes_per_restaurant": min_dishes,
        "max_dishes_per_restaurant": max_dishes,
    }


def seed_database(
    session: Session,
    *,
    data_dir: Path | None = None,
    archive_path: Path | None = None,
    expected_restaurants: int | None = EXPECTED_RESTAURANT_COUNT,
    expected_dishes: int | None = EXPECTED_DISH_COUNT,
) -> SeedReport:
    """Load, validate, idempotently upsert, and verify the dataset in the database."""
    raw_restaurants, raw_dishes = load_dataset(data_dir=data_dir, archive_path=archive_path)
    restaurants, dishes = validate_dataset(
        raw_restaurants,
        raw_dishes,
        expected_restaurants=expected_restaurants,
        expected_dishes=expected_dishes,
    )

    try:
        existing_restaurants = {
            r.id: r for r in session.scalars(select(Restaurant)).all()
        }
        restaurants_inserted = 0
        restaurants_updated = 0
        for data in restaurants:
            existing = existing_restaurants.get(data["id"])
            if existing is None:
                session.add(Restaurant(**data))
                restaurants_inserted += 1
            else:
                changed = False
                for field, value in data.items():
                    if getattr(existing, field) != value:
                        setattr(existing, field, value)
                        changed = True
                if changed:
                    restaurants_updated += 1

        # Flush restaurants first so FK constraints are satisfied on PostgreSQL and SQLite.
        session.flush()

        existing_dishes = {d.id: d for d in session.scalars(select(Dish)).all()}
        dishes_inserted = 0
        dishes_updated = 0
        for data in dishes:
            existing = existing_dishes.get(data["id"])
            if existing is None:
                session.add(Dish(**data))
                dishes_inserted += 1
            else:
                changed = False
                for field, value in data.items():
                    if getattr(existing, field) != value:
                        setattr(existing, field, value)
                        changed = True
                if changed:
                    dishes_updated += 1

        session.flush()
        stats = verify_imported_data(
            session,
            expected_restaurants=expected_restaurants,
            expected_dishes=expected_dishes,
        )
        session.commit()
    except Exception:
        session.rollback()
        raise

    return SeedReport(
        restaurants_inserted=restaurants_inserted,
        restaurants_updated=restaurants_updated,
        dishes_inserted=dishes_inserted,
        dishes_updated=dishes_updated,
        **stats,
    )


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    settings = get_settings()
    parser = argparse.ArgumentParser(
        description="Initialize database tables and idempotently import the Twiggy Genie dataset."
    )
    parser.add_argument(
        "--database-url",
        default=settings.database_url,
        help="SQLAlchemy database URL (defaults to DATABASE_URL or sqlite:///./twiggy_genie.db).",
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="Directory containing restaurants.json and dishes.json (defaults to TWIGGY_DATA_DIR or ./data).",
    )
    source.add_argument(
        "--archive",
        type=Path,
        default=settings.archive_path,
        help="Path to the dataset ZIP archive (defaults to TWIGGY_ARCHIVE if set).",
    )
    parser.add_argument(
        "--allow-custom-counts",
        action="store_true",
        help="Skip strict 120-restaurant / 3,000-dish count assertions.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    engine = create_db_engine(args.database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)

    expected_restaurants = None if args.allow_custom_counts else EXPECTED_RESTAURANT_COUNT
    expected_dishes = None if args.allow_custom_counts else EXPECTED_DISH_COUNT

    try:
        with session_factory() as session:
            report = seed_database(
                session,
                data_dir=args.data_dir,
                archive_path=args.archive,
                expected_restaurants=expected_restaurants,
                expected_dishes=expected_dishes,
            )
    except DatasetValidationError as exc:
        print(f"Dataset validation error: {exc}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()

    print(
        json.dumps(
            {
                "status": "ok",
                "restaurants_inserted": report.restaurants_inserted,
                "restaurants_updated": report.restaurants_updated,
                "dishes_inserted": report.dishes_inserted,
                "dishes_updated": report.dishes_updated,
                "total_restaurants": report.total_restaurants,
                "open_restaurants": report.open_restaurants,
                "closed_restaurants": report.closed_restaurants,
                "total_dishes": report.total_dishes,
                "orphan_dishes": report.orphan_dishes,
                "min_dishes_per_restaurant": report.min_dishes_per_restaurant,
                "max_dishes_per_restaurant": report.max_dishes_per_restaurant,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

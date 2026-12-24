"""Restaurant catalog and menu API endpoints."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.catalog import Dish, Restaurant
from app.schemas.catalog import (
    DishOut,
    MenuOut,
    MenuRestaurantSummary,
    RestaurantListOut,
    RestaurantOut,
)

router = APIRouter(prefix="/api/restaurants", tags=["restaurants"])


@router.get("", response_model=RestaurantListOut)
def list_restaurants(
    city: str | None = Query(default=None, description="Filter by city (case-insensitive exact match)."),
    cuisine: str | None = Query(default=None, description="Filter by cuisine (case-insensitive exact match)."),
    is_open: bool | None = Query(default=None, description="Filter by open status."),
    price_band: int | None = Query(default=None, ge=1, le=4, description="Filter by price band (1 to 4)."),
    q: str | None = Query(default=None, max_length=100, description="Search restaurant name or cuisine."),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> RestaurantListOut:
    """List restaurants matching optional filters."""
    stmt = select(Restaurant)

    if city:
        stmt = stmt.where(func.lower(Restaurant.city) == city.strip().lower())
    if cuisine:
        stmt = stmt.where(func.lower(Restaurant.cuisine) == cuisine.strip().lower())
    if is_open is not None:
        stmt = stmt.where(Restaurant.is_open.is_(is_open))
    if price_band is not None:
        stmt = stmt.where(Restaurant.price_band == price_band)
    if q and q.strip():
        escaped = (
            q.strip()
            .lower()
            .replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        pattern = f"%{escaped}%"
        # Search only structured name/cuisine fields, not untrusted description text.
        stmt = stmt.where(
            or_(
                func.lower(Restaurant.name).like(pattern, escape="\\"),
                func.lower(Restaurant.cuisine).like(pattern, escape="\\"),
            )
        )

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total = int(db.scalar(count_stmt) or 0)
    rows = db.scalars(stmt.order_by(Restaurant.id).offset(offset).limit(limit)).all()

    return RestaurantListOut(
        total=total,
        limit=limit,
        offset=offset,
        items=[RestaurantOut.model_validate(r) for r in rows],
    )


@router.get("/{restaurant_id}", response_model=RestaurantOut)
def get_restaurant(
    restaurant_id: str,
    db: Session = Depends(get_db),
) -> RestaurantOut:
    """Return a single restaurant by its dataset ID (e.g. R001)."""
    restaurant = db.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Restaurant '{restaurant_id}' not found",
        )
    return RestaurantOut.model_validate(restaurant)


@router.get("/{restaurant_id}/menu", response_model=MenuOut)
def get_restaurant_menu(
    restaurant_id: str,
    veg_type: Literal["veg", "egg", "nonveg"] | None = Query(
        default=None,
        description="Filter dishes by veg_type.",
    ),
    jain_friendly: bool | None = Query(default=None, description="Filter by Jain-friendly flag."),
    max_spice: int | None = Query(default=None, ge=0, le=5, description="Maximum spice level (0 to 5)."),
    max_price: int | None = Query(default=None, ge=0, description="Maximum dish price in rupees."),
    exclude_allergen: list[str] | None = Query(
        default=None,
        description="Allergen(s) to exclude (repeatable or comma-separated).",
    ),
    db: Session = Depends(get_db),
) -> MenuOut:
    """Return menu dishes for a restaurant with optional dietary and price filters."""
    restaurant = db.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Restaurant '{restaurant_id}' not found",
        )

    stmt = select(Dish).where(Dish.restaurant_id == restaurant_id)
    if veg_type is not None:
        stmt = stmt.where(Dish.veg_type == veg_type)
    if jain_friendly is not None:
        stmt = stmt.where(Dish.jain_friendly.is_(jain_friendly))
    if max_spice is not None:
        stmt = stmt.where(Dish.spice_level <= max_spice)
    if max_price is not None:
        stmt = stmt.where(Dish.price <= max_price)

    rows = db.scalars(stmt.order_by(Dish.id)).all()

    if exclude_allergen:
        blocked = {
            part.strip().lower()
            for raw in exclude_allergen
            for part in raw.split(",")
            if part.strip()
        }
        if blocked:
            rows = [
                dish
                for dish in rows
                if blocked.isdisjoint({a.lower() for a in (dish.allergens or [])})
            ]

    return MenuOut(
        restaurant=MenuRestaurantSummary.model_validate(restaurant),
        total=len(rows),
        items=[DishOut.model_validate(d) for d in rows],
    )

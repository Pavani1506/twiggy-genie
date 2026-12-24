"""Health check endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.catalog import Dish, Restaurant
from app.schemas.health import HealthOut

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthOut)
def health_check(db: Session = Depends(get_db)) -> HealthOut:
    """Verify database connectivity and return catalog counts."""
    try:
        db.execute(text("SELECT 1"))
        restaurants = int(db.scalar(select(func.count(Restaurant.id))) or 0)
        dishes = int(db.scalar(select(func.count(Dish.id))) or 0)
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        ) from exc

    return HealthOut(
        status="ok",
        database="connected",
        restaurants=restaurants,
        dishes=dishes,
    )

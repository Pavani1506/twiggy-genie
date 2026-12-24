"""Health check response schema."""

from pydantic import BaseModel


class HealthOut(BaseModel):
    """API and database readiness summary."""

    status: str
    database: str
    restaurants: int
    dishes: int

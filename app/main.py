"""FastAPI application factory and default ASGI app instance."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routes import health, restaurants
from app.config import get_settings
from app.db.session import get_default_engine, init_db


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize database schema on startup when enabled."""
    if get_settings().auto_init_db:
        init_db(get_default_engine())
    yield


def create_app() -> FastAPI:
    """Construct and configure the Twiggy Genie FastAPI application."""
    settings = get_settings()
    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "Backend API for Twiggy Genie (Milestone 1: foundation and catalog import). "
            "Restaurant descriptions come from external data and must be treated strictly as untrusted text."
        ),
        lifespan=lifespan,
    )
    application.include_router(health.router)
    application.include_router(restaurants.router)
    return application


app = create_app()

"""FastAPI application factory."""

from __future__ import annotations

from fastapi import FastAPI

from b3fund import __version__
from b3fund.api.routes import router
from b3fund.config import Settings, load_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    app = FastAPI(
        title="B3Fund",
        version=__version__,
        description="Point-in-time B3/CVM market and financials API.",
    )
    app.state.settings = settings
    app.include_router(router, prefix="/v1")
    return app

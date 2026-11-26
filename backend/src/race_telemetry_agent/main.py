"""Point d'entrée FastAPI : `uvicorn --factory race_telemetry_agent.main:create_app`."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI

from race_telemetry_agent import __version__
from race_telemetry_agent.api import health
from race_telemetry_agent.config import Settings, get_settings
from race_telemetry_agent.db import create_engine
from race_telemetry_agent.logging_config import configure_logging

logger = structlog.get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Construit l'application (factory : les tests peuvent injecter leurs propres paramètres)."""
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.engine = create_engine(settings)
        logger.info("app.startup", version=__version__, ollama_model=settings.ollama_model)
        try:
            yield
        finally:
            await app.state.engine.dispose()
            logger.info("app.shutdown")

    app = FastAPI(title="race-telemetry-agent", version=__version__, lifespan=lifespan)
    # Les routes reçoivent exactement les paramètres passés à la factory.
    app.dependency_overrides[get_settings] = lambda: settings
    app.include_router(health.router)
    return app

"""Point d'entrée FastAPI : `uvicorn --factory race_telemetry_agent.main:create_app`."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI

from race_telemetry_agent import __version__
from race_telemetry_agent.api import health
from race_telemetry_agent.config import Settings, get_settings
from race_telemetry_agent.db.engine import create_engine
from race_telemetry_agent.logging_config import configure_logging
from race_telemetry_agent.services.dataset_guard import verify_dataset
from race_telemetry_agent.services.health_checks import CachedCheck

logger = structlog.get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Construit l'application (factory : les tests peuvent injecter leurs propres paramètres)."""
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.engine = create_engine(settings)
        try:
            await verify_dataset(app.state.engine, settings)
        except BaseException:
            await app.state.engine.dispose()
            raise
        app.state.llm_health_cache = CachedCheck(
            ttl_s=settings.llm_health_cache_ttl_s,
            failure_ttl_s=settings.llm_health_cache_failure_ttl_s,
        )
        # Jamais de secret dans les logs : seul le nom du fournisseur est tracé.
        logger.info(
            "app.startup",
            version=__version__,
            llm_provider=settings.llm_provider,
            real_data_allowed=settings.real_data_allowed,
        )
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

"""Accès à PostgreSQL : un moteur SQLAlchemy async unique par processus."""

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from race_telemetry_agent.config import Settings


def create_engine(settings: Settings) -> AsyncEngine:
    """Crée le moteur async (connexion paresseuse : n'échoue pas si Postgres est arrêté)."""
    return create_async_engine(
        str(settings.database_url),
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        connect_args={"connect_timeout": max(1, round(settings.health_check_timeout_s))},
    )

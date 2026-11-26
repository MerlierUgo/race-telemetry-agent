"""Vérifications de l'état des dépendances externes (Postgres, Ollama).

Les fonctions ne lèvent jamais d'exception : elles renvoient un `ServiceStatus`.
"""

import asyncio
import time
from enum import StrEnum

import httpx
import structlog
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

logger = structlog.get_logger(__name__)


class ServiceState(StrEnum):
    OK = "ok"
    DEGRADED = "degraded"
    DOWN = "down"


class ServiceStatus(BaseModel):
    status: ServiceState
    latency_ms: float | None = None
    detail: str | None = None


def _elapsed_ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


async def check_postgres(engine: AsyncEngine, timeout_s: float) -> ServiceStatus:
    """Exécute `SELECT 1` sur la base, en `timeout_s` secondes au plus (connexion comprise)."""
    start = time.perf_counter()
    try:
        async with asyncio.timeout(timeout_s), engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception as exc:
        logger.warning("health.postgres.down", error=type(exc).__name__)
        return ServiceStatus(
            status=ServiceState.DOWN,
            latency_ms=_elapsed_ms(start),
            detail=f"Connexion impossible ({type(exc).__name__})",
        )
    return ServiceStatus(status=ServiceState.OK, latency_ms=_elapsed_ms(start))


async def check_ollama(
    base_url: str,
    model: str,
    timeout_s: float,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ServiceStatus:
    """Interroge `GET /api/tags` : Ollama joignable et modèle attendu présent ?

    - injoignable                -> down
    - joignable, modèle absent   -> degraded
    - joignable, modèle présent  -> ok
    """
    start = time.perf_counter()
    try:
        # Le timeout httpx s'applique par phase (connexion, lecture...) :
        # asyncio.timeout borne en plus la durée TOTALE de la vérification.
        async with (
            asyncio.timeout(timeout_s),
            httpx.AsyncClient(base_url=base_url, timeout=timeout_s, transport=transport) as client,
        ):
            response = await client.get("/api/tags")
            response.raise_for_status()
            payload = response.json()
    except Exception as exc:
        logger.warning("health.ollama.down", error=type(exc).__name__)
        return ServiceStatus(
            status=ServiceState.DOWN,
            latency_ms=_elapsed_ms(start),
            detail=f"Ollama injoignable ({type(exc).__name__})",
        )

    available = {m.get("name", "") for m in payload.get("models", [])}
    # Ollama nomme "<nom>:latest" un modèle tiré sans tag explicite.
    wanted = {model} if ":" in model else {model, f"{model}:latest"}
    if available & wanted:
        return ServiceStatus(status=ServiceState.OK, latency_ms=_elapsed_ms(start))
    return ServiceStatus(
        status=ServiceState.DEGRADED,
        latency_ms=_elapsed_ms(start),
        detail=f"Modèle '{model}' absent (lancer : ollama pull {model})",
    )

"""Vérifications de l'état des dépendances externes (Postgres, fournisseur LLM).

Les fonctions ne lèvent jamais d'exception : elles renvoient un `ServiceStatus`.
Chaque vérification est bornée dans le temps (`asyncio.timeout`).
Les secrets (clés API) ne sont jamais loggés ni renvoyés dans `detail`.
"""

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping
from enum import StrEnum
from typing import Any

import httpx
import structlog
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from race_telemetry_agent.config import Settings

logger = structlog.get_logger(__name__)


class ServiceState(StrEnum):
    OK = "ok"
    DEGRADED = "degraded"
    DOWN = "down"


class ServiceStatus(BaseModel):
    status: ServiceState
    latency_ms: float | None = None
    detail: str | None = None


ServiceCheck = Callable[[], Awaitable[ServiceStatus]]


def _elapsed_ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


# --- Postgres ---------------------------------------------------------------------------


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


# --- Fournisseurs LLM ---------------------------------------------------------------------


class _CheckFailedError(Exception):
    """Échec attendu d'une vérification, avec un message sûr à afficher."""


async def _get_json(
    *,
    service: str,
    base_url: str,
    path: str,
    timeout_s: float,
    headers: Mapping[str, str] | None = None,
    params: Mapping[str, str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> Any:
    """GET JSON borné dans le temps. Lève `_CheckFailedError` avec un message sans secret."""
    try:
        # Le timeout httpx s'applique par phase (connexion, lecture...) :
        # asyncio.timeout borne en plus la durée TOTALE de la vérification.
        async with (
            asyncio.timeout(timeout_s),
            httpx.AsyncClient(base_url=base_url, timeout=timeout_s, transport=transport) as client,
        ):
            response = await client.get(path, headers=headers, params=params)
    except Exception as exc:
        logger.warning(f"health.{service}.down", error=type(exc).__name__)
        raise _CheckFailedError(f"Injoignable ({type(exc).__name__})") from exc

    if response.status_code in (401, 403):
        logger.warning(f"health.{service}.auth_refused", status_code=response.status_code)
        raise _CheckFailedError(f"Authentification refusée (HTTP {response.status_code})")
    if response.is_error:
        logger.warning(f"health.{service}.http_error", status_code=response.status_code)
        raise _CheckFailedError(f"Erreur HTTP {response.status_code}")
    try:
        return response.json()
    except ValueError as exc:
        raise _CheckFailedError("Réponse invalide (JSON attendu)") from exc


def _down(start: float, detail: str) -> ServiceStatus:
    return ServiceStatus(status=ServiceState.DOWN, latency_ms=_elapsed_ms(start), detail=detail)


async def check_ollama(
    base_url: str,
    model: str,
    timeout_s: float,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ServiceStatus:
    """`GET /api/tags` : Ollama joignable (down sinon) et modèle présent (degraded sinon)."""
    start = time.perf_counter()
    try:
        payload = await _get_json(
            service="ollama",
            base_url=base_url,
            path="/api/tags",
            timeout_s=timeout_s,
            transport=transport,
        )
    except _CheckFailedError as exc:
        return _down(start, str(exc))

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


async def check_mistral(
    base_url: str,
    api_key: str,
    model: str,
    timeout_s: float,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ServiceStatus:
    """`GET /models` (appel léger, sans génération) : clé acceptée et modèle disponible."""
    start = time.perf_counter()
    try:
        payload = await _get_json(
            service="mistral",
            base_url=base_url,
            path="/models",
            timeout_s=timeout_s,
            headers={"Authorization": f"Bearer {api_key}"},
            transport=transport,
        )
    except _CheckFailedError as exc:
        return _down(start, str(exc))

    available = {m.get("id", "") for m in payload.get("data", [])}
    if model in available:
        return ServiceStatus(status=ServiceState.OK, latency_ms=_elapsed_ms(start))
    return ServiceStatus(
        status=ServiceState.DEGRADED,
        latency_ms=_elapsed_ms(start),
        detail=f"Modèle '{model}' non disponible pour cette clé",
    )


async def check_azure_openai(
    endpoint: str,
    api_key: str,
    api_version: str,
    timeout_s: float,
    transport: httpx.AsyncBaseTransport | None = None,
) -> ServiceStatus:
    """`GET /openai/models` : endpoint joignable et clé acceptée.

    Le déploiement lui-même n'est pas vérifié (pas d'appel de génération dans /health).
    """
    start = time.perf_counter()
    try:
        await _get_json(
            service="azure_openai",
            base_url=endpoint,
            path="/openai/models",
            timeout_s=timeout_s,
            headers={"api-key": api_key},
            params={"api-version": api_version},
            transport=transport,
        )
    except _CheckFailedError as exc:
        return _down(start, str(exc))
    return ServiceStatus(status=ServiceState.OK, latency_ms=_elapsed_ms(start))


async def check_llm(
    settings: Settings, transport: httpx.AsyncBaseTransport | None = None
) -> ServiceStatus:
    """Vérifie le fournisseur configuré par `LLM_PROVIDER`.

    `Settings` garantit que les champs du fournisseur actif sont renseignés.
    """
    timeout_s = settings.health_check_timeout_s
    match settings.llm_provider:
        case "mistral":
            assert settings.mistral_api_key is not None and settings.mistral_model is not None
            return await check_mistral(
                str(settings.mistral_base_url),
                settings.mistral_api_key.get_secret_value(),
                settings.mistral_model,
                timeout_s,
                transport=transport,
            )
        case "ollama":
            assert settings.ollama_base_url is not None and settings.ollama_model is not None
            return await check_ollama(
                str(settings.ollama_base_url), settings.ollama_model, timeout_s, transport=transport
            )
        case "azure_openai":
            assert settings.azure_openai_endpoint is not None
            assert settings.azure_openai_api_key is not None
            assert settings.azure_openai_api_version is not None
            return await check_azure_openai(
                str(settings.azure_openai_endpoint),
                settings.azure_openai_api_key.get_secret_value(),
                settings.azure_openai_api_version,
                timeout_s,
                transport=transport,
            )


# --- Cache ------------------------------------------------------------------------------


class CachedCheck:
    """Met en cache le résultat d'une vérification.

    - succès (`ok`) : gardé `ttl_s` secondes, pour ne pas appeler une API externe (quota, coût)
      à chaque rafraîchissement de la page d'état ;
    - échec (`degraded` ou `down`) : gardé seulement `failure_ttl_s` secondes, pour qu'une
      coupure brève ne reste pas affichée longtemps après le retour du service.

    Un verrou garantit un seul appel réel même si plusieurs requêtes arrivent en même temps.
    """

    def __init__(
        self,
        ttl_s: float,
        failure_ttl_s: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl_s = ttl_s
        self._failure_ttl_s = failure_ttl_s
        self._clock = clock
        self._lock = asyncio.Lock()
        self._value: ServiceStatus | None = None
        self._expires_at = 0.0

    async def get(self, check: ServiceCheck) -> ServiceStatus:
        async with self._lock:
            if self._value is None or self._clock() >= self._expires_at:
                self._value = await check()
                ttl = self._ttl_s if self._value.status is ServiceState.OK else self._failure_ttl_s
                self._expires_at = self._clock() + ttl
            return self._value

"""Routes de santé.

- `GET /health/live` : liveness, 200 tant que le process répond (healthcheck Docker).
- `GET /health`      : état détaillé de l'API et de ses dépendances (page d'état).
  Toujours 200 : une dépendance en panne est un état à afficher, pas une erreur de l'API.
"""

import asyncio
from collections.abc import Awaitable, Callable
from enum import StrEnum
from functools import partial
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from race_telemetry_agent import __version__
from race_telemetry_agent.config import Settings, get_settings
from race_telemetry_agent.services.health_checks import (
    ServiceState,
    ServiceStatus,
    check_ollama,
    check_postgres,
)

router = APIRouter(prefix="/health", tags=["health"])

ServiceCheck = Callable[[], Awaitable[ServiceStatus]]


class OverallState(StrEnum):
    OK = "ok"
    DEGRADED = "degraded"


class ServicesStatus(BaseModel):
    api: ServiceStatus
    postgres: ServiceStatus
    ollama: ServiceStatus


class HealthResponse(BaseModel):
    status: OverallState
    version: str
    services: ServicesStatus


class LiveResponse(BaseModel):
    status: Literal["ok"] = "ok"


SettingsDep = Annotated[Settings, Depends(get_settings)]


def get_postgres_check(request: Request, settings: SettingsDep) -> ServiceCheck:
    return partial(check_postgres, request.app.state.engine, settings.health_check_timeout_s)


def get_ollama_check(settings: SettingsDep) -> ServiceCheck:
    return partial(
        check_ollama,
        str(settings.ollama_base_url),
        settings.ollama_model,
        settings.health_check_timeout_s,
    )


@router.get("/live", response_model=LiveResponse)
async def live() -> LiveResponse:
    return LiveResponse()


@router.get("", response_model=HealthResponse)
async def health(
    postgres_check: Annotated[ServiceCheck, Depends(get_postgres_check)],
    ollama_check: Annotated[ServiceCheck, Depends(get_ollama_check)],
) -> HealthResponse:
    postgres, ollama = await asyncio.gather(postgres_check(), ollama_check())
    services = ServicesStatus(
        api=ServiceStatus(status=ServiceState.OK),
        postgres=postgres,
        ollama=ollama,
    )
    all_ok = all(s.status is ServiceState.OK for s in (postgres, ollama))
    return HealthResponse(
        status=OverallState.OK if all_ok else OverallState.DEGRADED,
        version=__version__,
        services=services,
    )

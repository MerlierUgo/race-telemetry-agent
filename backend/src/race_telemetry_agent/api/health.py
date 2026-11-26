"""Routes de santé.

- `GET /health/live` : liveness, 200 tant que le process répond (healthcheck Docker).
- `GET /health`      : état détaillé de l'API et de ses dépendances (page d'état).
  Toujours 200 : une dépendance en panne est un état à afficher, pas une erreur de l'API.
"""

import asyncio
from enum import StrEnum
from functools import partial
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from race_telemetry_agent import __version__
from race_telemetry_agent.config import LLMProvider, Settings, get_settings
from race_telemetry_agent.services.health_checks import (
    CachedCheck,
    ServiceCheck,
    ServiceState,
    ServiceStatus,
    check_llm,
    check_postgres,
)

router = APIRouter(prefix="/health", tags=["health"])


class OverallState(StrEnum):
    OK = "ok"
    DEGRADED = "degraded"


class ServicesStatus(BaseModel):
    api: ServiceStatus
    postgres: ServiceStatus
    llm: ServiceStatus


class HealthResponse(BaseModel):
    status: OverallState
    version: str
    llm_provider: LLMProvider
    services: ServicesStatus


class LiveResponse(BaseModel):
    status: Literal["ok"] = "ok"


SettingsDep = Annotated[Settings, Depends(get_settings)]


def get_postgres_check(request: Request, settings: SettingsDep) -> ServiceCheck:
    return partial(check_postgres, request.app.state.engine, settings.health_check_timeout_s)


def get_llm_check(request: Request, settings: SettingsDep) -> ServiceCheck:
    cache: CachedCheck = request.app.state.llm_health_cache
    return partial(cache.get, partial(check_llm, settings))


@router.get("/live", response_model=LiveResponse)
async def live() -> LiveResponse:
    return LiveResponse()


@router.get("", response_model=HealthResponse)
async def health(
    settings: SettingsDep,
    postgres_check: Annotated[ServiceCheck, Depends(get_postgres_check)],
    llm_check: Annotated[ServiceCheck, Depends(get_llm_check)],
) -> HealthResponse:
    postgres, llm = await asyncio.gather(postgres_check(), llm_check())
    all_ok = all(s.status is ServiceState.OK for s in (postgres, llm))
    return HealthResponse(
        status=OverallState.OK if all_ok else OverallState.DEGRADED,
        version=__version__,
        llm_provider=settings.llm_provider,
        services=ServicesStatus(
            api=ServiceStatus(status=ServiceState.OK),
            postgres=postgres,
            llm=llm,
        ),
    )

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from functools import partial
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine

from race_telemetry_agent import main
from race_telemetry_agent.api.health import ServiceCheck, get_ollama_check, get_postgres_check
from race_telemetry_agent.config import Settings
from race_telemetry_agent.main import create_app
from race_telemetry_agent.services.health_checks import (
    ServiceState,
    ServiceStatus,
    check_ollama,
    check_postgres,
)

pytestmark = pytest.mark.anyio

OK = ServiceStatus(status=ServiceState.OK, latency_ms=1.0)
DOWN = ServiceStatus(status=ServiceState.DOWN, latency_ms=2.0, detail="boom")
DEGRADED = ServiceStatus(status=ServiceState.DEGRADED, latency_ms=3.0, detail="no model")


# --- Doublures ----------------------------------------------------------------------


class _FakeConnection:
    def __init__(self, delay_s: float) -> None:
        self.delay_s = delay_s

    async def execute(self, _statement: object) -> None:
        await asyncio.sleep(self.delay_s)


class _FakeEngine:
    """Imite la partie d'`AsyncEngine` utilisée : connect() et dispose()."""

    def __init__(self, *, fail: bool = False, delay_s: float = 0.0) -> None:
        self.fail = fail
        self.delay_s = delay_s
        self.disposed = False

    @asynccontextmanager
    async def connect(self) -> AsyncIterator[_FakeConnection]:
        if self.fail:
            raise OSError("connection refused")
        yield _FakeConnection(self.delay_s)

    async def dispose(self) -> None:
        self.disposed = True


def _engine(**kwargs: Any) -> AsyncEngine:
    return cast(AsyncEngine, _FakeEngine(**kwargs))


def _fixed(result: ServiceStatus) -> Callable[[], ServiceCheck]:
    async def run() -> ServiceStatus:
        return result

    return lambda: run


def _ollama_transport(models: list[str], status_code: int = 200) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/tags"
        return httpx.Response(status_code, json={"models": [{"name": m} for m in models]})

    return httpx.MockTransport(handler)


def _hanging_ollama_transport(delay_s: float) -> httpx.MockTransport:
    async def handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(delay_s)
        return httpx.Response(200, json={"models": []})

    return httpx.MockTransport(handler)


@asynccontextmanager
async def _running(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """Démarre le lifespan de l'app (ASGITransport ne le fait pas) et ouvre un client."""
    lifespan = cast(
        Callable[[FastAPI], AbstractAsyncContextManager[None]], app.router.lifespan_context
    )
    async with lifespan(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


def _app_with(settings: Settings, postgres: ServiceStatus, ollama: ServiceStatus) -> FastAPI:
    app = create_app(settings)
    app.dependency_overrides[get_postgres_check] = _fixed(postgres)
    app.dependency_overrides[get_ollama_check] = _fixed(ollama)
    return app


# --- Routes -------------------------------------------------------------------------


async def test_live_does_not_check_dependencies(settings: Settings) -> None:
    async with _running(_app_with(settings, postgres=DOWN, ollama=DOWN)) as client:
        response = await client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_health_all_services_ok(settings: Settings) -> None:
    async with _running(_app_with(settings, postgres=OK, ollama=OK)) as client:
        response = await client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["version"]
    assert {k: v["status"] for k, v in body["services"].items()} == {
        "api": "ok",
        "postgres": "ok",
        "ollama": "ok",
    }


@pytest.mark.parametrize(
    ("postgres", "ollama"),
    [(DOWN, OK), (OK, DOWN), (OK, DEGRADED), (DOWN, DOWN)],
)
async def test_health_degraded_but_still_200(
    settings: Settings, postgres: ServiceStatus, ollama: ServiceStatus
) -> None:
    async with _running(_app_with(settings, postgres=postgres, ollama=ollama)) as client:
        response = await client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "degraded"
    assert body["services"]["api"]["status"] == "ok"
    assert body["services"]["postgres"] == postgres.model_dump(mode="json")
    assert body["services"]["ollama"] == ollama.model_dump(mode="json")


async def test_health_answers_within_timeout_when_dependencies_hang(settings: Settings) -> None:
    """Postgres et Ollama ne répondent pas (blocage 30 s) : /health répond quand même,
    en ~timeout (vérifications en parallèle), avec les deux services `down`."""
    timeout_s = 0.3
    settings = settings.model_copy(update={"health_check_timeout_s": timeout_s})
    app = create_app(settings)
    # Ollama : vraie fonction de vérification, transport qui ne répond jamais à temps.
    app.dependency_overrides[get_ollama_check] = lambda: partial(
        check_ollama,
        str(settings.ollama_base_url),
        settings.ollama_model,
        timeout_s,
        transport=_hanging_ollama_transport(30),
    )

    async with _running(app) as client:
        # Postgres : vraie vérification (câblage par défaut), moteur qui bloque.
        app.state.engine = _engine(delay_s=30)
        start = time.perf_counter()
        response = await client.get("/health")
        elapsed = time.perf_counter() - start

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "degraded"
    for service in ("postgres", "ollama"):
        assert body["services"][service]["status"] == "down"
        assert "TimeoutError" in body["services"][service]["detail"]
    # Parallèle : ~1 x timeout, et non 2 x ; large marge pour les machines lentes.
    assert elapsed < 2 * timeout_s + 0.5


def test_default_health_timeout_is_two_seconds(settings: Settings) -> None:
    assert Settings.model_fields["health_check_timeout_s"].default == 2.0


# --- Lifespan -------------------------------------------------------------------------


async def test_engine_is_created_at_startup_and_disposed_at_shutdown(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _FakeEngine()
    monkeypatch.setattr(main, "create_engine", lambda _settings: fake)
    app = create_app(settings)

    async with _running(app) as client:
        assert app.state.engine is fake
        assert (await client.get("/health/live")).status_code == 200
        assert fake.disposed is False

    assert fake.disposed is True


# --- check_ollama ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("wanted", "available", "expected"),
    [
        ("qwen2.5:7b", ["qwen2.5:7b", "llama3.1:8b"], ServiceState.OK),
        ("mistral", ["mistral:latest"], ServiceState.OK),
        ("qwen2.5:7b", ["llama3.1:8b"], ServiceState.DEGRADED),
        ("qwen2.5:7b", [], ServiceState.DEGRADED),
    ],
)
async def test_check_ollama_model_presence(
    wanted: str, available: list[str], expected: ServiceState
) -> None:
    result = await check_ollama(
        "http://ollama.test", wanted, 1.0, transport=_ollama_transport(available)
    )

    assert result.status is expected
    assert result.latency_ms is not None


async def test_check_ollama_http_error_is_down() -> None:
    result = await check_ollama(
        "http://ollama.test", "m", 1.0, transport=_ollama_transport([], 500)
    )
    assert result.status is ServiceState.DOWN


async def test_check_ollama_unreachable_is_down() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    result = await check_ollama(
        "http://ollama.test", "m", 1.0, transport=httpx.MockTransport(handler)
    )

    assert result.status is ServiceState.DOWN
    assert result.detail is not None and "ConnectError" in result.detail


async def test_check_ollama_total_duration_is_bounded() -> None:
    start = time.perf_counter()
    result = await check_ollama(
        "http://ollama.test", "m", 0.1, transport=_hanging_ollama_transport(30)
    )

    assert result.status is ServiceState.DOWN
    assert time.perf_counter() - start < 1.0


# --- check_postgres ----------------------------------------------------------------


async def test_check_postgres_ok() -> None:
    result = await check_postgres(_engine(), 1.0)
    assert result.status is ServiceState.OK


async def test_check_postgres_connection_error_is_down() -> None:
    result = await check_postgres(_engine(fail=True), 1.0)

    assert result.status is ServiceState.DOWN
    assert result.detail is not None and "OSError" in result.detail


async def test_check_postgres_timeout_is_down() -> None:
    result = await check_postgres(_engine(delay_s=30), 0.05)

    assert result.status is ServiceState.DOWN
    assert result.detail is not None and "TimeoutError" in result.detail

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
from race_telemetry_agent.api.health import get_llm_check, get_postgres_check
from race_telemetry_agent.config import Settings
from race_telemetry_agent.main import create_app
from race_telemetry_agent.services.health_checks import (
    CachedCheck,
    ServiceCheck,
    ServiceState,
    ServiceStatus,
    check_azure_openai,
    check_llm,
    check_mistral,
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


def _json_transport(
    payload: object,
    status_code: int = 200,
    expect_path: str | None = None,
    seen: list[httpx.Request] | None = None,
) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if expect_path is not None:
            assert request.url.path == expect_path
        return httpx.Response(status_code, json=payload)

    return httpx.MockTransport(handler)


def _hanging_transport(delay_s: float) -> httpx.MockTransport:
    async def handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(delay_s)
        return httpx.Response(200, json={})

    return httpx.MockTransport(handler)


def _mistral_models(*ids: str) -> dict[str, object]:
    return {"object": "list", "data": [{"id": i} for i in ids]}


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


def _app_with(settings: Settings, postgres: ServiceStatus, llm: ServiceStatus) -> FastAPI:
    app = create_app(settings)
    app.dependency_overrides[get_postgres_check] = _fixed(postgres)
    app.dependency_overrides[get_llm_check] = _fixed(llm)
    return app


def _secret(settings: Settings) -> str:
    assert settings.mistral_api_key is not None
    return settings.mistral_api_key.get_secret_value()


# --- Routes -------------------------------------------------------------------------


async def test_live_does_not_check_dependencies(settings: Settings) -> None:
    async with _running(_app_with(settings, postgres=DOWN, llm=DOWN)) as client:
        response = await client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_health_all_services_ok(settings: Settings) -> None:
    async with _running(_app_with(settings, postgres=OK, llm=OK)) as client:
        response = await client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["version"]
    assert body["llm_provider"] == "mistral"
    assert {k: v["status"] for k, v in body["services"].items()} == {
        "api": "ok",
        "postgres": "ok",
        "llm": "ok",
    }


@pytest.mark.parametrize(
    ("postgres", "llm"),
    [(DOWN, OK), (OK, DOWN), (OK, DEGRADED), (DOWN, DOWN)],
)
async def test_health_degraded_but_still_200(
    settings: Settings, postgres: ServiceStatus, llm: ServiceStatus
) -> None:
    async with _running(_app_with(settings, postgres=postgres, llm=llm)) as client:
        response = await client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "degraded"
    assert body["services"]["api"]["status"] == "ok"
    assert body["services"]["postgres"] == postgres.model_dump(mode="json")
    assert body["services"]["llm"] == llm.model_dump(mode="json")


async def test_health_answers_within_timeout_when_dependencies_hang(settings: Settings) -> None:
    """Postgres et le LLM ne répondent pas (blocage 30 s) : /health répond quand même,
    en ~timeout (vérifications en parallèle), avec les deux services `down`."""
    timeout_s = 0.3
    settings = settings.model_copy(update={"health_check_timeout_s": timeout_s})
    app = create_app(settings)
    # LLM : vraie vérification Mistral, transport qui ne répond jamais à temps.
    app.dependency_overrides[get_llm_check] = lambda: partial(
        check_llm, settings, transport=_hanging_transport(30)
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
    for service in ("postgres", "llm"):
        assert body["services"][service]["status"] == "down"
        assert "TimeoutError" in body["services"][service]["detail"]
    # Parallèle : ~1 x timeout, et non 2 x ; large marge pour les machines lentes.
    assert elapsed < 2 * timeout_s + 0.5


async def test_api_key_never_leaks_in_response_or_logs(
    settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    """Clé refusée par Mistral (401) : ni la réponse /health ni les logs JSON (stdout)
    ne contiennent la clé, alors qu'elle a bien été envoyée dans l'en-tête."""
    seen: list[httpx.Request] = []
    app = create_app(settings)  # configure les logs JSON sur le stdout capturé
    app.dependency_overrides[get_llm_check] = lambda: partial(
        check_llm,
        settings,
        transport=_json_transport({"message": "Unauthorized"}, status_code=401, seen=seen),
    )

    async with _running(app) as client:
        app.state.engine = _engine()
        response = await client.get("/health")

    key = _secret(settings)
    assert seen[0].headers["Authorization"] == f"Bearer {key}"
    assert response.json()["services"]["llm"]["detail"] == "Authentification refusée (HTTP 401)"
    assert key not in response.text
    logs = capsys.readouterr().out
    assert "health.mistral.auth_refused" in logs
    assert key not in logs


async def test_default_llm_check_is_wired_to_settings_and_cached(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sans override : /health appelle check_llm avec les Settings de l'app, via le cache."""
    calls: list[Settings] = []

    async def fake_check_llm(s: Settings) -> ServiceStatus:
        calls.append(s)
        return OK

    monkeypatch.setattr("race_telemetry_agent.api.health.check_llm", fake_check_llm)
    app = create_app(settings)
    app.dependency_overrides[get_postgres_check] = _fixed(OK)

    async with _running(app) as client:
        for _ in range(3):
            assert (await client.get("/health")).json()["services"]["llm"]["status"] == "ok"

    assert calls == [settings]  # 3 requêtes, 1 seul appel réel (TTL 60 s)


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


# --- check_mistral ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("available", "expected"),
    [
        (("mistral-small-latest", "mistral-large-latest"), ServiceState.OK),
        (("mistral-large-latest",), ServiceState.DEGRADED),
        ((), ServiceState.DEGRADED),
    ],
)
async def test_check_mistral_model_availability(
    available: tuple[str, ...], expected: ServiceState
) -> None:
    seen: list[httpx.Request] = []
    transport = _json_transport(_mistral_models(*available), seen=seen)

    result = await check_mistral(
        "https://api.mistral.test/v1", "k", "mistral-small-latest", 1.0, transport=transport
    )

    assert result.status is expected
    assert seen[0].url.path == "/v1/models"
    assert seen[0].method == "GET"


@pytest.mark.parametrize(
    ("status_code", "detail"),
    [
        (401, "Authentification refusée (HTTP 401)"),
        (403, "Authentification refusée (HTTP 403)"),
        (429, "Erreur HTTP 429"),
        (500, "Erreur HTTP 500"),
    ],
)
async def test_check_mistral_http_errors_are_down(status_code: int, detail: str) -> None:
    result = await check_mistral(
        "https://api.mistral.test/v1",
        "k",
        "m",
        1.0,
        transport=_json_transport({}, status_code=status_code),
    )

    assert result.status is ServiceState.DOWN
    assert result.detail == detail


async def test_check_mistral_invalid_json_is_down() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text="<html>"))

    result = await check_mistral("https://api.mistral.test/v1", "k", "m", 1.0, transport=transport)

    assert result.status is ServiceState.DOWN
    assert result.detail == "Réponse invalide (JSON attendu)"


async def test_check_mistral_total_duration_is_bounded() -> None:
    start = time.perf_counter()
    result = await check_mistral(
        "https://api.mistral.test/v1", "k", "m", 0.1, transport=_hanging_transport(30)
    )

    assert result.status is ServiceState.DOWN
    assert time.perf_counter() - start < 1.0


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
    transport = _json_transport(
        {"models": [{"name": m} for m in available]}, expect_path="/api/tags"
    )

    result = await check_ollama("http://ollama.test", wanted, 1.0, transport=transport)

    assert result.status is expected
    assert result.latency_ms is not None


async def test_check_ollama_unreachable_is_down() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    result = await check_ollama(
        "http://ollama.test", "m", 1.0, transport=httpx.MockTransport(handler)
    )

    assert result.status is ServiceState.DOWN
    assert result.detail == "Injoignable (ConnectError)"


# --- check_azure_openai ---------------------------------------------------------------


async def test_check_azure_openai_sends_key_and_version() -> None:
    seen: list[httpx.Request] = []

    result = await check_azure_openai(
        "https://example.openai.azure.test",
        "azure-secret",
        "2024-10-21",
        1.0,
        transport=_json_transport({"data": []}, seen=seen),
    )

    assert result.status is ServiceState.OK
    assert seen[0].url.path == "/openai/models"
    assert seen[0].url.params["api-version"] == "2024-10-21"
    assert seen[0].headers["api-key"] == "azure-secret"


async def test_check_azure_openai_auth_refused_is_down() -> None:
    result = await check_azure_openai(
        "https://example.openai.azure.test",
        "bad",
        "2024-10-21",
        1.0,
        transport=_json_transport({}, status_code=401),
    )

    assert result.status is ServiceState.DOWN


# --- check_llm : aiguillage selon LLM_PROVIDER -----------------------------------------


async def test_check_llm_dispatches_to_mistral(settings: Settings) -> None:
    seen: list[httpx.Request] = []
    transport = _json_transport(_mistral_models("mistral-small-latest"), seen=seen)

    result = await check_llm(settings, transport=transport)

    assert result.status is ServiceState.OK
    assert seen[0].url.host == "api.mistral.ai"
    assert seen[0].headers["Authorization"] == f"Bearer {_secret(settings)}"


async def test_check_llm_dispatches_to_ollama(settings: Settings) -> None:
    ollama = settings.model_copy(
        update={
            "llm_provider": "ollama",
            "ollama_base_url": "http://ollama:11434",
            "ollama_model": "qwen2.5:7b",
        }
    )
    transport = _json_transport({"models": [{"name": "qwen2.5:7b"}]}, expect_path="/api/tags")

    assert (await check_llm(ollama, transport=transport)).status is ServiceState.OK


async def test_check_llm_dispatches_to_azure_openai(settings: Settings) -> None:
    azure = Settings(
        database_url=settings.database_url,
        llm_provider="azure_openai",
        azure_openai_endpoint="https://example.openai.azure.test",  # type: ignore[arg-type]
        azure_openai_api_key="azure-secret",  # type: ignore[arg-type]
        azure_openai_deployment="gpt-test",
        azure_openai_api_version="2024-10-21",
        _env_file=None,
    )
    transport = _json_transport({"data": []}, expect_path="/openai/models")

    assert (await check_llm(azure, transport=transport)).status is ServiceState.OK


# --- CachedCheck ----------------------------------------------------------------------


class _Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _counting_check(calls: list[int], states: list[ServiceState] | None = None) -> ServiceCheck:
    """Vérification qui compte ses appels ; renvoie `states[i]` au i-ème appel (ok par défaut)."""

    async def check() -> ServiceStatus:
        calls.append(1)
        await asyncio.sleep(0)
        state = states[len(calls) - 1] if states else ServiceState.OK
        return ServiceStatus(status=state, detail=str(len(calls)))

    return check


async def test_cached_check_keeps_success_until_ttl_expires() -> None:
    clock = _Clock()
    calls: list[int] = []
    cache = CachedCheck(ttl_s=60, failure_ttl_s=10, clock=clock)
    check = _counting_check(calls)

    first = await cache.get(check)
    clock.now = 59.9
    assert await cache.get(check) is first
    clock.now = 60.0
    second = await cache.get(check)

    assert len(calls) == 2
    assert second.detail == "2"


@pytest.mark.parametrize("failure", [ServiceState.DOWN, ServiceState.DEGRADED])
async def test_cached_check_keeps_failure_only_for_failure_ttl(failure: ServiceState) -> None:
    """Coupure brève : l'échec n'est gardé que 10 s, puis la reprise est vue et gardée 60 s."""
    clock = _Clock()
    calls: list[int] = []
    cache = CachedCheck(ttl_s=60, failure_ttl_s=10, clock=clock)
    check = _counting_check(calls, states=[failure, ServiceState.OK])

    assert (await cache.get(check)).status is failure
    clock.now = 9.9
    assert (await cache.get(check)).status is failure  # échec encore en cache
    clock.now = 10.0
    assert (await cache.get(check)).status is ServiceState.OK  # revérifié après 10 s
    clock.now = 69.9
    assert (await cache.get(check)).status is ServiceState.OK  # succès gardé 60 s

    assert len(calls) == 2


async def test_cached_check_with_zero_ttl_always_calls() -> None:
    calls: list[int] = []
    cache = CachedCheck(ttl_s=0, failure_ttl_s=0)

    for _ in range(3):
        await cache.get(_counting_check(calls))

    assert len(calls) == 3


async def test_cached_check_makes_a_single_call_under_concurrency() -> None:
    calls: list[int] = []
    cache = CachedCheck(ttl_s=60, failure_ttl_s=10)
    check = _counting_check(calls)

    results = await asyncio.gather(*(cache.get(check) for _ in range(5)))

    assert len(calls) == 1
    assert len({id(r) for r in results}) == 1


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

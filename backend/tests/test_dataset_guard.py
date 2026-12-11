"""Garde `dataset_info` au démarrage : pas de données réelles avec un fournisseur non autorisé."""

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from race_telemetry_agent.config import Settings
from race_telemetry_agent.main import create_app
from race_telemetry_agent.services.dataset_guard import DatasetGuardError, verify_dataset

pytestmark = pytest.mark.anyio

SECRET = "mot-de-passe-secret-zq"


class FakeEngine:
    """Moteur minimal : `connect()` renvoie une connexion dont `execute` rend `rows`."""

    def __init__(self, rows: list[tuple[str]] | None = None, error: Exception | None = None):
        self.rows, self.error, self.queries = rows or [], error, 0

    def connect(self) -> "FakeEngine":
        return self

    async def __aenter__(self) -> "FakeEngine":
        if self.error:
            raise self.error
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def execute(self, *_: object) -> Any:
        self.queries += 1
        result = MagicMock()
        result.all.return_value = self.rows
        return result


def _settings(provider: str, **extra: Any) -> Settings:
    base: dict[str, Any] = {
        "database_url": "postgresql+psycopg://user:pwd@localhost:5432/db",
        "llm_provider": provider,
        "_env_file": None,
    }
    if provider == "mistral":
        base |= {"mistral_api_key": "sk-test", "mistral_model": "m"}
    else:
        base |= {"ollama_base_url": "http://ollama:11434", "ollama_model": "q"}
    return Settings(**(base | extra))


async def test_allowed_provider_skips_the_database_entirely() -> None:
    engine = FakeEngine(rows=[("real",)])
    await verify_dataset(engine, _settings("ollama"))  # type: ignore[arg-type]
    assert engine.queries == 0


@pytest.mark.parametrize("rows", [[], [("synthetic",)]])
async def test_unauthorized_provider_accepts_synthetic_or_empty_data(
    rows: list[tuple[str]],
) -> None:
    await verify_dataset(FakeEngine(rows=rows), _settings("mistral"))  # type: ignore[arg-type]


async def test_unauthorized_provider_refuses_real_data() -> None:
    with pytest.raises(DatasetGuardError, match="données réelles") as error:
        await verify_dataset(FakeEngine(rows=[("real",)]), _settings("mistral"))  # type: ignore[arg-type]
    assert "mistral" in str(error.value)


async def test_unreadable_dataset_info_fails_closed_without_leaking_details() -> None:
    failure = OperationalError("SELECT", {}, Exception(f"password {SECRET} refused"))
    with pytest.raises(DatasetGuardError, match="OperationalError") as error:
        await verify_dataset(FakeEngine(error=failure), _settings("mistral"))  # type: ignore[arg-type]
    assert SECRET not in str(error.value)


async def test_application_refuses_to_start_and_disposes_the_engine(
    monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    monkeypatch.setattr(
        "race_telemetry_agent.main.verify_dataset",
        AsyncMock(side_effect=DatasetGuardError("démarrage refusé")),
    )
    disposed = AsyncMock()
    monkeypatch.setattr("race_telemetry_agent.main.create_engine", lambda _: _Engine(disposed))
    app = create_app(settings)
    with pytest.raises(DatasetGuardError):
        async with app.router.lifespan_context(app):
            pytest.fail("le démarrage aurait dû être refusé")
    disposed.assert_awaited_once()


class _Engine:
    def __init__(self, dispose: AsyncMock) -> None:
        self.dispose = dispose


def test_real_data_stack_requires_an_allowed_provider_from_the_configuration() -> None:
    with pytest.raises(ValidationError, match="REQUIRE_REAL_DATA_ALLOWED"):
        _settings("mistral", require_real_data_allowed=True)
    assert _settings("ollama", require_real_data_allowed=True).real_data_allowed
    assert not _settings("mistral").require_real_data_allowed

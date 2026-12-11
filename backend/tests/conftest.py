from collections.abc import Iterator
from unittest.mock import AsyncMock

import pytest

from race_telemetry_agent.config import Settings, get_settings

# Toutes les variables lues par Settings : neutralisées pour isoler les tests du poste.
ENV_VARS = (
    "DATABASE_URL",
    "LOG_LEVEL",
    "REQUIRE_REAL_DATA_ALLOWED",
    "LLM_PROVIDER",
    "MISTRAL_API_KEY",
    "MISTRAL_MODEL",
    "MISTRAL_BASE_URL",
    "OLLAMA_BASE_URL",
    "OLLAMA_MODEL",
    "AZURE_OPENAI_ENDPOINT",
    "AZURE_OPENAI_API_KEY",
    "AZURE_OPENAI_DEPLOYMENT",
    "AZURE_OPENAI_API_VERSION",
    "HEALTH_CHECK_TIMEOUT_S",
    "LLM_HEALTH_CACHE_TTL_S",
    "LLM_HEALTH_CACHE_FAILURE_TTL_S",
    # Amorçage et migrations (BootstrapSettings, MigrationSettings)
    "BOOTSTRAP_DATABASE_URL",
    "MIGRATIONS_DATABASE_URL",
    "TELEMETRY_OWNER_PASSWORD",
    "TELEMETRY_READER_PASSWORD",
    "AGENT_STATE_WRITER_PASSWORD",
    "TELEMETRY_READER_STATEMENT_TIMEOUT_MS",
)


@pytest.fixture(autouse=True)
def _isolated_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[None]:
    """Chaque test démarre sans variables d'env du poste ni `.env` du repo."""
    for var in ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.chdir(tmp_path_factory.mktemp("cwd"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _no_dataset_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """Le démarrage de l'application ne lit pas la base dans les tests d'API (la garde a ses
    propres tests, `test_dataset_guard.py`)."""
    monkeypatch.setattr("race_telemetry_agent.main.verify_dataset", AsyncMock())


@pytest.fixture
def settings() -> Settings:
    """Paramètres de test : fournisseur Mistral, avec une clé sentinelle qui ne doit
    jamais apparaître dans une réponse HTTP ni dans un log."""
    return Settings(
        database_url="postgresql+psycopg://user:pwd@localhost:5432/db",  # type: ignore[arg-type]
        llm_provider="mistral",
        mistral_api_key="sk-test-NE-DOIT-JAMAIS-FUIR-42",  # type: ignore[arg-type]
        mistral_model="mistral-small-latest",
        log_level="INFO",
        _env_file=None,
    )


@pytest.fixture
def anyio_backend() -> str:
    """Tests async exécutés via le plugin pytest d'anyio, sur asyncio uniquement."""
    return "asyncio"

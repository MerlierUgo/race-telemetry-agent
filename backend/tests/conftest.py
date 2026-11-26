from collections.abc import Iterator

import pytest

from race_telemetry_agent.config import Settings, get_settings

ENV_VARS = ("DATABASE_URL", "OLLAMA_BASE_URL", "OLLAMA_MODEL", "LOG_LEVEL")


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


@pytest.fixture
def settings() -> Settings:
    return Settings(
        database_url="postgresql+psycopg://user:pwd@localhost:5432/db",  # type: ignore[arg-type]
        ollama_base_url="http://ollama.test:11434",  # type: ignore[arg-type]
        ollama_model="qwen2.5:7b",
        log_level="INFO",
        _env_file=None,
    )


@pytest.fixture
def anyio_backend() -> str:
    """Tests async exécutés via le plugin pytest d'anyio, sur asyncio uniquement."""
    return "asyncio"

from pathlib import Path

import pytest
from pydantic import ValidationError

from race_telemetry_agent.config import Settings, get_settings

VALID_ENV = {
    "DATABASE_URL": "postgresql+psycopg://u:p@db:5432/telemetry",
    "OLLAMA_BASE_URL": "http://host.docker.internal:11434",
    "OLLAMA_MODEL": "qwen2.5:7b",
}


def _set_env(monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> None:
    for key, value in env.items():
        monkeypatch.setenv(key, value)


def test_loads_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch, {**VALID_ENV, "LOG_LEVEL": "DEBUG"})

    settings = get_settings()

    assert str(settings.database_url) == VALID_ENV["DATABASE_URL"]
    assert settings.ollama_base_url.host == "host.docker.internal"
    assert settings.ollama_model == "qwen2.5:7b"
    assert settings.log_level == "DEBUG"


def test_log_level_defaults_to_info(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch, VALID_ENV)
    assert get_settings().log_level == "INFO"


def test_loads_from_dotenv_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dotenv = "\n".join(f"{k}={v}" for k, v in VALID_ENV.items())
    (tmp_path / ".env").write_text(dotenv, encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert get_settings().ollama_model == "qwen2.5:7b"


def test_environment_overrides_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".env").write_text("OLLAMA_MODEL=from-file\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    _set_env(monkeypatch, {**VALID_ENV, "OLLAMA_MODEL": "from-env"})

    assert get_settings().ollama_model == "from-env"


@pytest.mark.parametrize("missing", ["DATABASE_URL", "OLLAMA_BASE_URL", "OLLAMA_MODEL"])
def test_missing_required_variable_fails(monkeypatch: pytest.MonkeyPatch, missing: str) -> None:
    _set_env(monkeypatch, {k: v for k, v in VALID_ENV.items() if k != missing})

    with pytest.raises(ValidationError, match=missing.lower()):
        Settings()


@pytest.mark.parametrize(
    ("var", "value"),
    [
        ("LOG_LEVEL", "VERBOSE"),
        ("DATABASE_URL", "mysql://u:p@db/x"),
        ("OLLAMA_BASE_URL", "not-a-url"),
    ],
)
def test_invalid_value_fails(monkeypatch: pytest.MonkeyPatch, var: str, value: str) -> None:
    _set_env(monkeypatch, {**VALID_ENV, var: value})

    with pytest.raises(ValidationError):
        Settings()


def test_get_settings_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch, VALID_ENV)
    assert get_settings() is get_settings()

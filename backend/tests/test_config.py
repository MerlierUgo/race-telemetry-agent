from pathlib import Path

import pytest
from pydantic import ValidationError

from race_telemetry_agent.config import Settings, get_settings

FAKE_MISTRAL_KEY = "sk-test-config-NE-DOIT-JAMAIS-FUIR"

VALID_ENV = {
    "DATABASE_URL": "postgresql+psycopg://u:p@db:5432/telemetry",
    "LLM_PROVIDER": "mistral",
    "MISTRAL_API_KEY": FAKE_MISTRAL_KEY,
    "MISTRAL_MODEL": "mistral-small-latest",
}

PROVIDER_ENV = {
    "mistral": {"MISTRAL_API_KEY": FAKE_MISTRAL_KEY, "MISTRAL_MODEL": "mistral-small-latest"},
    "ollama": {"OLLAMA_BASE_URL": "http://ollama:11434", "OLLAMA_MODEL": "qwen2.5:7b"},
    "azure_openai": {
        "AZURE_OPENAI_ENDPOINT": "https://example.openai.azure.com",
        "AZURE_OPENAI_API_KEY": "azure-secret",
        "AZURE_OPENAI_DEPLOYMENT": "gpt-test",
        "AZURE_OPENAI_API_VERSION": "2024-10-21",
    },
}


def _set_env(monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> None:
    for key, value in env.items():
        monkeypatch.setenv(key, value)


def _provider_env(provider: str) -> dict[str, str]:
    return {
        "DATABASE_URL": VALID_ENV["DATABASE_URL"],
        "LLM_PROVIDER": provider,
        **PROVIDER_ENV[provider],
    }


# --- Chargement ---------------------------------------------------------------------


def test_loads_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch, {**VALID_ENV, "LOG_LEVEL": "DEBUG"})

    settings = get_settings()

    assert str(settings.database_url) == VALID_ENV["DATABASE_URL"]
    assert settings.llm_provider == "mistral"
    assert settings.mistral_model == "mistral-small-latest"
    assert settings.mistral_api_key is not None
    assert settings.mistral_api_key.get_secret_value() == FAKE_MISTRAL_KEY
    assert str(settings.mistral_base_url) == "https://api.mistral.ai/v1"
    assert settings.log_level == "DEBUG"


def test_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch, VALID_ENV)

    settings = get_settings()

    assert settings.log_level == "INFO"
    assert settings.health_check_timeout_s == 2.0
    assert settings.llm_health_cache_ttl_s == 60.0
    assert settings.llm_health_cache_failure_ttl_s == 10.0


def test_loads_from_dotenv_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dotenv = "\n".join(f"{k}={v}" for k, v in VALID_ENV.items())
    (tmp_path / ".env").write_text(dotenv, encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    assert get_settings().mistral_model == "mistral-small-latest"


def test_environment_overrides_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".env").write_text("MISTRAL_MODEL=from-file\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    _set_env(monkeypatch, {**VALID_ENV, "MISTRAL_MODEL": "from-env"})

    assert get_settings().mistral_model == "from-env"


def test_get_settings_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch, VALID_ENV)
    assert get_settings() is get_settings()


# --- Validation -------------------------------------------------------------------------


@pytest.mark.parametrize("missing", ["DATABASE_URL", "LLM_PROVIDER"])
def test_missing_required_variable_fails(monkeypatch: pytest.MonkeyPatch, missing: str) -> None:
    _set_env(monkeypatch, {k: v for k, v in VALID_ENV.items() if k != missing})

    with pytest.raises(ValidationError, match=missing.lower()):
        Settings()


@pytest.mark.parametrize(
    ("var", "value"),
    [
        ("LOG_LEVEL", "VERBOSE"),
        ("DATABASE_URL", "mysql://u:p@db/x"),
        ("LLM_PROVIDER", "openai"),
        ("MISTRAL_BASE_URL", "not-a-url"),
    ],
)
def test_invalid_value_fails(monkeypatch: pytest.MonkeyPatch, var: str, value: str) -> None:
    _set_env(monkeypatch, {**VALID_ENV, var: value})

    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.parametrize("provider", sorted(PROVIDER_ENV))
def test_each_provider_loads_with_only_its_own_settings(
    monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    _set_env(monkeypatch, _provider_env(provider))

    assert Settings().llm_provider == provider


@pytest.mark.parametrize(
    ("provider", "missing"),
    [(p, var) for p, env in sorted(PROVIDER_ENV.items()) for var in env],
)
def test_provider_specific_variable_is_required(
    monkeypatch: pytest.MonkeyPatch, provider: str, missing: str
) -> None:
    _set_env(monkeypatch, {k: v for k, v in _provider_env(provider).items() if k != missing})

    with pytest.raises(ValidationError, match=missing):
        Settings()


def test_empty_mistral_key_counts_as_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """`.env.example` contient `MISTRAL_API_KEY=` (vide) : ce n'est pas une clé valide."""
    _set_env(monkeypatch, {**VALID_ENV, "MISTRAL_API_KEY": ""})

    with pytest.raises(ValidationError, match="MISTRAL_API_KEY"):
        Settings()


# --- Secrets et règle données réelles ---------------------------------------------------


def test_api_keys_are_masked_everywhere(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_env(monkeypatch, VALID_ENV)
    settings = Settings()

    for rendering in (repr(settings), str(settings), settings.model_dump_json()):
        assert FAKE_MISTRAL_KEY not in rendering


def test_validation_errors_never_show_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    """Config Azure incomplète : l'erreur nomme la variable manquante sans afficher
    les valeurs reçues (clé API, mot de passe de DATABASE_URL)."""
    env = _provider_env("azure_openai")
    del env["AZURE_OPENAI_DEPLOYMENT"]
    _set_env(monkeypatch, env)

    with pytest.raises(ValidationError) as excinfo:
        Settings()

    message = str(excinfo.value)
    assert "AZURE_OPENAI_DEPLOYMENT" in message
    assert "azure-secret" not in message
    assert "u:p@db" not in message


def test_empty_variables_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    """docker-compose transmet les variables des autres fournisseurs vides : sans effet."""
    _set_env(monkeypatch, {**VALID_ENV, "AZURE_OPENAI_ENDPOINT": "", "OLLAMA_BASE_URL": ""})

    settings = Settings()

    assert settings.azure_openai_endpoint is None
    assert settings.ollama_base_url is None


@pytest.mark.parametrize(
    ("provider", "allowed"),
    [("mistral", False), ("ollama", True), ("azure_openai", True)],
)
def test_real_data_allowed_only_for_non_training_providers(
    monkeypatch: pytest.MonkeyPatch, provider: str, allowed: bool
) -> None:
    _set_env(monkeypatch, _provider_env(provider))

    assert Settings().real_data_allowed is allowed

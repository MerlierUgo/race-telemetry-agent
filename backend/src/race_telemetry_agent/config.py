"""Configuration applicative, chargée exclusivement depuis l'environnement (et `.env`)."""

from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, HttpUrl, PostgresDsn, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
LLMProvider = Literal["mistral", "ollama", "azure_openai"]

# Fournisseurs qui garantissent que les données envoyées ne servent pas à l'entraînement :
# seuls ceux-ci sont autorisés avec les données réelles (voir CLAUDE.md, règle Données).
REAL_DATA_ALLOWED_PROVIDERS: frozenset[LLMProvider] = frozenset({"ollama", "azure_openai"})

# Champs obligatoires selon le fournisseur choisi.
_REQUIRED_BY_PROVIDER: dict[LLMProvider, tuple[str, ...]] = {
    "mistral": ("mistral_api_key", "mistral_model"),
    "ollama": ("ollama_base_url", "ollama_model"),
    "azure_openai": (
        "azure_openai_endpoint",
        "azure_openai_api_key",
        "azure_openai_deployment",
        "azure_openai_api_version",
    ),
}


class Settings(BaseSettings):
    """Paramètres du backend.

    Pas de valeur par défaut pour les réglages critiques : une variable manquante doit faire
    échouer le démarrage plutôt que pointer silencieusement au mauvais endroit.
    Les secrets sont des `SecretStr` : masqués dans repr/str/logs, lus via `.get_secret_value()`.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        # Variable vide (ex. `AZURE_OPENAI_ENDPOINT=` transmis par docker-compose) = non définie.
        env_ignore_empty=True,
        # Les erreurs de validation n'affichent jamais les valeurs reçues (clés API, mots de
        # passe dans DATABASE_URL...) : elles finiraient en clair dans les logs.
        hide_input_in_errors=True,
    )

    database_url: PostgresDsn = Field(description="URL SQLAlchemy (postgresql+psycopg://...)")
    log_level: LogLevel = Field(default="INFO", description="Niveau de log")

    # --- LLM -------------------------------------------------------------------------
    llm_provider: LLMProvider = Field(description="Fournisseur LLM actif")

    mistral_api_key: SecretStr | None = Field(default=None, description="Clé API Mistral")
    mistral_model: str | None = Field(default=None, min_length=1, description="Modèle Mistral")
    mistral_base_url: HttpUrl = Field(
        default=HttpUrl("https://api.mistral.ai/v1"), description="URL de l'API Mistral"
    )

    ollama_base_url: HttpUrl | None = Field(default=None, description="URL de l'API Ollama")
    ollama_model: str | None = Field(default=None, min_length=1, description="Modèle Ollama")

    azure_openai_endpoint: HttpUrl | None = Field(default=None, description="Endpoint Azure")
    azure_openai_api_key: SecretStr | None = Field(default=None, description="Clé Azure OpenAI")
    azure_openai_deployment: str | None = Field(default=None, min_length=1)
    azure_openai_api_version: str | None = Field(default=None, min_length=1)

    # Pile « données réelles » : exige un fournisseur autorisé dès la configuration, avant même
    # que la base ne contienne des données (la garde `dataset_info` couvre le reste).
    require_real_data_allowed: bool = Field(
        default=False,
        description="Refuse de démarrer si le fournisseur LLM n'est pas autorisé avec des "
        "données réelles (ollama ou azure_openai)",
    )

    # --- /health -----------------------------------------------------------------------
    health_check_timeout_s: float = Field(
        default=2.0, gt=0, description="Timeout de chaque vérification de /health"
    )
    llm_health_cache_ttl_s: float = Field(
        default=60.0,
        ge=0,
        description="Durée de mise en cache d'une vérification LLM RÉUSSIE (évite d'appeler une "
        "API externe à chaque rafraîchissement de la page d'état ; 0 = pas de cache)",
    )
    llm_health_cache_failure_ttl_s: float = Field(
        default=10.0,
        ge=0,
        description="Durée de mise en cache d'une vérification LLM en ÉCHEC (courte : une "
        "coupure brève ne doit pas rester affichée longtemps ; 0 = pas de cache)",
    )

    @model_validator(mode="after")
    def _check_provider_settings(self) -> Self:
        missing = [
            name
            for name in _REQUIRED_BY_PROVIDER[self.llm_provider]
            if not _is_set(getattr(self, name))
        ]
        if missing:
            names = ", ".join(m.upper() for m in missing)
            raise ValueError(f"LLM_PROVIDER={self.llm_provider} exige : {names}")
        if self.require_real_data_allowed and not self.real_data_allowed:
            raise ValueError(
                "REQUIRE_REAL_DATA_ALLOWED=true exige LLM_PROVIDER=ollama ou azure_openai"
            )
        return self

    @property
    def real_data_allowed(self) -> bool:
        """Les données réelles ne peuvent être utilisées qu'avec un fournisseur qui
        n'entraîne pas ses modèles sur les données reçues (Ollama local, Azure OpenAI)."""
        return self.llm_provider in REAL_DATA_ALLOWED_PROVIDERS


def _is_set(value: object) -> bool:
    if value is None:
        return False
    if isinstance(value, SecretStr):
        return bool(value.get_secret_value())
    return bool(str(value))


@lru_cache
def get_settings() -> Settings:
    """Renvoie les paramètres, lus une seule fois par processus."""
    return Settings()

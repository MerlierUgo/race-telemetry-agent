"""Configuration applicative, chargée exclusivement depuis l'environnement (et `.env`)."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, HttpUrl, PostgresDsn
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Settings(BaseSettings):
    """Paramètres du backend.

    Aucune valeur par défaut pour les URLs de services : une variable manquante
    doit faire échouer le démarrage plutôt que pointer silencieusement au mauvais endroit.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    database_url: PostgresDsn = Field(description="URL SQLAlchemy (postgresql+psycopg://...)")
    ollama_base_url: HttpUrl = Field(description="URL de l'API Ollama")
    ollama_model: str = Field(min_length=1, description="Modèle Ollama attendu")
    log_level: LogLevel = Field(default="INFO", description="Niveau de log")

    health_check_timeout_s: float = Field(
        default=2.0, gt=0, description="Timeout de chaque vérification de /health"
    )


@lru_cache
def get_settings() -> Settings:
    """Renvoie les paramètres, lus une seule fois par processus."""
    return Settings()

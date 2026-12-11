"""Garde au démarrage : des données réelles n'atteignent jamais un fournisseur LLM non autorisé.

La table `dataset_info` dit si la base contient des données synthétiques ou réelles. Avec un
fournisseur autorisé (`ollama`, `azure_openai`), rien à vérifier : aucune requête n'est faite.
Sinon la nature des données est lue ; en cas de doute (base injoignable, table absente), le
backend refuse de démarrer plutôt que de supposer des données synthétiques.
"""

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from race_telemetry_agent.config import Settings


class DatasetGuardError(RuntimeError):
    """Démarrage refusé. Le message ne contient aucune valeur de la base ni aucun secret."""


async def verify_dataset(engine: AsyncEngine, settings: Settings) -> None:
    if settings.real_data_allowed:
        return
    try:
        async with engine.connect() as connection:
            rows = (
                await connection.execute(text("SELECT source FROM telemetry.dataset_info"))
            ).all()
    except (SQLAlchemyError, OSError) as error:
        raise DatasetGuardError(
            "démarrage refusé : la nature des données (dataset_info) n'a pas pu être lue "
            f"({type(error).__name__})"
        ) from None
    if any(row[0] == "real" for row in rows):
        raise DatasetGuardError(
            "démarrage refusé : la base contient des données réelles, interdites avec "
            f"LLM_PROVIDER={settings.llm_provider} (seuls ollama et azure_openai sont autorisés)"
        )

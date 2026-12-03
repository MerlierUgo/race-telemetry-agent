"""`RealDataSource` : source de l'ingestion vers PostgreSQL, gardée contre un LLM non autorisé."""

from collections.abc import Iterator
from pathlib import Path

from race_telemetry_agent.pipeline import PipelineConfig, RawRun, SourceKind
from race_telemetry_agent.real_data.errors import RealDataNotAllowedError
from race_telemetry_agent.real_data.reader import RealRunReader


class RealDataSource:
    """Interface `DataSource` sur les données réelles.

    Refuse de se construire si le fournisseur LLM n'est pas autorisé avec des données réelles
    (`Settings.real_data_allowed`), AVANT tout accès au disque. La commande de vérification
    hors ligne (`real_data check`) utilise `RealRunReader` : elle ne transmet rien.
    """

    def __init__(self, data_dir: Path, *, real_data_allowed: bool) -> None:
        if not real_data_allowed:
            raise RealDataNotAllowedError(
                "données réelles refusées : seuls LLM_PROVIDER=ollama ou azure_openai "
                "sont autorisés avec des données réelles"
            )
        self._reader = RealRunReader.load(data_dir)

    @property
    def kind(self) -> SourceKind:
        return "real"

    @property
    def pipeline_config(self) -> PipelineConfig:
        return self._reader.pipeline_config

    def iter_runs(self) -> Iterator[RawRun]:
        return self._reader.iter_runs()

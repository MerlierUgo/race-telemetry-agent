"""Interface commune des sources de données (synthétique, réelle, FastF1 plus tard).

Une source ne sert qu'à l'ingestion vers PostgreSQL ; l'agent ne l'utilise jamais.
"""

from collections.abc import Iterator
from typing import Literal, Protocol

from race_telemetry_agent.pipeline.model import RawRun

SourceKind = Literal["synthetic", "real"]


class DataSource(Protocol):
    @property
    def kind(self) -> SourceKind:
        """Nature des données, inscrite dans `dataset_info`."""
        ...

    def iter_runs(self) -> Iterator[RawRun]:
        """Les runs un par un, dans un ordre stable : un seul est en mémoire à la fois."""
        ...

"""Jeu de données au schéma canonique : une table `pandas` par table de `db/schema.py`.

Produit par le générateur synthétique, puis par les implémentations de `DataSource`, et
consommé par l'ingestion. Les outils de l'agent ne le voient jamais : ils interrogent Postgres.
"""

from dataclasses import dataclass

import pandas as pd

from race_telemetry_agent.db.schema import metadata


@dataclass(frozen=True)
class TelemetryDataset:
    circuit: pd.DataFrame
    car: pd.DataFrame
    session: pd.DataFrame
    stint: pd.DataFrame
    lap: pd.DataFrame
    lap_sector: pd.DataFrame
    tyre_lap: pd.DataFrame

    def tables(self) -> dict[str, pd.DataFrame]:
        """Tables dans l'ordre des dépendances (clés étrangères) : ordre d'insertion."""
        return {table.name: getattr(self, table.name) for table in metadata.sorted_tables}

"""Données réelles : lecture hors ligne (`RealRunReader`), source d'ingestion gardée
(`RealDataSource`) et commande de vérification
(`python -m race_telemetry_agent.real_data check`)."""

from race_telemetry_agent.real_data.errors import RealDataError, RealDataNotAllowedError
from race_telemetry_agent.real_data.reader import RealRunReader, RunReport
from race_telemetry_agent.real_data.source import RealDataSource

__all__ = [
    "RealDataError",
    "RealDataNotAllowedError",
    "RealDataSource",
    "RealRunReader",
    "RunReport",
]

"""Objets échangés entre une source de données et l'ingestion.

`RawRun` : un run tel que le fournit une source (échantillons à la fréquence source, valeurs
absentes en `NaN`). `CanonicalRun` : lignes prêtes pour la base (10 Hz, valeurs absentes en
`None`, donc `NULL`, jamais `NaN`).
"""

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import NamedTuple

import pandas as pd

from race_telemetry_agent.db.schema import TYRE_POSITIONS

# Mesures par roue, dans l'ordre des colonnes de `tyre_sample`.
TYRE_MEASURES = ("temp_c", "pressure_bar", "slip_angle_deg", "slip_ratio")
# Canaux communs à la voiture.
CAR_CHANNELS = ("t_lap_s", "distance_m", "speed_kph")


def tyre_column(measure: str, position: str) -> str:
    """Nom de la colonne d'une mesure de pneu dans `RawRun.samples` (ex. `temp_c_FL`)."""
    return f"{measure}_{position}"


REQUIRED_COLUMNS: tuple[str, ...] = (
    *CAR_CHANNELS,
    *(tyre_column(m, p) for p in TYRE_POSITIONS for m in TYRE_MEASURES),
)


@dataclass(frozen=True, slots=True)
class Team:
    team_id: int
    name: str


@dataclass(frozen=True, slots=True)
class Car:
    car_id: int
    team: Team
    label: str


@dataclass(frozen=True, slots=True)
class Driver:
    driver_id: int
    alias: str


@dataclass(frozen=True, slots=True)
class Circuit:
    circuit_id: int
    name: str
    length_m: float
    direction: str | None  # None = inconnu
    sector1_end_m: float
    sector2_end_m: float


@dataclass(frozen=True, eq=False)
class RawRun:
    """Un run à la fréquence source.

    `samples` : un tour après l'autre, dans l'ordre du temps ; colonnes `REQUIRED_COLUMNS`.
    `t_lap_s` repart à zéro à chaque tour (c'est ce qui sépare les tours). Les valeurs de pneu
    absentes sont `NaN` ; vitesse, temps et distance ne doivent pas en avoir.
    `incident_laps` : numéros de tour (à partir de 1) en incident. `status_overrides` : statut
    imposé à un tour, prioritaire sur tout le reste.
    """

    run_id: int
    circuit: Circuit
    car: Car
    driver: Driver
    tyre_type: str
    # None = inconnu : jamais remplacé par une valeur plausible.
    run_date: dt.date | None
    track_temp_c: float | None
    air_temp_c: float | None
    sample_rate_hz: int
    samples: pd.DataFrame
    incident_laps: frozenset[int] = frozenset()
    status_overrides: Mapping[int, str] = field(default_factory=lambda: MappingProxyType({}))


class SampleRow(NamedTuple):
    sample_index: int
    t_lap_s: float
    t_run_s: float
    distance_m: float
    speed_kph: float


class TyreSampleRow(NamedTuple):
    position: str
    sample_index: int
    temp_c: float | None
    pressure_bar: float | None
    slip_angle_deg: float | None
    slip_ratio: float | None


class SectorRow(NamedTuple):
    sector: int
    sector_time_s: float


class TyreLapRow(NamedTuple):
    position: str
    temp_avg_c: float | None
    temp_min_c: float | None
    temp_max_c: float | None
    pressure_avg_bar: float | None
    pressure_min_bar: float | None
    pressure_max_bar: float | None


@dataclass(frozen=True, slots=True)
class CanonicalLap:
    lap_id: int
    lap_number: int
    lap_status: str
    lap_time_s: float
    avg_speed_kph: float
    max_speed_kph: float
    samples: tuple[SampleRow, ...]
    tyre_samples: tuple[TyreSampleRow, ...]
    sectors: tuple[SectorRow, ...]
    tyre_laps: tuple[TyreLapRow, ...]


@dataclass(frozen=True, slots=True)
class CanonicalRun:
    """Un run prêt pour l'ingestion : référentiels, ligne `run` et tours canoniques."""

    run_id: int
    circuit: Circuit
    car: Car
    driver: Driver
    tyre_type: str
    run_date: dt.date | None
    track_temp_c: float | None
    air_temp_c: float | None
    sample_rate_hz: int
    laps: tuple[CanonicalLap, ...]

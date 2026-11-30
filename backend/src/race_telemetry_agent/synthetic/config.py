"""Paramètres du générateur, lus dans un fichier YAML et validés par pydantic.

Aucune valeur par défaut : le fichier YAML est la seule source des paramètres, pour que le
même fichier produise les mêmes données partout.
"""

from datetime import date, time
from math import isclose
from pathlib import Path
from typing import Annotated, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from race_telemetry_agent.db.schema import COMPOUNDS

# Bornes autorisées pour la longueur d'un relais, en tours, par type de séance. En
# qualification, un relais comprend le tour de sortie, les tours rapides et le tour de rentrée.
STINT_LAPS_BOUNDS = {"practice": (15, 30), "qualifying": (3, 8), "race": (15, 30)}

Positive = Annotated[float, Field(gt=0)]
NonNegative = Annotated[float, Field(ge=0)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Range(_Model):
    min: float
    max: float

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.min > self.max:
            raise ValueError("min doit être inférieur ou égal à max")
        return self


class PositiveRange(Range):
    min: Positive


class CircuitConfig(_Model):
    name: str = Field(min_length=1)
    length_m: Positive
    turns: int = Field(gt=0)
    direction: Literal["clockwise", "counterclockwise"]
    reference_speed_kph: Positive
    sector_shares: tuple[Positive, Positive, Positive]
    track_temp_c: Range

    @model_validator(mode="after")
    def _shares_sum_to_one(self) -> Self:
        if not isclose(sum(self.sector_shares), 1.0, abs_tol=1e-6):
            raise ValueError("la somme de sector_shares doit valoir 1")
        return self


class CarConfig(_Model):
    label: str = Field(min_length=1)
    lap_time_offset_pct: float


class StintLaps(_Model):
    min: int = Field(ge=1)
    max: int = Field(ge=1)

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.min > self.max:
            raise ValueError("min doit être inférieur ou égal à max")
        return self


class SessionConfig(_Model):
    type: Literal["practice", "qualifying", "race"]
    stints: int = Field(gt=0)
    stint_laps: StintLaps

    @model_validator(mode="after")
    def _stint_length_allowed(self) -> Self:
        low, high = STINT_LAPS_BOUNDS[self.type]
        if self.stint_laps.min < low or self.stint_laps.max > high:
            raise ValueError(f"stint_laps de {self.type} doit rester entre {low} et {high}")
        return self


class CompoundConfig(_Model):
    base_temp_c: float
    degradation_s_per_lap: NonNegative
    lap_time_offset_pct: float


class TyreConfig(_Model):
    blanket_temp_c: float
    warmup_tau_laps: Positive
    track_temp_sensitivity: NonNegative
    reference_track_temp_c: float
    outer_side_delta_c: NonNegative
    front_delta_c: float
    temp_noise_c: NonNegative
    reference_pressure_bar: Positive
    reference_pressure_temp_c: float


class MeasurementNoiseConfig(_Model):
    """Écarts types du bruit des capteurs, ajouté aux valeurs relevées."""

    tyre_temp_c: NonNegative
    tyre_pressure_bar: NonNegative


class OverheatConfig(_Model):
    count: int = Field(ge=0)
    delta_c: PositiveRange


class PressureDropConfig(_Model):
    count: int = Field(ge=0)
    delta_bar: PositiveRange


class SlowLapConfig(_Model):
    count: int = Field(ge=0)
    delta_s: PositiveRange


class AnomaliesConfig(_Model):
    # Premier tour d'un relais pouvant porter une anomalie : après la montée en température.
    first_lap_in_stint: int = Field(ge=1)
    tyre_overheat: OverheatConfig
    pressure_drop: PressureDropConfig
    slow_lap: SlowLapConfig


class WeatherConfig(_Model):
    track_drift_c_per_lap: Range
    air_gap_c: Range
    temp_noise_c: NonNegative


class LapModelConfig(_Model):
    pit_penalty_s: NonNegative
    warmup_penalty_s: NonNegative
    warmup_penalty_tau_laps: Positive
    time_noise_s: NonNegative
    sector_share_noise: NonNegative
    # Vitesse maximale, en multiple de la vitesse moyenne de référence du circuit.
    max_speed_ratio: PositiveRange


class SyntheticConfig(_Model):
    seed: int = Field(ge=0)
    start_date: date
    start_time_utc: time
    days_between_circuits: int = Field(gt=0)
    circuits: list[CircuitConfig] = Field(min_length=1)
    cars: list[CarConfig] = Field(min_length=1)
    sessions: list[SessionConfig] = Field(min_length=1)
    weather: WeatherConfig
    laps: LapModelConfig
    compounds: dict[str, CompoundConfig]
    tyres: TyreConfig
    measurement_noise: MeasurementNoiseConfig
    anomalies: AnomaliesConfig

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if len({c.name for c in self.circuits}) != len(self.circuits):
            raise ValueError("les noms de circuits doivent être uniques")
        if len({c.label for c in self.cars}) != len(self.cars):
            raise ValueError("les labels de voitures doivent être uniques")
        if set(self.compounds) != set(COMPOUNDS):
            raise ValueError(f"compounds doit définir exactement : {', '.join(COMPOUNDS)}")
        if self.anomalies.pressure_drop.delta_bar.max >= self.tyres.reference_pressure_bar:
            raise ValueError("pressure_drop.delta_bar doit rester sous reference_pressure_bar")
        return self


def load_config(path: Path) -> SyntheticConfig:
    return SyntheticConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))

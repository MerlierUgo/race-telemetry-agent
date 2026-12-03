"""Paramètres du générateur, lus dans un fichier YAML et validés par pydantic.

Aucune valeur par défaut : le fichier YAML est la seule source des paramètres, pour que le
même fichier produise les mêmes données partout.
"""

from datetime import date
from pathlib import Path
from typing import Annotated, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from race_telemetry_agent.pipeline import PipelineConfig

Positive = Annotated[float, Field(gt=0)]
NonNegative = Annotated[float, Field(ge=0)]
Name = Annotated[str, Field(min_length=1)]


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


class Segment(_Model):
    kind: Literal["straight", "corner"]
    length_m: Positive
    # Virage seulement : rayon et côté.
    radius_m: Positive | None
    side: Literal["left", "right"] | None

    @model_validator(mode="after")
    def _corner_fields(self) -> Self:
        is_corner = self.kind == "corner"
        if is_corner != (self.radius_m is not None and self.side is not None):
            raise ValueError("un virage porte radius_m et side ; une ligne droite aucun des deux")
        return self


class CircuitConfig(_Model):
    circuit_id: int
    name: Name
    direction: Literal["clockwise", "counterclockwise"]
    # Fin des secteurs 1 et 2, en part de la longueur du tour.
    sector_fractions: tuple[Positive, Positive]
    segments: tuple[Segment, ...] = Field(min_length=2)

    @model_validator(mode="after")
    def _fractions(self) -> Self:
        first, second = self.sector_fractions
        if not 0 < first < second < 1:
            raise ValueError("sector_fractions doit vérifier 0 < s1 < s2 < 1")
        return self

    @property
    def length_m(self) -> float:
        return sum(segment.length_m for segment in self.segments)


class TeamConfig(_Model):
    team_id: int
    name: Name


class CarConfig(_Model):
    car_id: int
    team_id: int
    label: Name
    # Multiplicateur de vitesse maximale en ligne droite.
    performance: Positive


class DriverConfig(_Model):
    driver_id: int
    alias: Name
    car_id: int
    # Multiplicateur de vitesse en virage.
    skill: Positive


class TyreTypeConfig(_Model):
    name: Name
    grip: Positive  # multiplicateur de vitesse en virage
    heat_gain_c: Positive  # échauffement maximal par sollicitation
    tau_s: Positive  # constante de temps thermique
    wear_per_lap: NonNegative  # perte de grip par tour
    cold_pressure_front_bar: Positive
    cold_pressure_rear_bar: Positive


class Physics(_Model):
    gravity_mps2: Positive
    top_speed_kph: Positive
    accel_mps2: Positive
    brake_mps2: Positive
    lat_g_max: Positive
    pit_speed_kph: Positive
    out_in_lap_scale: Positive  # multiplicateur de vitesse du tour de sortie et de rentrée
    incident_corner_scale: Positive  # multiplicateur de vitesse au virage de l'incident
    ds_m: Positive  # pas de la distance pour le profil de vitesse
    smoothing_m: Positive  # lissage de la courbure et de l'accélération


class Thermal(_Model):
    base_offset_c: float  # température d'équilibre au repos, au-dessus de celle de la piste
    cold_start_offset_c: float  # température au départ, au-dessus de celle de la piste
    load_lat_coeff: NonNegative
    load_long_coeff: NonNegative
    wear_heat_factor: NonNegative
    reference_cold_pressure_jitter_bar: NonNegative


class Tyre(_Model):
    slip_angle_front_deg_per_g: Positive
    slip_angle_rear_deg_per_g: Positive
    slip_ratio_front_per_g: float
    slip_ratio_rear_per_g: float


class Noise(_Model):
    lap_pace_sigma: NonNegative  # variabilité relative de l'allure d'un tour à l'autre
    speed_kph: NonNegative
    temp_c: NonNegative
    pressure_bar: NonNegative
    slip_angle_deg: NonNegative
    slip_ratio: NonNegative
    missing_rate: Annotated[float, Field(ge=0, lt=1)]  # part de valeurs de pneu absentes


class Runs(_Model):
    per_pair: int = Field(ge=0)  # runs par couple (pilote, circuit)
    extra: int = Field(ge=0)  # runs supplémentaires, sur des couples tirés au hasard
    laps_min: int = Field(ge=3)
    laps_max: int
    track_temp_c: Range
    air_below_track_c: Range
    first_date: date
    runs_per_day: int = Field(gt=0)
    incident_probability: Annotated[float, Field(ge=0, le=1)]

    @model_validator(mode="after")
    def _laps(self) -> Self:
        if self.laps_max < self.laps_min:
            raise ValueError("laps_max doit être supérieur ou égal à laps_min")
        return self


class PipelineSettings(_Model):
    target_rate_hz: int = Field(gt=0)
    time_tolerance_s: Positive
    slip_ratio_min_speed_kph: NonNegative

    def pipeline_config(self) -> PipelineConfig:
        return PipelineConfig(
            self.target_rate_hz, self.time_tolerance_s, self.slip_ratio_min_speed_kph
        )


class SyntheticConfig(_Model):
    seed: int
    source_rate_hz: int = Field(gt=0)
    physics: Physics
    thermal: Thermal
    tyre: Tyre
    noise: Noise
    pipeline: PipelineSettings
    runs: Runs
    circuits: tuple[CircuitConfig, ...] = Field(min_length=1)
    teams: tuple[TeamConfig, ...] = Field(min_length=1)
    cars: tuple[CarConfig, ...] = Field(min_length=1)
    drivers: tuple[DriverConfig, ...] = Field(min_length=1)
    tyre_types: tuple[TyreTypeConfig, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _references(self) -> Self:
        teams = {t.team_id for t in self.teams}
        cars = {c.car_id for c in self.cars}
        if any(c.team_id not in teams for c in self.cars):
            raise ValueError("une voiture référence une écurie inconnue")
        if any(d.car_id not in cars for d in self.drivers):
            raise ValueError("un pilote référence une voiture inconnue")
        for label, ids in (
            ("circuits", [c.circuit_id for c in self.circuits]),
            ("écuries", [t.team_id for t in self.teams]),
            ("voitures", [c.car_id for c in self.cars]),
            ("pilotes", [d.driver_id for d in self.drivers]),
        ):
            if len(set(ids)) != len(ids):
                raise ValueError(f"identifiants en double parmi les {label}")
        if self.source_rate_hz % self.pipeline.target_rate_hz != 0:
            raise ValueError("source_rate_hz doit être un multiple de target_rate_hz")
        return self


def load_config(path: Path) -> SyntheticConfig:
    with path.open(encoding="utf-8") as handle:
        return SyntheticConfig.model_validate(yaml.safe_load(handle))

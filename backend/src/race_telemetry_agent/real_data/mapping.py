"""`mapping.yaml` : correspondance entre les colonnes du fichier source et les canaux canoniques.

Écrit à la main (jamais commité). Exemple aux noms inventés : voir `data/README.md`.
Une erreur de validation ne cite que des noms canoniques et des clés du mapping.
"""

from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from race_telemetry_agent.pipeline import PipelineConfig
from race_telemetry_agent.real_data.config_io import load_model
from race_telemetry_agent.real_data.units import UNITS

SourceColumn = Annotated[str, Field(min_length=1)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ValidRange(_Model):
    """Plage de validité facultative, dans l'unité SOURCE ; vérifiée avant la conversion."""

    min: float | None = None
    max: float | None = None

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.min is None and self.max is None:
            raise ValueError("`min` ou `max` est obligatoire")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("`min` doit être inférieur ou égal à `max`")
        return self


class CarChannel(_Model):
    column: SourceColumn
    unit: str
    valid: ValidRange | None = None


class TyreColumns(_Model):
    FL: SourceColumn
    FR: SourceColumn
    RL: SourceColumn
    RR: SourceColumn


class TyreChannel(_Model):
    columns: TyreColumns
    unit: str
    valid: ValidRange | None = None


class Channels(_Model):
    t_lap_s: CarChannel
    distance_m: CarChannel
    speed_kph: CarChannel
    temp_c: TyreChannel
    pressure_bar: TyreChannel
    slip_angle_deg: TyreChannel
    slip_ratio: TyreChannel

    @model_validator(mode="after")
    def _units(self) -> Self:
        for name, accepted in UNITS.items():
            if getattr(self, name).unit not in accepted:
                raise ValueError(f"{name} : unité attendue parmi {', '.join(accepted)}")
        return self


class Gaps(_Model):
    """Trous isolés de t_lap_s, distance_m et speed_kph, comblés par interpolation linéaire.

    `max_fill_samples` : longueur maximale (en échantillons source) d'un trou comblé ;
    0 désactive. Un trou plus long, ou en bord de tour, rejette le run.
    """

    max_fill_samples: int = Field(ge=0, le=20)


class PipelineSection(_Model):
    target_rate_hz: int = Field(gt=0)
    time_tolerance_s: float = Field(gt=0)
    slip_ratio_min_speed_kph: float = Field(ge=0)


class Mapping(_Model):
    version: Literal[1]
    sample_rate_hz: int = Field(gt=0)
    channels: Channels
    gaps: Gaps
    pipeline: PipelineSection

    def pipeline_config(self) -> PipelineConfig:
        p = self.pipeline
        return PipelineConfig(p.target_rate_hz, p.time_tolerance_s, p.slip_ratio_min_speed_kph)

    @model_validator(mode="after")
    def _rates(self) -> Self:
        if self.sample_rate_hz % self.pipeline.target_rate_hz:
            raise ValueError("sample_rate_hz doit être un multiple entier de target_rate_hz")
        return self


def load_mapping(path: Path) -> Mapping:
    return load_model(path, Mapping, "mapping")

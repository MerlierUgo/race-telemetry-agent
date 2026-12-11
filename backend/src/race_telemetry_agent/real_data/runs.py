"""`runs.yaml` : circuits, métadonnées des runs et alias de pseudonymisation.

Écrit à la main (jamais commité). Pilote, écurie et voiture y sont déjà des ALIAS : seuls ces
alias sont lus, rien d'autre n'entre en base. Les identifiants entiers viennent du rang
alphabétique de l'alias (stables quel que soit l'ordre des runs).
"""

import datetime as dt
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from race_telemetry_agent.real_data.config_io import load_model

Alias = Annotated[str, Field(min_length=1)]
# Identiques à `db.schema.DIRECTIONS` et `LAP_STATUSES` (un test le vérifie).
Direction = Literal["clockwise", "counterclockwise"]
LapStatus = Literal["outlap", "inlap", "incident", "normal"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CircuitSpec(_Model):
    length_m: float = Field(gt=0)
    direction: Direction | None = None  # absent = inconnu
    sector1_end_m: float = Field(gt=0)
    sector2_end_m: float = Field(gt=0)


class RunSpec(_Model):
    run_id: int = Field(gt=0)
    file: Alias
    circuit: Alias
    team: Alias
    car: Alias
    driver: Alias
    tyre_type: Alias
    # Facultatifs : absent = inconnu (NULL en base), jamais remplacé par une valeur plausible.
    date: dt.date | None = None
    track_temp_c: float | None = None
    air_temp_c: float | None = None
    incident_laps: list[int] = Field(default_factory=list)
    status_overrides: dict[int, LapStatus] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _relative_file(self) -> Self:
        windows, posix = PureWindowsPath(self.file), PurePosixPath(self.file)
        escapes = ".." in windows.parts or ".." in posix.parts
        if windows.is_absolute() or posix.is_absolute() or windows.drive or escapes:
            raise ValueError("`file` doit être un chemin relatif, sans `..`")
        return self


class EntityIds(BaseModel):
    """Identifiant entier de chaque alias (rang alphabétique, à partir de 1)."""

    model_config = ConfigDict(frozen=True)
    circuit: dict[str, int]
    team: dict[str, int]
    car: dict[str, int]
    driver: dict[str, int]


class RunsFile(_Model):
    version: Literal[1]
    circuits: dict[Alias, CircuitSpec]
    runs: list[RunSpec] = Field(min_length=1)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        ids = [r.run_id for r in self.runs]
        if len(set(ids)) != len(ids):
            raise ValueError("run_id en double")
        files = [r.file for r in self.runs]
        if len(set(files)) != len(files):
            raise ValueError("`file` en double : un fichier par run")
        used = {r.circuit for r in self.runs}
        if used - set(self.circuits):
            raise ValueError("circuit inconnu : un run cite un circuit absent de `circuits`")
        if set(self.circuits) - used:
            raise ValueError("clé orpheline : un circuit de `circuits` n'est utilisé par aucun run")
        team_of_car: dict[str, str] = {}
        for run in self.runs:
            if team_of_car.setdefault(run.car, run.team) != run.team:
                raise ValueError("une voiture est rattachée à deux écuries")
        return self

    def ids(self) -> EntityIds:
        def rank(values: set[str]) -> dict[str, int]:
            return {v: i for i, v in enumerate(sorted(values), start=1)}

        return EntityIds(
            circuit=rank(set(self.circuits)),
            team=rank({r.team for r in self.runs}),
            car=rank({r.car for r in self.runs}),
            driver=rank({r.driver for r in self.runs}),
        )


def load_runs(path: Path) -> RunsFile:
    return load_model(path, RunsFile, "runs")

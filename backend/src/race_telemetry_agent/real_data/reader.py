"""Lecture hors ligne des données réelles : Parquet + `mapping.yaml` + `runs.yaml` → `RawRun`.

Ce module ne vérifie PAS le fournisseur LLM : il ne transmet rien, n'accède ni à la base ni à
un LLM (un test le vérifie). Le garde-fou `real_data_allowed` est dans `RealDataSource`
(ingestion). Les erreurs ne citent ni valeur, ni nom de colonne source, ni nom de fichier :
uniquement le numéro de run, les noms canoniques et les clés du mapping.
"""

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Self

import numpy as np
import numpy.typing as npt
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from race_telemetry_agent.db.schema import TYRE_POSITIONS
from race_telemetry_agent.pipeline import Car, Circuit, Driver, PipelineConfig, RawRun, Team
from race_telemetry_agent.pipeline.model import (
    CAR_CHANNELS,
    REQUIRED_COLUMNS,
    TYRE_MEASURES,
    tyre_column,
)
from race_telemetry_agent.real_data.errors import RealDataError
from race_telemetry_agent.real_data.gaps import fill_gaps_on_time, fill_time_gaps
from race_telemetry_agent.real_data.mapping import (
    CarChannel,
    Mapping,
    TyreChannel,
    ValidRange,
    load_mapping,
)
from race_telemetry_agent.real_data.runs import EntityIds, RunsFile, RunSpec, load_runs
from race_telemetry_agent.real_data.units import UNITS

FloatArray = npt.NDArray[np.float64]


@dataclass(frozen=True, slots=True)
class RunReport:
    """Chiffres d'un run lu, sans aucune valeur : seulement des comptes par nom canonique."""

    source_samples: int
    # Valeurs absentes à la source, par mesure canonique (les 4 roues additionnées).
    missing: dict[str, int]
    # Valeurs comblées par interpolation (`gaps.max_fill_samples`), par canal de la voiture.
    filled: dict[str, int]


class RealRunReader:
    def __init__(self, data_dir: Path, mapping: Mapping, runs: RunsFile) -> None:
        self._data_dir = data_dir
        self.mapping = mapping
        self.runs = runs
        self._ids: EntityIds = runs.ids()

    @classmethod
    def load(cls, data_dir: Path) -> Self:
        mapping = load_mapping(data_dir / "mapping.yaml")
        return cls(data_dir, mapping, load_runs(data_dir / "runs.yaml"))

    @property
    def pipeline_config(self) -> PipelineConfig:
        return self.mapping.pipeline_config()

    def specs(self) -> list[RunSpec]:
        return sorted(self.runs.runs, key=lambda r: r.run_id)

    def iter_runs(self) -> Iterator[RawRun]:
        for spec in self.specs():
            yield self.read_run(spec)[0]

    def read_run(self, spec: RunSpec) -> tuple[RawRun, RunReport]:
        table = self._read_table(spec)
        channels = self.mapping.channels
        raw: dict[str, FloatArray] = {}
        missing: Counter[str] = Counter()
        for name in CAR_CHANNELS:
            channel: CarChannel = getattr(channels, name)
            raw[name] = _numeric(spec.run_id, table, channel.column, f"canal {name}")
            missing[name] += int(np.isnan(raw[name]).sum())
            _check_range(spec.run_id, f"canal {name}", raw[name], channel.valid)
        for measure in TYRE_MEASURES:
            tyre: TyreChannel = getattr(channels, measure)
            for position in TYRE_POSITIONS:
                label = f"canal {measure}, roue {position}"
                values = _numeric(spec.run_id, table, getattr(tyre.columns, position), label)
                missing[measure] += int(np.isnan(values).sum())
                _check_range(spec.run_id, label, values, tyre.valid)
                raw[tyre_column(measure, position)] = values

        filled = self._fill(raw)
        frame = pd.DataFrame(self._converted(raw))
        report = RunReport(len(frame), dict(missing), filled)
        return self._raw_run(spec, frame), report

    def _read_table(self, spec: RunSpec) -> pa.Table:
        run = f"run {spec.run_id}"
        path = self._data_dir / spec.file
        if not path.resolve().is_relative_to(self._data_dir.resolve()):
            raise RealDataError(f"{run} : fichier hors du dossier de données")
        wanted: dict[str, str] = {}
        channels = self.mapping.channels
        for name in CAR_CHANNELS:
            wanted[f"canal {name}"] = getattr(channels, name).column
        for measure in TYRE_MEASURES:
            for position in TYRE_POSITIONS:
                tyre: TyreChannel = getattr(channels, measure)
                wanted[f"canal {measure}, roue {position}"] = getattr(tyre.columns, position)
        try:
            available = set(pq.read_schema(path).names)
            absent = [label for label, column in wanted.items() if column not in available]
            if absent:
                raise RealDataError(f"{run} : colonne source absente pour : {' ; '.join(absent)}")
            return pq.read_table(path, columns=sorted(set(wanted.values())))
        except (OSError, pa.ArrowException):
            raise RealDataError(f"{run} : fichier de données illisible ou absent") from None

    def _fill(self, raw: dict[str, FloatArray]) -> dict[str, int]:
        limit = self.mapping.gaps.max_fill_samples
        filled = {name: 0 for name in CAR_CHANNELS}
        if limit == 0:
            return filled
        raw["t_lap_s"], filled["t_lap_s"] = fill_time_gaps(raw["t_lap_s"], limit)
        for name in ("distance_m", "speed_kph"):
            raw[name], filled[name] = fill_gaps_on_time(raw["t_lap_s"], raw[name], limit)
        return filled

    def _raw_run(self, spec: RunSpec, frame: pd.DataFrame) -> RawRun:
        circuit = self.runs.circuits[spec.circuit]
        team = Team(self._ids.team[spec.team], spec.team)
        return RawRun(
            run_id=spec.run_id,
            circuit=Circuit(
                self._ids.circuit[spec.circuit],
                spec.circuit,
                circuit.length_m,
                circuit.direction,
                circuit.sector1_end_m,
                circuit.sector2_end_m,
            ),
            car=Car(self._ids.car[spec.car], team, spec.car),
            driver=Driver(self._ids.driver[spec.driver], spec.driver),
            tyre_type=spec.tyre_type,
            run_date=spec.date,
            track_temp_c=spec.track_temp_c,
            air_temp_c=spec.air_temp_c,
            sample_rate_hz=self.mapping.sample_rate_hz,
            samples=frame,
            incident_laps=frozenset(spec.incident_laps),
            status_overrides=dict(spec.status_overrides),
        )

    def _converted(self, raw: dict[str, FloatArray]) -> dict[str, FloatArray]:
        """Colonnes dans l'unité canonique (la plage de validité a déjà été vérifiée)."""
        channels = self.mapping.channels
        converted: dict[str, FloatArray] = {}
        for column in REQUIRED_COLUMNS:
            values = raw[column]
            canonical = column.rsplit("_", 1)[0] if column not in CAR_CHANNELS else column
            unit = getattr(channels, canonical).unit
            scale, offset = UNITS[canonical][unit]
            converted[column] = values * scale + offset
        return converted


def _numeric(run_id: int, table: pa.Table, column: str, label: str) -> FloatArray:
    data = table.column(column)
    kind = data.type
    if not (pa.types.is_integer(kind) or pa.types.is_floating(kind) or pa.types.is_decimal(kind)):
        raise RealDataError(f"run {run_id}, {label} : type non numérique")
    return np.asarray(data.cast(pa.float64()).to_numpy(zero_copy_only=False), dtype=np.float64)


def _check_range(run_id: int, label: str, values: FloatArray, valid: ValidRange | None) -> None:
    """Plage de validité du mapping, dans l'unité source, sur les valeurs présentes."""
    if valid is None:
        return
    present = values[~np.isnan(values)]
    outside = np.zeros(len(present), dtype=bool)
    if valid.min is not None:
        outside |= present < valid.min
    if valid.max is not None:
        outside |= present > valid.max
    if outside.any():
        raise RealDataError(
            f"run {run_id}, {label} : hors plage de validité (mapping), "
            f"{int(outside.sum())} échantillons"
        )

"""Jeu de données « réel » inventé : Parquet, `mapping.yaml` et `runs.yaml` écrits dans un dossier.

Tous les noms (colonnes source, alias, fichiers) portent le marqueur `zq` : les tests vérifient
qu'aucun message d'erreur ni aucune sortie ne les reproduit. Les unités source sont volontairement
différentes des unités canoniques (ms, m/s, K, kPa, rad, pourcentage) pour tester la conversion.
"""

from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from fixtures.raw_runs import make_raw_run
from race_telemetry_agent.db.schema import TYRE_POSITIONS
from race_telemetry_agent.pipeline import RawRun
from race_telemetry_agent.pipeline.model import TYRE_MEASURES, tyre_column

MARKER = "zq"
CAR_COLUMNS = {"t_lap_s": "zq_temps", "distance_m": "zq_dist", "speed_kph": "zq_vit"}
TYRE_PREFIX = {
    "temp_c": "zq_temp",
    "pressure_bar": "zq_pres",
    "slip_angle_deg": "zq_angle",
    "slip_ratio": "zq_ratio",
}
# canonique -> source : valeur_source = (canonique - décalage) / échelle
SOURCE_UNITS = {
    "t_lap_s": ("ms", 1e-3, 0.0),
    "distance_m": ("m", 1.0, 0.0),
    "speed_kph": ("m_s", 3.6, 0.0),
    "temp_c": ("k", 1.0, -273.15),
    "pressure_bar": ("kpa", 0.01, 0.0),
    "slip_angle_deg": ("rad", 57.29577951308232, 0.0),
    "slip_ratio": ("percent", 0.01, 0.0),
}
ALIASES = {"team": "Alias-Zq-Ecurie", "car": "Alias-Zq-Voiture", "driver": "Alias-Zq-Pilote"}
CIRCUIT_ALIAS = "Alias-Zq-Circuit"


def source_column(canonical: str, position: str | None = None) -> str:
    return CAR_COLUMNS[canonical] if position is None else f"{TYRE_PREFIX[canonical]}_{position}"


def file_name(run_id: int) -> str:
    return f"fichier_zq_{run_id}.parquet"


def source_frame(raw: RawRun) -> pd.DataFrame:
    """Les échantillons d'un run synthétique, dans les colonnes et unités de la source."""
    data: dict[str, np.ndarray] = {}
    for canonical in CAR_COLUMNS:
        _, scale, offset = SOURCE_UNITS[canonical]
        data[source_column(canonical)] = (raw.samples[canonical].to_numpy() - offset) / scale
    for measure in TYRE_MEASURES:
        _, scale, offset = SOURCE_UNITS[measure]
        for position in TYRE_POSITIONS:
            column = raw.samples[tyre_column(measure, position)].to_numpy()
            data[source_column(measure, position)] = (column - offset) / scale
    return pd.DataFrame(data)


def mapping_text(*, max_fill: int = 0, temp_valid: str = "") -> str:
    lines = ["version: 1", "sample_rate_hz: 100", "channels:"]
    for canonical in CAR_COLUMNS:
        lines += [
            f"  {canonical}:",
            f"    column: {source_column(canonical)}",
            f"    unit: {SOURCE_UNITS[canonical][0]}",
        ]
    for measure in TYRE_MEASURES:
        lines += [f"  {measure}:", f"    unit: {SOURCE_UNITS[measure][0]}", "    columns:"]
        lines += [f"      {p}: {source_column(measure, p)}" for p in TYRE_POSITIONS]
        if measure == "temp_c" and temp_valid:
            lines.append(f"    valid: {temp_valid}")
    lines += [
        "gaps:",
        f"  max_fill_samples: {max_fill}",
        "pipeline:",
        "  target_rate_hz: 10",
        "  time_tolerance_s: 0.005",
        "  slip_ratio_min_speed_kph: 10",
    ]
    return "\n".join(lines) + "\n"


def runs_text(run_ids: Sequence[int]) -> str:
    lines = [
        "version: 1",
        "circuits:",
        f"  {CIRCUIT_ALIAS}:",
        "    length_m: 1000",
        "    direction: clockwise",
        "    sector1_end_m: 300",
        "    sector2_end_m: 650",
        "runs:",
    ]
    for run_id in run_ids:
        lines += [
            f"  - run_id: {run_id}",
            f"    file: {file_name(run_id)}",
            f"    circuit: {CIRCUIT_ALIAS}",
            f"    team: {ALIASES['team']}",
            f"    car: {ALIASES['car']}",
            f"    driver: {ALIASES['driver']}",
            "    tyre_type: gomme-zq",
            "    date: 2025-03-01",
            "    track_temp_c: 31.0",
            "    air_temp_c: 22.0",
        ]
    return "\n".join(lines) + "\n"


def write_dataset(
    directory: Path,
    *,
    run_ids: Sequence[int] = (7, 8),
    durations: Sequence[float] = (21.0, 20.0, 20.5, 22.0),
    max_fill: int = 0,
    temp_valid: str = "",
    edit: Callable[[int, pd.DataFrame], pd.DataFrame] | None = None,
) -> dict[int, RawRun]:
    """Écrit le jeu dans `directory` ; retourne les runs d'origine (aux unités canoniques)."""
    originals: dict[int, RawRun] = {}
    for run_id in run_ids:
        raw = make_raw_run(durations, run_id=run_id)
        originals[run_id] = raw
        frame = source_frame(raw)
        if edit is not None:
            frame = edit(run_id, frame)
        pq.write_table(
            pa.Table.from_pandas(frame, preserve_index=False), directory / file_name(run_id)
        )
    (directory / "mapping.yaml").write_text(
        mapping_text(max_fill=max_fill, temp_valid=temp_valid), encoding="utf-8"
    )
    (directory / "runs.yaml").write_text(runs_text(run_ids), encoding="utf-8")
    return originals

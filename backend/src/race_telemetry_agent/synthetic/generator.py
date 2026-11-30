"""Modèle de génération : simple, mais crédible pour les questions visées.

- Température pneu : montée exponentielle depuis la température des couvertures vers un
  palier qui dépend de la gomme, de la température de piste et de la position. Les pneus du
  côté extérieur (gauche en sens horaire, droit sinon) et les pneus avant chauffent plus.
- Pression : loi des gaz parfaits à volume constant (pression absolue proportionnelle à la
  température en kelvins).
- Bruit de mesure : ajouté séparément à la température et à la pression relevées. La pression
  est calculée avant, sur la température réelle.
- Temps au tour : référence du circuit, voiture, gomme, dégradation avec l'usure, montée en
  température en début de relais, pénalité aux tours de rentrée et de sortie des stands.
- Anomalies injectées sur des tours ordinaires et listées dans la vérité terrain.

Tours des stands (`is_pit_lap`) :
- en qualification, le tour de sortie et le tour de rentrée de chaque relais ;
- sinon, le dernier tour de chaque relais sauf le dernier de la séance, et le premier tour de
  chaque relais sauf le premier.

Les anomalies ne concernent que les essais et la course.

Déterminisme : deux générateurs numpy dérivés de la graine (données de base, anomalies), un
ordre de parcours fixe, et des valeurs arrondies avant écriture. Changer le nombre
d'anomalies ne modifie pas les autres tours.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from math import exp
from typing import Any

import numpy as np
import pandas as pd

from race_telemetry_agent.dataset import TelemetryDataset
from race_telemetry_agent.db.schema import COMPOUNDS, TYRE_POSITIONS, metadata
from race_telemetry_agent.synthetic.config import CircuitConfig, SyntheticConfig

ATMOSPHERE_BAR = 1.013
KELVIN = 273.15
ANOMALY_COLUMNS = ("type", "lap_id", "description")

Row = dict[str, Any]


@dataclass(frozen=True)
class SyntheticData:
    dataset: TelemetryDataset
    # Vérité terrain : une ligne par tour anormal (type, lap_id, description).
    anomalies: pd.DataFrame


@dataclass
class _Lap:
    """Valeurs d'un tour avant arrondi, modifiables par l'injection d'anomalies."""

    row: Row
    lap_in_stint: int
    lap_time_s: float
    sector_shares: tuple[float, float]
    sector_extra_s: list[float]
    max_speed_kph: float
    length_m: float
    session_type: str
    tyre_temp_c: dict[str, float]  # température réelle, avant bruit de mesure
    temp_error_c: dict[str, float]
    pressure_offset_bar: dict[str, float]  # bruit de mesure, et chute de pression éventuelle


def _frame(table_name: str, rows: list[Row]) -> pd.DataFrame:
    """DataFrame dont les colonnes suivent l'ordre de la table dans `db/schema.py`."""
    columns = [c.name for c in metadata.tables[f"{metadata.schema}.{table_name}"].columns]
    return pd.DataFrame(rows, columns=columns)


def _position_delta(position: str, circuit: CircuitConfig, config: SyntheticConfig) -> float:
    outer_side = "L" if circuit.direction == "clockwise" else "R"
    delta = config.tyres.outer_side_delta_c if position[1] == outer_side else 0.0
    return delta + (config.tyres.front_delta_c if position[0] == "F" else 0.0)


def _pressure_bar(temp_c: float, config: SyntheticConfig) -> float:
    reference = config.tyres.reference_pressure_bar + ATMOSPHERE_BAR
    ratio = (temp_c + KELVIN) / (config.tyres.reference_pressure_temp_c + KELVIN)
    return reference * ratio - ATMOSPHERE_BAR


def _simulate(
    config: SyntheticConfig, rng: np.random.Generator
) -> tuple[dict[str, list[Row]], list[_Lap]]:
    """Simule le roulage : tables de référence prêtes, tours encore modifiables."""
    tables: dict[str, list[Row]] = {
        "circuit": [
            {
                "circuit_id": circuit_id,
                "name": c.name,
                "length_m": round(c.length_m, 1),
                "turns": c.turns,
                "direction": c.direction,
            }
            for circuit_id, c in enumerate(config.circuits, start=1)
        ],
        "car": [{"car_id": i, "label": c.label} for i, c in enumerate(config.cars, start=1)],
        "session": [],
        "stint": [],
    }
    laps: list[_Lap] = []

    for circuit_id, circuit in enumerate(config.circuits, start=1):
        for session_index, session_config in enumerate(config.sessions):
            # Météo commune à toutes les voitures d'une même séance.
            day = config.start_date + timedelta(
                days=config.days_between_circuits * (circuit_id - 1) + session_index
            )
            started_at = datetime.combine(day, config.start_time_utc, tzinfo=UTC)
            weather = _Weather(
                track_base_c=rng.uniform(circuit.track_temp_c.min, circuit.track_temp_c.max),
                track_drift_c_per_lap=rng.uniform(
                    config.weather.track_drift_c_per_lap.min,
                    config.weather.track_drift_c_per_lap.max,
                ),
                air_gap_c=rng.uniform(config.weather.air_gap_c.min, config.weather.air_gap_c.max),
            )
            for car_id in range(1, len(config.cars) + 1):
                session_id = len(tables["session"]) + 1
                tables["session"].append(
                    {
                        "session_id": session_id,
                        "circuit_id": circuit_id,
                        "car_id": car_id,
                        "session_type": session_config.type,
                        "started_at": started_at,
                    }
                )
                lap_number = 0
                for stint_number in range(1, session_config.stints + 1):
                    stint_id = len(tables["stint"]) + 1
                    compound = COMPOUNDS[int(rng.integers(len(COMPOUNDS)))]
                    tables["stint"].append(
                        {
                            "stint_id": stint_id,
                            "session_id": session_id,
                            "stint_number": stint_number,
                            "compound": compound,
                        }
                    )
                    length = session_config.stint_laps
                    n_laps = int(rng.integers(length.min, length.max + 1))
                    qualifying = session_config.type == "qualifying"
                    for k in range(1, n_laps + 1):
                        lap_number += 1
                        out_lap = k == 1 and (qualifying or stint_number > 1)
                        in_lap = k == n_laps and (
                            qualifying or stint_number < session_config.stints
                        )
                        is_pit_lap = out_lap or in_lap
                        row: Row = {
                            "lap_id": len(laps) + 1,
                            "session_id": session_id,
                            "stint_id": stint_id,
                            "lap_number": lap_number,
                            "is_pit_lap": is_pit_lap,
                        }
                        laps.append(
                            _simulate_lap(
                                config,
                                rng,
                                row,
                                k,
                                session_config.type,
                                circuit,
                                car_id,
                                compound,
                                weather,
                            )
                        )
    return tables, laps


@dataclass(frozen=True)
class _Weather:
    track_base_c: float
    track_drift_c_per_lap: float
    air_gap_c: float


def _simulate_lap(
    config: SyntheticConfig,
    rng: np.random.Generator,
    row: Row,
    lap_in_stint: int,
    session_type: str,
    circuit: CircuitConfig,
    car_id: int,
    compound_name: str,
    weather: _Weather,
) -> _Lap:
    tyres = config.tyres
    model = config.laps
    compound = config.compounds[compound_name]
    car = config.cars[car_id - 1]

    track_temp = (
        weather.track_base_c
        + weather.track_drift_c_per_lap * row["lap_number"]
        + rng.normal(0, config.weather.temp_noise_c)
    )
    air_temp = track_temp - weather.air_gap_c + rng.normal(0, config.weather.temp_noise_c)

    reference_time = circuit.length_m / (circuit.reference_speed_kph / 3.6)
    pace = 1 + (car.lap_time_offset_pct + compound.lap_time_offset_pct) / 100
    lap_time = (
        reference_time * pace
        + compound.degradation_s_per_lap * (lap_in_stint - 1)
        + model.warmup_penalty_s * exp(-(lap_in_stint - 1) / model.warmup_penalty_tau_laps)
        + rng.normal(0, model.time_noise_s)
        + (model.pit_penalty_s if row["is_pit_lap"] else 0.0)
    )
    shares = (
        circuit.sector_shares[0] + rng.normal(0, model.sector_share_noise),
        circuit.sector_shares[1] + rng.normal(0, model.sector_share_noise),
    )
    max_speed = circuit.reference_speed_kph * rng.uniform(
        model.max_speed_ratio.min, model.max_speed_ratio.max
    )

    warmup = 1 - exp(-lap_in_stint / tyres.warmup_tau_laps)
    noise = config.measurement_noise
    tyre_temps: dict[str, float] = {}
    temp_errors: dict[str, float] = {}
    pressure_offsets: dict[str, float] = {}
    for position in TYRE_POSITIONS:
        plateau = (
            compound.base_temp_c
            + tyres.track_temp_sensitivity * (track_temp - tyres.reference_track_temp_c)
            + _position_delta(position, circuit, config)
        )
        tyre_temps[position] = float(
            tyres.blanket_temp_c
            + (plateau - tyres.blanket_temp_c) * warmup
            + rng.normal(0, tyres.temp_noise_c)
        )
        temp_errors[position] = float(rng.normal(0, noise.tyre_temp_c))
        pressure_offsets[position] = float(rng.normal(0, noise.tyre_pressure_bar))

    return _Lap(
        row={
            **row,
            "track_temp_c": round(float(track_temp), 2),
            "air_temp_c": round(float(air_temp), 2),
        },
        lap_in_stint=lap_in_stint,
        lap_time_s=float(lap_time),
        sector_shares=(float(shares[0]), float(shares[1])),
        sector_extra_s=[0.0, 0.0, 0.0],
        max_speed_kph=float(max_speed),
        length_m=circuit.length_m,
        session_type=session_type,
        tyre_temp_c=tyre_temps,
        temp_error_c=temp_errors,
        pressure_offset_bar=pressure_offsets,
    )


def _inject_anomalies(
    laps: list[_Lap], config: SyntheticConfig, rng: np.random.Generator
) -> list[Row]:
    """Modifie des tours ordinaires (une anomalie au plus par tour)."""
    plan = config.anomalies
    kinds = (
        ["tyre_overheat"] * plan.tyre_overheat.count
        + ["pressure_drop"] * plan.pressure_drop.count
        + ["slow_lap"] * plan.slow_lap.count
    )
    eligible = [
        lap
        for lap in laps
        if lap.session_type != "qualifying"
        and not lap.row["is_pit_lap"]
        and lap.lap_in_stint >= plan.first_lap_in_stint
    ]
    if len(kinds) > len(eligible):
        raise ValueError(
            f"{len(kinds)} anomalies demandées pour {len(eligible)} tours éligibles seulement"
        )
    chosen = rng.choice(len(eligible), size=len(kinds), replace=False)

    truth: list[Row] = []
    for kind, index in zip(kinds, chosen, strict=True):
        lap = eligible[int(index)]
        position = TYRE_POSITIONS[int(rng.integers(len(TYRE_POSITIONS)))]
        if kind == "tyre_overheat":
            bounds = plan.tyre_overheat.delta_c
            delta = float(rng.uniform(bounds.min, bounds.max))
            lap.tyre_temp_c[position] += delta
            description = f"Surchauffe du pneu {position} : environ +{delta:.1f} °C"
        elif kind == "pressure_drop":
            bounds = plan.pressure_drop.delta_bar
            delta = float(rng.uniform(bounds.min, bounds.max))
            lap.pressure_offset_bar[position] -= delta
            description = f"Chute de pression du pneu {position} : environ -{delta:.2f} bar"
        else:
            bounds = plan.slow_lap.delta_s
            delta = float(rng.uniform(bounds.min, bounds.max))
            sector = int(rng.integers(3))
            lap.lap_time_s += delta
            lap.sector_extra_s[sector] += delta
            description = f"Tour lent : environ +{delta:.1f} s dans le secteur {sector + 1}"
        truth.append({"type": kind, "lap_id": lap.row["lap_id"], "description": description})
    return sorted(truth, key=lambda row: row["lap_id"])


def _lap_rows(laps: list[_Lap], config: SyntheticConfig) -> tuple[list[Row], list[Row], list[Row]]:
    """Lignes arrondies de `lap`, `lap_sector` et `tyre_lap`."""
    lap_rows: list[Row] = []
    sector_rows: list[Row] = []
    tyre_rows: list[Row] = []
    for lap in laps:
        lap_id = lap.row["lap_id"]
        lap_time = round(lap.lap_time_s, 3)
        lap_rows.append(
            {
                **lap.row,
                "lap_time_s": lap_time,
                "max_speed_kph": round(lap.max_speed_kph, 2),
                "avg_speed_kph": round(lap.length_m / lap_time * 3.6, 2),
            }
        )
        # Parts calculées sans l'anomalie, puis surcoût ajouté à son secteur. Le troisième
        # secteur est le complément : la somme des secteurs vaut le temps au tour.
        clean_time = lap.lap_time_s - sum(lap.sector_extra_s)
        first = round(clean_time * lap.sector_shares[0] + lap.sector_extra_s[0], 3)
        second = round(clean_time * lap.sector_shares[1] + lap.sector_extra_s[1], 3)
        third = round(lap_time - first - second, 3)
        sector_rows.extend(
            {"lap_id": lap_id, "sector": sector, "sector_time_s": value}
            for sector, value in enumerate((first, second, third), start=1)
        )
        tyre_rows.extend(
            {
                "lap_id": lap_id,
                "position": position,
                "temp_c": round(lap.tyre_temp_c[position] + lap.temp_error_c[position], 2),
                "pressure_bar": round(
                    _pressure_bar(lap.tyre_temp_c[position], config)
                    + lap.pressure_offset_bar[position],
                    3,
                ),
            }
            for position in TYRE_POSITIONS
        )
    return lap_rows, sector_rows, tyre_rows


def generate(config: SyntheticConfig) -> SyntheticData:
    """Jeu complet et vérité terrain. Même configuration, mêmes données."""
    base_seed, anomaly_seed = np.random.SeedSequence(config.seed).spawn(2)
    tables, laps = _simulate(config, np.random.default_rng(base_seed))
    truth = _inject_anomalies(laps, config, np.random.default_rng(anomaly_seed))
    tables["lap"], tables["lap_sector"], tables["tyre_lap"] = _lap_rows(laps, config)
    dataset = TelemetryDataset(**{name: _frame(name, rows) for name, rows in tables.items()})
    return SyntheticData(
        dataset=dataset, anomalies=pd.DataFrame(truth, columns=list(ANOMALY_COLUMNS))
    )

"""Runs source inventés, générés de façon analytique (aucune donnée réelle, aucun aléa).

Un tour dure `lap_durations_s[k]` secondes et compte `round(durée * fréquence) + 1` échantillons
(le dernier tombe exactement sur la fin du tour). La vitesse oscille autour de 180 km/h :
la distance d'un tour de 20 s vaut donc environ 1000 m.
"""

import datetime as dt
from collections.abc import Mapping, Sequence

import numpy as np
import pandas as pd

from race_telemetry_agent.db.schema import TYRE_POSITIONS
from race_telemetry_agent.pipeline import Car, Circuit, Driver, RawRun, Team
from race_telemetry_agent.pipeline.model import TYRE_MEASURES, tyre_column

CIRCUIT = Circuit(1, "Circuit Imaginaire", 1000.0, "clockwise", 300.0, 650.0)
CAR = Car(1, Team(1, "Écurie Imaginaire"), "Voiture Imaginaire")
DRIVER = Driver(1, "Pilote Imaginaire")


def lap_frame(duration_s: float, rate_hz: int, lap_index: int) -> pd.DataFrame:
    count = round(duration_s * rate_hz) + 1
    t = np.arange(count) / rate_hz
    t[-1] = duration_s
    speed = 180.0 + 40.0 * np.sin(2 * np.pi * t / duration_s)
    distance = np.concatenate([[0.0], np.cumsum((speed[1:] + speed[:-1]) / 2 / 3.6 * np.diff(t))])
    data: dict[str, np.ndarray] = {"t_lap_s": t, "distance_m": distance, "speed_kph": speed}
    for index, position in enumerate(TYRE_POSITIONS):
        temp = 80.0 + 2.0 * lap_index + index + 5.0 * t / duration_s
        values = {
            "temp_c": temp,
            "pressure_bar": 1.8 + 0.004 * (temp - 80.0) + 0.01 * index,
            "slip_angle_deg": 3.0 * np.sin(2 * np.pi * t / duration_s + index),
            "slip_ratio": 0.02 * np.cos(2 * np.pi * t / duration_s),
        }
        for measure in TYRE_MEASURES:
            data[tyre_column(measure, position)] = values[measure]
    return pd.DataFrame(data)


def make_raw_run(
    lap_durations_s: Sequence[float] = (21.0, 20.0, 20.5, 22.0),
    *,
    run_id: int = 7,
    rate_hz: int = 100,
    circuit: Circuit = CIRCUIT,
    incident_laps: frozenset[int] = frozenset(),
    status_overrides: Mapping[int, str] | None = None,
) -> RawRun:
    frames = [lap_frame(d, rate_hz, k) for k, d in enumerate(lap_durations_s)]
    return RawRun(
        run_id=run_id,
        circuit=circuit,
        car=CAR,
        driver=DRIVER,
        tyre_type="Gomme Imaginaire",
        run_date=dt.date(2025, 3, 1),
        track_temp_c=31.0,
        air_temp_c=19.0,
        sample_rate_hz=rate_hz,
        samples=pd.concat(frames, ignore_index=True),
        incident_laps=incident_laps,
        status_overrides=status_overrides or {},
    )


def with_samples(raw: RawRun, samples: pd.DataFrame) -> RawRun:
    return RawRun(
        run_id=raw.run_id,
        circuit=raw.circuit,
        car=raw.car,
        driver=raw.driver,
        tyre_type=raw.tyre_type,
        run_date=raw.run_date,
        track_temp_c=raw.track_temp_c,
        air_temp_c=raw.air_temp_c,
        sample_rate_hz=raw.sample_rate_hz,
        samples=samples,
        incident_laps=raw.incident_laps,
        status_overrides=raw.status_overrides,
    )

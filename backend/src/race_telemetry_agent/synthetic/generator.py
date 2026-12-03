"""Générateur de runs synthétiques à 100 Hz : `SyntheticDataSource`.

Le réalisme des courbes prime sur la précision physique. Pour chaque tour :
1. un profil de vitesse le long de la distance (limites en ligne droite et en virage, passes
   d'accélération et de freinage, vectorisées) ;
2. converti en temps, puis échantillonné à `source_rate_hz` (temps au tour arrondi à 10 ms) ;
3. accélérations longitudinale et latérale → charge, sollicitation et glissement de chaque roue.
La température suit la sollicitation avec un retard (constante de temps du pneu) et persiste
d'un tour à l'autre ; la pression suit la loi des gaz ; bruit de mesure et trous de capteur.

Les runs passent ensuite par `prepare_run`, comme les données réelles. Un seul générateur
aléatoire par run (graine fixe) : les mêmes paramètres redonnent les mêmes données.
"""

import datetime as dt
import math
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt
import pandas as pd

from race_telemetry_agent.db.schema import TYRE_POSITIONS
from race_telemetry_agent.pipeline import Car, Circuit, Driver, RawRun, Team
from race_telemetry_agent.pipeline.model import TYRE_MEASURES, tyre_column
from race_telemetry_agent.pipeline.source import SourceKind
from race_telemetry_agent.synthetic.config import (
    CircuitConfig,
    DriverConfig,
    SyntheticConfig,
    TyreTypeConfig,
)

FloatArray = npt.NDArray[np.float64]
KELVIN = 273.15
FRONT = (True, True, False, False)  # FL, FR, RL, RR
LEFT = (True, False, True, False)


@dataclass(frozen=True, slots=True)
class RunPlan:
    run_id: int
    circuit: CircuitConfig
    driver: DriverConfig
    tyre: TyreTypeConfig
    laps: int
    track_temp_c: float
    air_temp_c: float
    run_date: dt.date
    incident_laps: frozenset[int]


def plan_runs(config: SyntheticConfig) -> list[RunPlan]:
    """Liste déterministe des runs : chaque pilote sur chaque circuit, plus des extras."""
    rng = np.random.default_rng([config.seed, 0])
    spec = config.runs
    pairs = [(d, c) for d in config.drivers for c in config.circuits]
    chosen = [pairs[i] for _ in range(spec.per_pair) for i in range(len(pairs))]
    extra = rng.choice(len(pairs), size=spec.extra, replace=spec.extra > len(pairs))
    chosen += [pairs[int(i)] for i in extra]
    plans = []
    previous_runs: Counter[tuple[int, int]] = Counter()
    for index, (driver, circuit) in enumerate(chosen):
        run_id = index + 1
        pair = (driver.driver_id, circuit.circuit_id)
        # Le type de pneu change d'un pilote à l'autre et d'un run à l'autre d'un même couple :
        # chaque circuit voit tous les types, et un pilote les compare sur un même circuit.
        tyre = config.tyre_types[
            (config.drivers.index(driver) + previous_runs[pair]) % len(config.tyre_types)
        ]
        previous_runs[pair] += 1
        laps = int(rng.integers(spec.laps_min, spec.laps_max + 1))
        track = round(float(rng.uniform(spec.track_temp_c.min, spec.track_temp_c.max)), 1)
        below = float(rng.uniform(spec.air_below_track_c.min, spec.air_below_track_c.max))
        draws = rng.random(max(laps - 2, 0))
        candidates = [
            n
            for n, draw in zip(range(2, laps), draws, strict=False)
            if draw < spec.incident_probability
        ]
        incidents = frozenset(candidates[: max(laps - 3, 0)])  # au moins un tour normal
        plans.append(
            RunPlan(
                run_id=run_id,
                circuit=circuit,
                driver=driver,
                tyre=tyre,
                laps=laps,
                track_temp_c=track,
                air_temp_c=round(track - below, 1),
                run_date=spec.first_date + dt.timedelta(days=index // spec.runs_per_day),
                incident_laps=incidents,
            )
        )
    return plans


# --- Circuit ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Track:
    s: FloatArray  # distance, de 0 à la longueur exacte
    radius: FloatArray  # rayon en virage, +inf en ligne droite
    corner_id: npt.NDArray[np.intp]  # numéro du virage, -1 en ligne droite
    curvature: FloatArray  # signée (gauche positive), lissée
    corner_count: int


def _smooth(values: FloatArray, window_points: int) -> FloatArray:
    window = max(1, window_points | 1)  # impair
    padded = np.pad(values, window // 2, mode="edge")
    return np.convolve(padded, np.full(window, 1 / window), mode="valid")


def _build_track(circuit: CircuitConfig, ds_m: float, smoothing_m: float) -> _Track:
    length = circuit.length_m
    s = np.linspace(0.0, length, round(length / ds_m) + 1)
    ends = np.cumsum([seg.length_m for seg in circuit.segments])
    index = np.minimum(np.searchsorted(ends, s, side="right"), len(circuit.segments) - 1)
    radius = np.full(len(s), np.inf)
    corner_id = np.full(len(s), -1, dtype=np.intp)
    curvature = np.zeros(len(s))
    corners = [i for i, seg in enumerate(circuit.segments) if seg.kind == "corner"]
    for number, segment_index in enumerate(corners):
        segment = circuit.segments[segment_index]
        assert segment.radius_m is not None
        here = index == segment_index
        radius[here] = segment.radius_m
        corner_id[here] = number
        curvature[here] = (1 if segment.side == "left" else -1) / segment.radius_m
    return _Track(s, radius, corner_id, _smooth(curvature, round(smoothing_m / ds_m)), len(corners))


# --- Profil de vitesse ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Lap:
    """Un tour échantillonné à la fréquence source."""

    t: FloatArray
    distance: FloatArray
    speed_mps: FloatArray
    a_long: FloatArray
    a_lat: FloatArray  # signée, gauche positive


def _simulate_lap(
    config: SyntheticConfig,
    track: _Track,
    *,
    corner_scale: float,
    top_scale: float,
    lap_scale: float,
    start_kph: float | None,
    end_kph: float | None,
    incident_corner: int | None,
) -> _Lap:
    physics = config.physics
    g = physics.gravity_mps2
    s = track.s
    limit = np.full(len(s), physics.top_speed_kph / 3.6 * top_scale)
    apex = np.sqrt(physics.lat_g_max * g * np.where(np.isfinite(track.radius), track.radius, 1.0))
    limit = np.where(track.corner_id >= 0, np.minimum(limit, apex * corner_scale), limit)
    if incident_corner is not None:
        limit = np.where(
            track.corner_id == incident_corner, limit * physics.incident_corner_scale, limit
        )
    limit = limit * lap_scale
    if start_kph is not None:
        limit[0] = min(limit[0], start_kph / 3.6)
    if end_kph is not None:
        limit[-1] = min(limit[-1], end_kph / 3.6)
    squared = limit**2
    accel, brake = physics.accel_mps2, physics.brake_mps2
    forward = 2 * accel * s + np.minimum.accumulate(squared - 2 * accel * s)
    backward = -2 * brake * s + np.minimum.accumulate((squared + 2 * brake * s)[::-1])[::-1]
    speed = np.sqrt(np.minimum(forward, backward))

    seconds = np.concatenate([[0.0], np.cumsum(np.diff(s) / ((speed[1:] + speed[:-1]) / 2))])
    window = round(physics.smoothing_m / physics.ds_m)
    a_long = _smooth(np.gradient(speed**2 / 2, s), window)
    a_lat = speed**2 * track.curvature

    lap_time = round(float(seconds[-1]), 2)  # le chronomètre est au centième
    rate = config.source_rate_hz
    count = round(lap_time * rate) + 1
    t = np.arange(count) / rate
    return _Lap(
        t=t,
        distance=np.interp(t, seconds, s),
        speed_mps=np.interp(t, seconds, speed),
        a_long=np.interp(t, seconds, a_long),
        a_lat=np.interp(t, seconds, a_lat),
    )


# --- Pneus ------------------------------------------------------------------------------


def _stress(config: SyntheticConfig, a_long: FloatArray, a_lat: FloatArray) -> FloatArray:
    """Sollicitation de chaque roue, forme (4, n) : charge et usage de l'adhérence."""
    g = config.physics.gravity_mps2
    thermal = config.thermal
    lat_g, long_g = a_lat / g, a_long / g
    use = 0.7 * np.abs(lat_g) / config.physics.lat_g_max + 0.3 * np.minimum(
        np.abs(long_g) / 2.0, 1.0
    )
    rows = []
    for front, left in zip(FRONT, LEFT, strict=True):
        load = 1.0 + thermal.load_lat_coeff * lat_g * (-1 if left else 1)
        load += thermal.load_long_coeff * long_g * (-1 if front else 1)
        rows.append(np.maximum(load, 0.2) * use)
    return np.array(rows)


def _heat_wheels(
    config: SyntheticConfig, plan: RunPlan, laps: list[_Lap], start_temp: FloatArray
) -> list[FloatArray]:
    """Température de chaque roue, forme (4, n) par tour, en continu sur tout le run."""
    step = max(1, config.source_rate_hz // 10)
    thermal = config.thermal
    tyre = plan.tyre
    state = start_temp.copy()
    result: list[FloatArray] = []
    previous_end = 0.0
    for number, lap in enumerate(laps):
        keep = np.arange(0, len(lap.t), step)
        if keep[-1] != len(lap.t) - 1:
            keep = np.append(keep, len(lap.t) - 1)
        wear = 1.0 + tyre.wear_per_lap * number * thermal.wear_heat_factor
        target = (
            plan.track_temp_c
            + thermal.base_offset_c
            + tyre.heat_gain_c * wear * _stress(config, lap.a_long[keep], lap.a_lat[keep])
        )
        factor = np.exp(-np.diff(lap.t[keep], prepend=lap.t[keep][0]) / tyre.tau_s)
        coarse = np.empty_like(target)
        for i in range(len(keep)):
            state = target[:, i] + (state - target[:, i]) * factor[i]
            coarse[:, i] = state
        result.append(np.array([np.interp(lap.t, lap.t[keep], row) for row in coarse]))
        previous_end += lap.t[-1]
    return result


# --- Run --------------------------------------------------------------------------------


class SyntheticDataSource:
    """Source de données synthétiques : même interface que les données réelles."""

    def __init__(self, config: SyntheticConfig) -> None:
        self._config = config
        self._tracks = {
            c.circuit_id: _build_track(c, config.physics.ds_m, config.physics.smoothing_m)
            for c in config.circuits
        }
        self._teams = {t.team_id: Team(t.team_id, t.name) for t in config.teams}
        self._cars = {c.car_id: Car(c.car_id, self._teams[c.team_id], c.label) for c in config.cars}

    @property
    def kind(self) -> SourceKind:
        return "synthetic"

    @property
    def config(self) -> SyntheticConfig:
        return self._config

    def iter_runs(self) -> Iterator[RawRun]:
        for plan in plan_runs(self._config):
            yield self.make_run(plan)

    def make_run(self, plan: RunPlan) -> RawRun:
        config = self._config
        rng = np.random.default_rng([config.seed, 1, plan.run_id])
        car_cfg = next(c for c in config.cars if c.car_id == plan.driver.car_id)
        track = self._tracks[plan.circuit.circuit_id]
        laps: list[_Lap] = []
        for number in range(1, plan.laps + 1):
            out_or_in = number in (1, plan.laps)
            wear = 1.0 - plan.tyre.wear_per_lap * (number - 1)
            pace = 1.0 + float(rng.normal(0.0, config.noise.lap_pace_sigma))
            incident = (
                int(rng.integers(track.corner_count)) if number in plan.incident_laps else None
            )
            laps.append(
                _simulate_lap(
                    config,
                    track,
                    corner_scale=plan.driver.skill * plan.tyre.grip * wear * pace,
                    top_scale=car_cfg.performance,
                    lap_scale=config.physics.out_in_lap_scale if out_or_in else 1.0,
                    # Vitesse continue d'un tour à l'autre ; le premier part des stands.
                    start_kph=(
                        config.physics.pit_speed_kph
                        if not laps
                        else float(laps[-1].speed_mps[-1] * 3.6)
                    ),
                    end_kph=config.physics.pit_speed_kph if number == plan.laps else None,
                    incident_corner=incident,
                )
            )
        start_temp = plan.track_temp_c + config.thermal.cold_start_offset_c + rng.normal(0, 0.5, 4)
        temps = _heat_wheels(config, plan, laps, start_temp)
        cold = np.array(
            [
                plan.tyre.cold_pressure_front_bar if front else plan.tyre.cold_pressure_rear_bar
                for front in FRONT
            ]
        ) + rng.normal(0.0, config.thermal.reference_cold_pressure_jitter_bar, 4)
        frames = [
            self._frame(plan, lap, temp, cold, start_temp, rng)
            for lap, temp in zip(laps, temps, strict=True)
        ]
        circuit = plan.circuit
        return RawRun(
            run_id=plan.run_id,
            circuit=Circuit(
                circuit.circuit_id,
                circuit.name,
                circuit.length_m,
                circuit.direction,
                round(circuit.sector_fractions[0] * circuit.length_m, 1),
                round(circuit.sector_fractions[1] * circuit.length_m, 1),
            ),
            car=self._cars[plan.driver.car_id],
            driver=Driver(plan.driver.driver_id, plan.driver.alias),
            tyre_type=plan.tyre.name,
            run_date=plan.run_date,
            track_temp_c=plan.track_temp_c,
            air_temp_c=plan.air_temp_c,
            sample_rate_hz=config.source_rate_hz,
            samples=pd.concat(frames, ignore_index=True),
            incident_laps=plan.incident_laps,
        )

    def _frame(
        self,
        plan: RunPlan,
        lap: _Lap,
        temp: FloatArray,
        cold: FloatArray,
        start_temp: FloatArray,
        rng: np.random.Generator,
    ) -> pd.DataFrame:
        config = self._config
        noise = config.noise
        count = len(lap.t)
        g = config.physics.gravity_mps2
        lat_g, long_g = lap.a_lat / g, lap.a_long / g
        speed = np.maximum(lap.speed_mps * 3.6 + rng.normal(0.0, noise.speed_kph, count), 0.0)
        data: dict[str, FloatArray] = {
            "t_lap_s": lap.t,
            "distance_m": lap.distance,
            "speed_kph": speed,
        }
        measures: dict[str, list[FloatArray]] = {m: [] for m in TYRE_MEASURES}
        for w, (front, _left) in enumerate(zip(FRONT, LEFT, strict=True)):
            kelvin = temp[w] + KELVIN
            angle_gain = (
                config.tyre.slip_angle_front_deg_per_g
                if front
                else config.tyre.slip_angle_rear_deg_per_g
            )
            ratio_gain = (
                config.tyre.slip_ratio_front_per_g if front else config.tyre.slip_ratio_rear_per_g
            )
            measures["temp_c"].append(temp[w] + rng.normal(0.0, noise.temp_c, count))
            measures["pressure_bar"].append(
                cold[w] * kelvin / (start_temp[w] + KELVIN)
                + rng.normal(0.0, noise.pressure_bar, count)
            )
            measures["slip_angle_deg"].append(
                angle_gain * lat_g / plan.tyre.grip + rng.normal(0.0, noise.slip_angle_deg, count)
            )
            measures["slip_ratio"].append(
                ratio_gain * long_g + rng.normal(0.0, noise.slip_ratio, count)
            )
        for w, position in enumerate(TYRE_POSITIONS):
            for measure in TYRE_MEASURES:
                values = measures[measure][w]
                values[rng.random(count) < noise.missing_rate] = math.nan
                data[tyre_column(measure, position)] = values
        return pd.DataFrame(data)

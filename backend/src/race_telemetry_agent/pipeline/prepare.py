"""Une seule fonction transforme un run source en lignes canoniques : `prepare_run`.

Partagée par toutes les sources. Définitions (ADR 0004 et plan de l'étape 2) :
- un nouveau tour commence quand `t_lap_s` repart en arrière ;
- rééchantillonnage : un point sur `source_rate / target_rate`, plus le dernier échantillon du
  tour (fin exacte) s'il n'est pas déjà retenu ; `sample_index` numérote les points retenus ;
- un tour part de `t_lap_s` = 0 ou d'une période d'échantillonnage (chrono remis à zéro entre
  deux mesures) ; les échantillons gardent leur `t_lap_s` d'origine, sans décalage ;
- temps au tour = dernier `t_lap_s` du tour ; contrôle : (dernier - premier) doit coïncider, à la
  tolérance près, avec (n - 1) / fréquence (détecte les trous d'échantillons) ;
- toutes les valeurs sont arrondies (`DECIMALS`) AVANT agrégation : moyennes et maxima sont donc
  recalculables exactement depuis les lignes stockées ;
- secteurs : temps cumulés interpolés au franchissement des bornes (données à pleine
  fréquence), arrondis, puis différences : leur somme est exactement le temps au tour ;
- valeurs de pneu absentes : `None` (jamais `NaN`), ignorées par les agrégats.

Les erreurs citent le run, le tour et des noms canoniques, jamais une valeur ni un nom source.
Limite connue : à 10 Hz, un pic de slip plus court que 0,1 s peut être perdu.
"""

import itertools
import math
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from race_telemetry_agent.db.bounds import BOUNDS
from race_telemetry_agent.db.schema import DIRECTIONS, LAP_STATUSES, TYRE_POSITIONS
from race_telemetry_agent.pipeline.model import (
    CAR_CHANNELS,
    REQUIRED_COLUMNS,
    TYRE_MEASURES,
    CanonicalLap,
    CanonicalRun,
    RawRun,
    SampleRow,
    SectorRow,
    TyreLapRow,
    TyreSampleRow,
    tyre_column,
)

# Identifiant de tour déterministe : `run_id * LAP_ID_STRIDE + numéro de tour` (ADR 0004).
# Hypothèse : moins de LAP_ID_STRIDE tours par run, vérifiée dans `prepare_run`.
LAP_ID_STRIDE = 1000

# Décimales conservées par canal (millisecondes, centièmes de km/h, ...).
DECIMALS = {
    "t_lap_s": 3,
    "t_run_s": 3,
    "distance_m": 3,
    "speed_kph": 3,
    "temp_c": 3,
    "pressure_bar": 4,
    "slip_angle_deg": 4,
    "slip_ratio": 5,
}

# Marge relative sur le premier t_lap_s d'un tour (au plus une période d'échantillonnage).
START_MARGIN = 1.01

FloatArray = npt.NDArray[np.float64]


class PipelineError(ValueError):
    """Run inexploitable. Le message ne contient ni valeur ni nom issu de la source."""


class RunRejectedError(PipelineError):
    """Run rejeté pour plusieurs tours : `messages` liste une erreur par tour fautif."""

    def __init__(self, messages: list[str]) -> None:
        super().__init__(chr(10).join(messages))
        self.messages = tuple(messages)


@dataclass(frozen=True, slots=True)
class PipelineConfig:
    """Paramètres de la chaîne ; sans valeur par défaut, ils viennent de la configuration."""

    target_rate_hz: int
    # Écart toléré entre le temps au tour et la durée comptée en échantillons.
    time_tolerance_s: float
    # Sous cette vitesse (km/h, valeur stockée), le slip ratio est mis à NULL : il n'a pas de
    # sens physique près de l'arrêt (division par une vitesse presque nulle).
    slip_ratio_min_speed_kph: float

    def __post_init__(self) -> None:
        if self.target_rate_hz <= 0:
            raise ValueError("target_rate_hz doit être positif")
        if not self.time_tolerance_s > 0:
            raise ValueError("time_tolerance_s doit être positif")
        if not self.slip_ratio_min_speed_kph >= 0:
            raise ValueError("slip_ratio_min_speed_kph doit être positif ou nul")


def _check_bounds(where: str, table: str, column: str, values: FloatArray) -> None:
    """Rejette toute valeur présente hors des bornes de la base (`NaN` = absente, ignorée).

    Le message ne cite que le lieu et le nom canonique `table.colonne`, jamais une valeur.
    """
    present = values[~np.isnan(values)]
    if not BOUNDS[table, column].contains(present).all():
        raise PipelineError(f"{where} : {table}.{column} hors bornes")


def lap_id_for(run_id: int, lap_number: int) -> int:
    return run_id * LAP_ID_STRIDE + lap_number


def prepare_run(raw: RawRun, config: PipelineConfig) -> CanonicalRun:
    """Convertit un run source en run canonique ; lève `PipelineError` s'il est inexploitable."""
    step = _decimation_step(raw, config)
    frame = raw.samples
    missing = [c for c in REQUIRED_COLUMNS if c not in frame.columns]
    if missing:
        raise PipelineError(f"run {raw.run_id} : colonnes canoniques absentes : {missing}")
    columns = {c: frame[c].to_numpy(dtype=np.float64) for c in REQUIRED_COLUMNS}
    _check_car_channels(raw.run_id, columns)

    _check_run_metadata(raw)
    bounds = _lap_bounds(columns["t_lap_s"])
    if not bounds:
        raise PipelineError(f"run {raw.run_id} : aucun échantillon")
    if len(bounds) >= LAP_ID_STRIDE:
        raise PipelineError(f"run {raw.run_id} : {LAP_ID_STRIDE} tours ou plus")
    numbers = set(range(1, len(bounds) + 1))
    _check_lap_numbers(raw, numbers)

    laps: list[CanonicalLap] = []
    errors: list[str] = []
    run_offset_s = 0.0
    for number, (start, stop) in enumerate(bounds, start=1):
        try:
            lap = _prepare_lap(
                raw,
                config,
                step,
                number,
                len(bounds),
                {c: v[start:stop] for c, v in columns.items()},
            )
        except PipelineError as error:
            errors.append(str(error))  # on continue : tous les tours fautifs sont listés
            continue
        laps.append(_with_run_time(lap, run_offset_s))
        run_offset_s += lap.lap_time_s
    if errors:
        raise RunRejectedError(errors)
    return CanonicalRun(
        run_id=raw.run_id,
        circuit=raw.circuit,
        car=raw.car,
        driver=raw.driver,
        tyre_type=raw.tyre_type,
        run_date=raw.run_date,
        track_temp_c=raw.track_temp_c,
        air_temp_c=raw.air_temp_c,
        sample_rate_hz=config.target_rate_hz,
        laps=tuple(laps),
    )


def _check_run_metadata(raw: RawRun) -> None:
    where = f"run {raw.run_id}"
    for column, value in (("track_temp_c", raw.track_temp_c), ("air_temp_c", raw.air_temp_c)):
        if value is not None:  # inconnu : rien à vérifier
            _check_bounds(where, "run", column, np.array([value]))
    circuit = raw.circuit
    for table, column, text in (
        ("team", "name", raw.car.team.name),
        ("car", "label", raw.car.label),
        ("driver", "alias", raw.driver.alias),
        ("circuit", "name", circuit.name),
        ("run", "tyre_type", raw.tyre_type),
    ):
        if not text.strip():
            raise PipelineError(f"{where} : {table}.{column} vide")
    if circuit.direction is not None and circuit.direction not in DIRECTIONS:
        raise PipelineError(f"{where} : circuit.direction invalide")
    _check_bounds(where, "circuit", "length_m", np.array([circuit.length_m]))
    if not 0 < circuit.sector1_end_m < circuit.sector2_end_m < circuit.length_m:
        raise PipelineError(f"{where} : circuit.sector1_end_m / sector2_end_m hors bornes")


def _decimation_step(raw: RawRun, config: PipelineConfig) -> int:
    source, target = raw.sample_rate_hz, config.target_rate_hz
    if source < target or source % target != 0:
        raise PipelineError(
            f"run {raw.run_id} : la fréquence source doit être un multiple entier de la "
            "fréquence cible"
        )
    return source // target


def _check_car_channels(run_id: int, columns: dict[str, FloatArray]) -> None:
    for channel in CAR_CHANNELS:
        if not np.isfinite(columns[channel]).all():
            raise PipelineError(f"run {run_id} : valeurs absentes ou infinies sur {channel}")
    for channel in ("distance_m", "speed_kph"):
        if (columns[channel] < 0).any():
            raise PipelineError(f"run {run_id} : valeurs négatives sur {channel}")
    for channel, values in columns.items():
        if channel not in CAR_CHANNELS and np.isinf(values).any():
            raise PipelineError(f"run {run_id} : valeurs infinies sur {channel}")


def _lap_bounds(t_lap: FloatArray) -> list[tuple[int, int]]:
    """Intervalles [début, fin[ de chaque tour : un tour s'arrête quand le temps recule."""
    if len(t_lap) == 0:
        return []
    cuts = [0, *(int(i) + 1 for i in np.flatnonzero(np.diff(t_lap) < 0)), len(t_lap)]
    return list(itertools.pairwise(cuts))


def _check_lap_numbers(raw: RawRun, numbers: set[int]) -> None:
    unknown = (set(raw.incident_laps) | set(raw.status_overrides)) - numbers
    if unknown:
        raise PipelineError(
            f"run {raw.run_id} : tours inconnus dans les statuts : {sorted(unknown)}"
        )
    bad = [n for n, status in raw.status_overrides.items() if status not in LAP_STATUSES]
    if bad:
        raise PipelineError(f"run {raw.run_id} : statut invalide pour les tours {sorted(bad)}")


def _lap_status(raw: RawRun, number: int, lap_count: int) -> str:
    """Priorité : statut imposé, puis incident déclaré, puis position dans le run."""
    if number in raw.status_overrides:
        return raw.status_overrides[number]
    if number in raw.incident_laps:
        return "incident"
    if number == 1:
        return "outlap"
    if number == lap_count:
        return "inlap"
    return "normal"


def _prepare_lap(
    raw: RawRun,
    config: PipelineConfig,
    step: int,
    number: int,
    lap_count: int,
    lap: dict[str, FloatArray],
) -> CanonicalLap:
    where = f"run {raw.run_id}, tour {number}"
    t_lap = lap["t_lap_s"]
    count = len(t_lap)
    if count < 2:
        raise PipelineError(f"{where} : moins de deux échantillons")
    if (np.diff(t_lap) <= 0).any():
        raise PipelineError(f"{where} : temps dans le tour non strictement croissant")
    period = 1 / raw.sample_rate_hz
    # Certains enregistreurs remettent le chrono à zéro entre deux mesures : le premier
    # échantillon vaut alors une période, pas zéro. Les deux départs sont acceptés.
    if not 0 <= t_lap[0] <= period * START_MARGIN:
        raise PipelineError(f"{where} : le temps dans le tour ne part pas de zéro")
    if (np.diff(lap["distance_m"]) < 0).any():
        raise PipelineError(f"{where} : distance décroissante")
    lap_time = float(np.round(t_lap[-1], DECIMALS["t_lap_s"]))
    counted = (count - 1) / raw.sample_rate_hz
    if abs(float(t_lap[-1] - t_lap[0]) - counted) > config.time_tolerance_s:
        raise PipelineError(f"{where} : temps au tour incohérent avec le nombre d'échantillons")
    if not lap_time > 0:
        raise PipelineError(f"{where} : temps au tour nul")

    keep = _kept_indices(count, step)
    stored = {c: _rounded(lap[c][keep], c) for c in CAR_CHANNELS}
    speeds = stored["speed_kph"]
    for channel in CAR_CHANNELS:
        _check_bounds(where, "sample", channel, stored[channel])
    samples = tuple(
        SampleRow(i, float(t), float(t), float(d), float(v))  # t_run_s ajouté ensuite
        for i, (t, d, v) in enumerate(
            zip(stored["t_lap_s"], stored["distance_m"], speeds, strict=True)
        )
    )
    tyre_samples, tyre_laps = _tyre_rows(where, lap, keep, speeds, config)
    avg_speed = min(math.fsum(speeds.tolist()) / len(speeds), float(speeds.max()))
    _check_bounds(where, "lap", "lap_time_s", np.array([lap_time]))
    _check_bounds(where, "lap", "avg_speed_kph", np.array([avg_speed]))
    return CanonicalLap(
        lap_id=lap_id_for(raw.run_id, number),
        lap_number=number,
        lap_status=_lap_status(raw, number, lap_count),
        lap_time_s=lap_time,
        avg_speed_kph=avg_speed,
        max_speed_kph=float(speeds.max()),
        samples=samples,
        tyre_samples=tyre_samples,
        sectors=_sectors(raw, where, lap, lap_time),
        tyre_laps=tyre_laps,
    )


def _kept_indices(count: int, step: int) -> npt.NDArray[np.intp]:
    keep = np.arange(0, count, step, dtype=np.intp)
    if keep[-1] != count - 1:
        keep = np.append(keep, count - 1)
    return keep


def _rounded(values: FloatArray, channel: str) -> FloatArray:
    return np.round(values, DECIMALS[channel])


def _optional(values: FloatArray) -> list[float | None]:
    """Liste Python où `NaN` devient `None` (NULL en base)."""
    missing = np.isnan(values)
    return [None if gone else float(v) for v, gone in zip(values, missing, strict=True)]


def _tyre_rows(
    where: str,
    lap: dict[str, FloatArray],
    keep: npt.NDArray[np.intp],
    speeds: FloatArray,
    config: PipelineConfig,
) -> tuple[tuple[TyreSampleRow, ...], tuple[TyreLapRow, ...]]:
    sample_rows: list[TyreSampleRow] = []
    lap_rows: list[TyreLapRow] = []
    for position in TYRE_POSITIONS:
        rounded = {m: _rounded(lap[tyre_column(m, position)][keep], m) for m in TYRE_MEASURES}
        # Avant le contrôle des bornes : près de l'arrêt, la valeur source n'est pas fiable.
        rounded["slip_ratio"] = np.where(
            speeds < config.slip_ratio_min_speed_kph, np.nan, rounded["slip_ratio"]
        )
        for measure, values in rounded.items():
            _check_bounds(f"{where}, roue {position}", "tyre_sample", measure, values)
        series = {m: _optional(values) for m, values in rounded.items()}
        for i in range(len(keep)):
            sample_rows.append(
                TyreSampleRow(
                    position,
                    i,
                    series["temp_c"][i],
                    series["pressure_bar"][i],
                    series["slip_angle_deg"][i],
                    series["slip_ratio"][i],
                )
            )
        temp = _stats(series["temp_c"])
        pressure = _stats(series["pressure_bar"])
        lap_rows.append(TyreLapRow(position, *temp, *pressure))
    return tuple(sample_rows), tuple(lap_rows)


def _stats(values: list[float | None]) -> tuple[float | None, float | None, float | None]:
    """(moyenne, minimum, maximum) des valeurs présentes ; tout à `None` s'il n'y en a aucune."""
    present = [v for v in values if v is not None]
    if not present:
        return None, None, None
    low, high = min(present), max(present)
    # La somme exacte divisée peut dépasser les bornes d'un ulp : on borne.
    mean = min(max(math.fsum(present) / len(present), low), high)
    return mean, low, high


def _crossing_time(distance: FloatArray, t_lap: FloatArray, bound: float) -> float | None:
    """Temps de franchissement d'une borne (interpolation linéaire), `None` si non atteinte."""
    if distance[-1] < bound:
        return None
    index = int(np.searchsorted(distance, bound, side="left"))
    if index == 0 or distance[index] == bound:
        return float(t_lap[index])
    d0, d1 = distance[index - 1], distance[index]
    fraction = (bound - d0) / (d1 - d0)
    return float(t_lap[index - 1] + fraction * (t_lap[index] - t_lap[index - 1]))


def _sectors(
    raw: RawRun, where: str, lap: dict[str, FloatArray], lap_time: float
) -> tuple[SectorRow, ...]:
    decimals = DECIMALS["t_lap_s"]
    first = _crossing_time(lap["distance_m"], lap["t_lap_s"], raw.circuit.sector1_end_m)
    second = _crossing_time(lap["distance_m"], lap["t_lap_s"], raw.circuit.sector2_end_m)
    rows: list[SectorRow] = []
    if first is None:
        return ()
    c1 = round(first, decimals)
    rows.append(SectorRow(1, c1))
    if second is not None:
        c2 = round(second, decimals)
        rows.append(SectorRow(2, round(c2 - c1, decimals)))
        rows.append(SectorRow(3, round(lap_time - c2, decimals)))
    if any(not row.sector_time_s > 0 for row in rows):
        raise PipelineError(f"{where} : temps de secteur nul ou négatif")
    return tuple(rows)


def _with_run_time(lap: CanonicalLap, offset_s: float) -> CanonicalLap:
    """Ajoute le temps depuis le début du run (cumul des temps au tour précédents)."""
    decimals = DECIMALS["t_run_s"]
    samples = tuple(
        row._replace(t_run_s=round(offset_s + row.t_lap_s, decimals)) for row in lap.samples
    )
    return CanonicalLap(
        lap_id=lap.lap_id,
        lap_number=lap.lap_number,
        lap_status=lap.lap_status,
        lap_time_s=lap.lap_time_s,
        avg_speed_kph=lap.avg_speed_kph,
        max_speed_kph=lap.max_speed_kph,
        samples=samples,
        tyre_samples=lap.tyre_samples,
        sectors=lap.sectors,
        tyre_laps=lap.tyre_laps,
    )

"""Bornes physiques des colonnes décimales, définies une seule fois.

Utilisées par `db/schema.py` (qui en tire les contraintes CHECK) et par la validation du
pipeline (`pipeline.prepare`), qui rejette une valeur hors bornes AVANT toute insertion : un
message d'erreur PostgreSQL contient la ligne entière, donc des valeurs, que les logs et les
erreurs ne doivent pas reproduire.

Toute borne exclut aussi `NaN` et l'infini (PostgreSQL juge `NaN` plus grand que tout).
Les relations entre colonnes (ordre des secteurs, `t_run_s >= t_lap_s`, `max >= moyenne`)
restent écrites à la main, dans le schéma et dans le pipeline.
"""

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt


@dataclass(frozen=True, slots=True)
class Bound:
    """Intervalle de valeurs finies ; `None` = non borné de ce côté."""

    low: float | None = None
    high: float | None = None
    low_inclusive: bool = True
    high_inclusive: bool = True

    def contains(self, values: npt.NDArray[np.float64]) -> npt.NDArray[np.bool_]:
        ok = np.isfinite(values)
        if self.low is not None:
            ok &= values >= self.low if self.low_inclusive else values > self.low
        if self.high is not None:
            ok &= values <= self.high if self.high_inclusive else values < self.high
        return ok

    def check_sql(self, column: str) -> str:
        """Condition SQL équivalente, qui refuse aussi `NaN` et l'infini."""
        if (
            self.low is not None
            and self.high is not None
            and self.low_inclusive
            and self.high_inclusive
        ):
            return f"{column} BETWEEN {self.low:g} AND {self.high:g}"
        parts = [
            _side(column, self.low, ">=" if self.low_inclusive else ">", "'-Infinity'"),
            _side(column, self.high, "<=" if self.high_inclusive else "<", "'Infinity'"),
        ]
        return " AND ".join(parts)


def _side(column: str, limit: float | None, operator: str, infinity: str) -> str:
    if limit is not None:
        return f"{column} {operator} {limit:g}"
    return f"{column} {'>' if infinity[1] == '-' else '<'} {infinity}"


@dataclass(frozen=True, slots=True)
class ColumnBound:
    table: str
    column: str
    constraint: str  # nom court du CHECK dans `db/schema.py`
    bound: Bound


COLUMN_BOUNDS: tuple[ColumnBound, ...] = (
    ColumnBound("circuit", "length_m", "length_valid", Bound(0, 50000, low_inclusive=False)),
    ColumnBound("run", "track_temp_c", "track_temp_range", Bound(0, 100)),
    ColumnBound("run", "air_temp_c", "air_temp_range", Bound(0, 100)),
    ColumnBound("lap", "lap_time_s", "lap_time_valid", Bound(0, 2000, low_inclusive=False)),
    ColumnBound("lap", "avg_speed_kph", "avg_speed_valid", Bound(low=0)),
    ColumnBound("sample", "t_lap_s", "t_lap_valid", Bound(low=0)),
    ColumnBound("sample", "distance_m", "distance_valid", Bound(low=0)),
    ColumnBound("sample", "speed_kph", "speed_valid", Bound(low=0)),
    ColumnBound("tyre_sample", "temp_c", "temp_range", Bound(-40, 250)),
    ColumnBound(
        "tyre_sample", "pressure_bar", "pressure_valid", Bound(0, 5, low_inclusive=False)
    ),  # en bar
    ColumnBound("tyre_sample", "slip_angle_deg", "slip_angle_range", Bound(-180, 180)),
    ColumnBound("tyre_sample", "slip_ratio", "slip_ratio_valid", Bound(-180, 180)),
    ColumnBound(
        "lap_sector", "sector_time_s", "sector_time_valid", Bound(low=0, low_inclusive=False)
    ),
)

BOUNDS: dict[tuple[str, str], Bound] = {(b.table, b.column): b.bound for b in COLUMN_BOUNDS}

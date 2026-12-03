"""Comblement des trous isolés par interpolation linéaire (désactivé par défaut).

Un trou ne se comble que s'il est entouré de deux valeurs du même tour : pas d'extrapolation en
bord de tour ou de série, et jamais à travers une remise à zéro du temps dans le tour (le temps
du point suivant doit dépasser celui du point précédent).
"""

import numpy as np
import numpy.typing as npt

FloatArray = npt.NDArray[np.float64]


def _gaps(values: FloatArray) -> list[tuple[int, int]]:
    """Intervalles `[début, fin)` de valeurs absentes consécutives."""
    missing = np.isnan(values).astype(np.int8)
    edges = np.diff(np.concatenate([[0], missing, [0]]))
    starts, stops = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)
    return list(zip(starts.tolist(), stops.tolist(), strict=True))


def fill_time_gaps(t: FloatArray, max_fill: int) -> tuple[FloatArray, int]:
    """Comble les trous de `t_lap_s` (interpolation sur l'indice : échantillonnage régulier)."""
    filled = t.copy()
    count = 0
    for start, stop in _gaps(t):
        if start > 0 and stop < len(t) and stop - start <= max_fill:
            left, right = t[start - 1], t[stop]
            if right > left:
                filled[start:stop] = np.linspace(left, right, stop - start + 2)[1:-1]
                count += stop - start
    return filled, count


def fill_gaps_on_time(t: FloatArray, values: FloatArray, max_fill: int) -> tuple[FloatArray, int]:
    """Comble les trous d'un canal par interpolation linéaire sur le temps `t` (déjà comblé)."""
    filled = values.copy()
    count = 0
    for start, stop in _gaps(values):
        if start > 0 and stop < len(values) and stop - start <= max_fill:
            t_left, t_right = t[start - 1], t[stop]
            window = t[start:stop]
            if np.isnan(window).any() or not t_right > t_left:
                continue
            weight = (window - t_left) / (t_right - t_left)
            filled[start:stop] = values[start - 1] + (values[stop] - values[start - 1]) * weight
            count += stop - start
    return filled, count

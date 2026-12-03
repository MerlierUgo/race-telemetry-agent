"""Unités sources acceptées et conversion vers l'unité canonique (`valeur * échelle + décalage`)."""

# canal canonique -> unité source -> (échelle, décalage)
UNITS: dict[str, dict[str, tuple[float, float]]] = {
    "t_lap_s": {"s": (1.0, 0.0), "ms": (1e-3, 0.0)},
    "distance_m": {"m": (1.0, 0.0), "km": (1e3, 0.0)},
    # `m_s` : mètres par seconde (« ms » serait ambigu avec les millisecondes).
    "speed_kph": {"kph": (1.0, 0.0), "m_s": (3.6, 0.0), "mph": (1.609344, 0.0)},
    "temp_c": {"c": (1.0, 0.0), "k": (1.0, -273.15), "f": (1 / 1.8, -32 / 1.8)},
    "pressure_bar": {"bar": (1.0, 0.0), "kpa": (0.01, 0.0), "psi": (0.0689475729, 0.0)},
    "slip_angle_deg": {"deg": (1.0, 0.0), "rad": (57.29577951308232, 0.0)},
    "slip_ratio": {"ratio": (1.0, 0.0), "percent": (0.01, 0.0)},
}

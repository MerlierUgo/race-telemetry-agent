"""Conversions d'unités : valeurs de référence connues."""

import math

import pytest

from race_telemetry_agent.real_data.units import UNITS


@pytest.mark.parametrize(
    ("canonical", "unit", "source", "expected"),
    [
        ("t_lap_s", "s", 1.5, 1.5),
        ("t_lap_s", "ms", 1500.0, 1.5),
        ("distance_m", "m", 12.0, 12.0),
        ("distance_m", "km", 1.2, 1200.0),
        ("speed_kph", "kph", 90.0, 90.0),
        ("speed_kph", "m_s", 10.0, 36.0),
        ("speed_kph", "mph", 100.0, 160.9344),
        ("temp_c", "c", 80.0, 80.0),
        ("temp_c", "k", 373.15, 100.0),
        ("temp_c", "f", 212.0, 100.0),
        ("temp_c", "f", 32.0, 0.0),
        ("pressure_bar", "bar", 1.9, 1.9),
        ("pressure_bar", "kpa", 190.0, 1.9),
        ("pressure_bar", "psi", 14.5037738, 1.0),
        ("slip_angle_deg", "deg", 3.0, 3.0),
        ("slip_angle_deg", "rad", math.pi, 180.0),
        ("slip_ratio", "ratio", 0.05, 0.05),
        ("slip_ratio", "percent", 5.0, 0.05),
    ],
)
def test_conversion_to_canonical_unit(
    canonical: str, unit: str, source: float, expected: float
) -> None:
    scale, offset = UNITS[canonical][unit]
    assert source * scale + offset == pytest.approx(expected, abs=1e-6)

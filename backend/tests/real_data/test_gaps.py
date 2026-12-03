"""Comblement des trous isolés : interpolation linéaire, jamais en bord ni à travers un tour."""

import numpy as np
import pytest

from race_telemetry_agent.real_data.gaps import fill_gaps_on_time, fill_time_gaps

NAN = np.nan


def test_time_gap_of_up_to_the_limit_is_interpolated() -> None:
    t = np.array([0.0, 0.01, NAN, NAN, 0.04, 0.05])
    filled, count = fill_time_gaps(t, 3)
    assert count == 2
    assert np.allclose(filled, [0.0, 0.01, 0.02, 0.03, 0.04, 0.05])
    assert np.isnan(t[2]), "l'entrée n'est pas modifiée"


def test_gap_longer_than_the_limit_or_zero_limit_is_left_alone() -> None:
    t = np.array([0.0, 0.01, NAN, NAN, NAN, NAN, 0.06])
    assert fill_time_gaps(t, 3)[1] == 0
    assert fill_time_gaps(np.array([0.0, NAN, 0.02]), 0)[1] == 0


def test_gaps_at_the_edges_are_never_extrapolated() -> None:
    t = np.array([NAN, 0.01, 0.02, NAN])
    filled, count = fill_time_gaps(t, 3)
    assert count == 0 and np.isnan(filled[0]) and np.isnan(filled[3])


def test_gap_across_a_lap_reset_is_not_filled() -> None:
    assert fill_time_gaps(np.array([19.98, NAN, NAN, 0.01, 0.02]), 3)[1] == 0
    t = np.array([19.98, 19.99, 0.0, 0.01])  # le temps, lui, est intact : remise à zéro
    v = np.array([1.0, NAN, NAN, 4.0])
    assert fill_gaps_on_time(t, v, 3)[1] == 0


def test_channel_gap_is_interpolated_on_time_even_if_unevenly_spaced() -> None:
    t = np.array([0.0, 0.01, 0.02, 0.04, 0.05])
    v = np.array([100.0, 110.0, NAN, 140.0, 150.0])
    filled, count = fill_gaps_on_time(t, v, 3)
    assert count == 1
    assert filled[2] == pytest.approx(120.0)  # tiers du chemin entre 110 (0,01 s) et 140 (0,04 s)


def test_channel_gap_with_missing_time_is_not_filled() -> None:
    t = np.array([0.0, NAN, 0.02, 0.03])
    v = np.array([1.0, NAN, 3.0, 4.0])
    assert fill_gaps_on_time(t, v, 3)[1] == 0

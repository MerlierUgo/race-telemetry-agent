"""Chaîne source → lignes canoniques, sur des runs inventés (fixtures/raw_runs.py)."""

import math
from dataclasses import fields, is_dataclass, replace
from typing import Any

import numpy as np
import pandas as pd
import pytest
from fixtures.raw_runs import CIRCUIT, make_raw_run, with_samples

from race_telemetry_agent.db.bounds import BOUNDS
from race_telemetry_agent.db.schema import TYRE_POSITIONS
from race_telemetry_agent.pipeline import (
    CanonicalRun,
    Circuit,
    PipelineConfig,
    PipelineError,
    RawRun,
    RunRejectedError,
    prepare_run,
)

CONFIG = PipelineConfig(target_rate_hz=10, time_tolerance_s=0.005, slip_ratio_min_speed_kph=10.0)
DURATIONS = (21.0, 20.0, 20.5, 22.0)


def prepared(**kwargs: Any) -> CanonicalRun:
    return prepare_run(make_raw_run(**kwargs), CONFIG)


def walk(value: object) -> list[object]:
    """Toutes les valeurs terminales d'un objet canonique."""
    if is_dataclass(value) and not isinstance(value, type):
        return [leaf for f in fields(value) for leaf in walk(getattr(value, f.name))]
    if isinstance(value, tuple | list):
        return [leaf for item in value for leaf in walk(item)]
    return [value]


# --- Découpage et rééchantillonnage ---------------------------------------------------


def test_laps_are_split_where_the_lap_time_restarts() -> None:
    run = prepared()
    assert [lap.lap_number for lap in run.laps] == [1, 2, 3, 4]
    assert [lap.lap_time_s for lap in run.laps] == list(DURATIONS)
    assert [lap.lap_id for lap in run.laps] == [7001, 7002, 7003, 7004]


def test_one_sample_out_of_ten_plus_the_exact_end() -> None:
    raw = make_raw_run((20.05,))
    lap = prepare_run(raw, CONFIG).laps[0]
    # 2006 échantillons source (0 à 2005) : 0, 10, ..., 2000 puis le point final 2005.
    assert len(lap.samples) == 202
    assert [row.sample_index for row in lap.samples] == list(range(202))
    assert lap.samples[-2].t_lap_s == pytest.approx(20.0)
    assert lap.samples[-1].t_lap_s == pytest.approx(20.05)
    assert lap.lap_time_s == pytest.approx(20.05)


def test_no_extra_point_when_the_end_is_already_kept() -> None:
    lap = prepared().laps[0]
    assert len(lap.samples) == 211  # 21 s à 10 Hz, bornes comprises
    assert lap.samples[-1].t_lap_s == lap.lap_time_s


def test_kept_values_are_the_rounded_source_values() -> None:
    raw = make_raw_run((20.0,))
    lap = prepare_run(raw, CONFIG).laps[0]
    source = raw.samples
    for row in (lap.samples[0], lap.samples[57], lap.samples[-1]):
        i = min(row.sample_index * 10, len(source) - 1)
        assert row.speed_kph == round(float(source["speed_kph"].iloc[i]), 3)
        assert row.distance_m == round(float(source["distance_m"].iloc[i]), 3)
    tyre = {(r.position, r.sample_index): r for r in lap.tyre_samples}
    assert tyre["RL", 57].temp_c == round(float(source["temp_c_RL"].iloc[570]), 3)


def test_run_time_accumulates_the_lap_times() -> None:
    run = prepared()
    offset = 0.0
    for lap in run.laps:
        assert lap.samples[0].t_run_s == pytest.approx(offset)
        assert lap.samples[-1].t_run_s == pytest.approx(offset + lap.lap_time_s)
        offset += lap.lap_time_s


def test_target_rate_is_recorded_and_must_divide_the_source_rate() -> None:
    assert prepared().sample_rate_hz == 10
    with pytest.raises(PipelineError, match="multiple entier"):
        prepare_run(
            make_raw_run(),
            PipelineConfig(
                target_rate_hz=30, time_tolerance_s=0.005, slip_ratio_min_speed_kph=10.0
            ),
        )
    with pytest.raises(PipelineError, match="multiple entier"):
        prepare_run(make_raw_run(rate_hz=5), CONFIG)


def test_same_input_gives_the_same_output() -> None:
    assert prepared() == prepared()


def test_short_lived_slip_peak_between_kept_samples_is_lost() -> None:
    """Limite connue : à 10 Hz, un pic de 0,03 s entre deux points retenus disparaît."""
    raw = make_raw_run((20.0,))
    frame = raw.samples.copy()
    frame.loc[403:405, "slip_ratio_FL"] = 0.9  # 4,03 s à 4,05 s, hors des multiples de 0,1 s
    lap = prepare_run(with_samples(raw, frame), CONFIG).laps[0]
    assert max(r.slip_ratio for r in lap.tyre_samples if r.slip_ratio is not None) < 0.1


# --- Slip ratio près de l'arrêt -------------------------------------------------------


def _slow_start(raw: RawRun) -> pd.DataFrame:
    """Les 0,5 premières secondes à 4 km/h, avec un slip ratio aberrant (division par ~0)."""
    frame = raw.samples.copy()
    frame.loc[0:49, "speed_kph"] = 4.0
    for position in ("FL", "FR", "RL", "RR"):
        frame.loc[0:49, f"slip_ratio_{position}"] = 9999.0
    return frame


def test_slip_ratio_is_null_below_the_speed_threshold_and_kept_above() -> None:
    raw = make_raw_run((20.0,))
    lap = prepare_run(with_samples(raw, _slow_start(raw)), CONFIG).laps[0]
    speed = {row.sample_index: row.speed_kph for row in lap.samples}
    rows = [r for r in lap.tyre_samples if r.position == "FL"]
    assert all(r.slip_ratio is None for r in rows if speed[r.sample_index] < 10.0)
    assert all(r.slip_ratio is not None for r in rows if speed[r.sample_index] >= 10.0)
    assert sum(speed[r.sample_index] < 10.0 for r in rows) == 5  # 0 à 0,4 s, à 10 Hz
    # Les autres mesures de pneu ne sont pas touchées.
    assert all(r.temp_c is not None for r in rows)


def test_slip_ratio_threshold_is_configurable_and_applies_before_the_bounds_check() -> None:
    """Une valeur aberrante près de l'arrêt ne rejette pas le run ; au-dessus du seuil, si."""
    raw = make_raw_run((20.0,))
    frame = _slow_start(raw)
    assert prepare_run(with_samples(raw, frame), CONFIG).laps[0].tyre_samples
    no_threshold = PipelineConfig(
        target_rate_hz=10, time_tolerance_s=0.005, slip_ratio_min_speed_kph=0.0
    )
    with pytest.raises(
        PipelineError, match=r"tour 1, roue \w\w : tyre_sample.slip_ratio hors bornes"
    ):
        prepare_run(with_samples(raw, frame), no_threshold)
    frame.loc[0:49, "speed_kph"] = 50.0  # au-dessus du seuil : la valeur aberrante compte
    with pytest.raises(PipelineError, match="slip_ratio hors bornes"):
        prepare_run(with_samples(raw, frame), CONFIG)


def test_negative_slip_ratio_threshold_is_refused() -> None:
    with pytest.raises(ValueError, match="slip_ratio_min_speed_kph"):
        PipelineConfig(target_rate_hz=10, time_tolerance_s=0.005, slip_ratio_min_speed_kph=-1.0)


# --- Temps au tour et agrégats --------------------------------------------------------


def test_lap_time_is_the_duration_of_the_lap() -> None:
    raw = make_raw_run(DURATIONS)
    run = prepare_run(raw, CONFIG)
    counts = raw.samples.groupby((raw.samples["t_lap_s"].diff() < 0).cumsum()).size()
    for lap, count in zip(run.laps, counts, strict=True):
        assert lap.lap_time_s == pytest.approx((count - 1) / 100)


def test_a_missing_source_sample_is_detected() -> None:
    raw = make_raw_run()
    frame = raw.samples.drop(index=500).reset_index(drop=True)
    with pytest.raises(PipelineError, match=r"tour 1 : temps au tour incohérent"):
        prepare_run(with_samples(raw, frame), CONFIG)


def test_speed_aggregates_are_recomputable_exactly_from_the_stored_samples() -> None:
    for lap in prepared().laps:
        speeds = [row.speed_kph for row in lap.samples]
        assert lap.avg_speed_kph == math.fsum(speeds) / len(speeds)
        assert lap.max_speed_kph == max(speeds)
        assert lap.avg_speed_kph <= lap.max_speed_kph


def test_tyre_aggregates_are_recomputable_from_the_stored_samples() -> None:
    lap = prepared().laps[1]
    for stats in lap.tyre_laps:
        temps = [r.temp_c for r in lap.tyre_samples if r.position == stats.position]
        pressures = [r.pressure_bar for r in lap.tyre_samples if r.position == stats.position]
        assert stats.temp_min_c == min(temps)  # type: ignore[type-var]
        assert stats.temp_max_c == max(temps)  # type: ignore[type-var]
        assert stats.pressure_avg_bar == pytest.approx(math.fsum(pressures) / len(pressures))  # type: ignore[arg-type]
        assert stats.temp_min_c <= stats.temp_avg_c <= stats.temp_max_c  # type: ignore[operator]
        assert stats.pressure_min_bar <= stats.pressure_avg_bar <= stats.pressure_max_bar  # type: ignore[operator]


def test_constant_signal_keeps_min_avg_max_ordered() -> None:
    raw = make_raw_run((20.0,))
    frame = raw.samples.copy()
    frame["temp_c_FL"] = 83.1  # une somme exacte divisée peut dépasser le maximum d'un ulp
    stats = prepare_run(with_samples(raw, frame), CONFIG).laps[0].tyre_laps[0]
    assert stats.temp_min_c == stats.temp_avg_c == stats.temp_max_c == 83.1


# --- Secteurs ---------------------------------------------------------------------------


def test_sectors_add_up_to_the_lap_time() -> None:
    for lap in prepared().laps:
        assert [s.sector for s in lap.sectors] == [1, 2, 3]
        assert all(s.sector_time_s > 0 for s in lap.sectors)
        assert sum(s.sector_time_s for s in lap.sectors) == pytest.approx(lap.lap_time_s, abs=1e-9)


def test_sector_boundary_is_interpolated_between_samples() -> None:
    lap = prepared().laps[0]
    raw = make_raw_run(DURATIONS).samples.iloc[:2101]
    distance = raw["distance_m"].to_numpy()
    expected = float(np.interp(CIRCUIT.sector1_end_m, distance, raw["t_lap_s"].to_numpy()))
    assert lap.sectors[0].sector_time_s == pytest.approx(expected, abs=5e-4)


def test_sectors_are_missing_when_a_boundary_is_not_reached() -> None:
    circuit = Circuit(1, "Circuit Imaginaire", 5000.0, "clockwise", 300.0, 4000.0)
    lap = prepared(circuit=circuit).laps[0]
    assert [s.sector for s in lap.sectors] == [1]
    far = Circuit(1, "Circuit Imaginaire", 5000.0, "clockwise", 3000.0, 4000.0)
    assert prepared(circuit=far).laps[0].sectors == ()


# --- Valeurs manquantes -----------------------------------------------------------------


def test_missing_tyre_values_become_none_never_nan() -> None:
    raw = make_raw_run()
    frame = raw.samples.copy()
    frame.loc[[10, 20, 2200], "pressure_bar_RR"] = np.nan
    frame.loc[100:300, "slip_ratio_FL"] = np.nan
    run = prepare_run(with_samples(raw, frame), CONFIG)
    leaves = walk(run.laps)
    assert not any(isinstance(v, float) and math.isnan(v) for v in leaves)
    first = {(r.position, r.sample_index): r for r in run.laps[0].tyre_samples}
    assert first["RR", 1].pressure_bar is None  # source 10 retenu
    assert first["RR", 2].pressure_bar is None  # source 20 retenu
    assert first["RR", 3].pressure_bar is not None
    assert first["FL", 10].slip_ratio is None  # source 100 retenu
    stats = {s.position: s for s in run.laps[0].tyre_laps}
    assert stats["RR"].pressure_min_bar is not None  # les trous sont ignorés


def test_a_wheel_without_any_measure_has_null_statistics() -> None:
    raw = make_raw_run((20.0,))
    frame = raw.samples.copy()
    frame["temp_c_RL"] = np.nan
    lap = prepare_run(with_samples(raw, frame), CONFIG).laps[0]
    stats = {s.position: s for s in lap.tyre_laps}["RL"]
    assert (stats.temp_avg_c, stats.temp_min_c, stats.temp_max_c) == (None, None, None)
    assert stats.pressure_avg_bar is not None
    assert all(r.temp_c is None for r in lap.tyre_samples if r.position == "RL")


def test_every_position_has_a_row_per_sample_and_per_lap() -> None:
    lap = prepared().laps[0]
    assert len(lap.tyre_samples) == 4 * len(lap.samples)
    assert [s.position for s in lap.tyre_laps] == list(TYRE_POSITIONS)


# --- Statuts ----------------------------------------------------------------------------


def test_first_lap_is_outlap_and_last_is_inlap() -> None:
    statuses = [lap.lap_status for lap in prepared().laps]
    assert statuses == ["outlap", "normal", "normal", "inlap"]


def test_incidents_and_overrides() -> None:
    run = prepared(incident_laps=frozenset({3}), status_overrides={4: "normal", 1: "incident"})
    assert [lap.lap_status for lap in run.laps] == ["incident", "normal", "incident", "normal"]


def test_a_single_lap_run_is_an_outlap() -> None:
    assert prepared(lap_durations_s=(20.0,)).laps[0].lap_status == "outlap"


def test_unknown_lap_or_status_is_rejected() -> None:
    with pytest.raises(PipelineError, match="tours inconnus"):
        prepared(incident_laps=frozenset({9}))
    with pytest.raises(PipelineError, match="statut invalide"):
        prepared(status_overrides={2: "pit"})


# --- Rejets -----------------------------------------------------------------------------


def test_missing_column_is_rejected() -> None:
    raw = make_raw_run()
    with pytest.raises(PipelineError, match="colonnes canoniques absentes"):
        prepare_run(with_samples(raw, raw.samples.drop(columns=["temp_c_FL"])), CONFIG)


@pytest.mark.parametrize("channel", ["t_lap_s", "distance_m", "speed_kph"])
def test_missing_car_value_is_rejected(channel: str) -> None:
    raw = make_raw_run()
    frame = raw.samples.copy()
    frame.loc[50, channel] = np.nan
    with pytest.raises(PipelineError, match=channel):
        prepare_run(with_samples(raw, frame), CONFIG)


def test_infinite_tyre_value_is_rejected() -> None:
    raw = make_raw_run()
    frame = raw.samples.copy()
    frame.loc[50, "temp_c_FR"] = np.inf
    with pytest.raises(PipelineError, match="infinies"):
        prepare_run(with_samples(raw, frame), CONFIG)


def test_negative_speed_or_decreasing_distance_is_rejected() -> None:
    raw = make_raw_run()
    frame = raw.samples.copy()
    frame.loc[50, "speed_kph"] = -1.0
    with pytest.raises(PipelineError, match="négatives"):
        prepare_run(with_samples(raw, frame), CONFIG)
    frame = raw.samples.copy()
    frame.loc[50, "distance_m"] = 0.0
    with pytest.raises(PipelineError, match="distance décroissante"):
        prepare_run(with_samples(raw, frame), CONFIG)


def test_lap_must_start_at_zero() -> None:
    raw = make_raw_run()
    frame = raw.samples.copy()
    frame.loc[frame.index[:2101], "t_lap_s"] += 5.0  # le premier tour démarre à 5 s
    with pytest.raises(PipelineError, match="ne part pas de zéro"):
        prepare_run(with_samples(raw, frame), CONFIG)


def test_a_lap_starting_one_sampling_period_late_is_accepted_and_not_shifted() -> None:
    """Chrono remis à zéro entre deux mesures : le premier échantillon vaut une période."""
    raw = make_raw_run(DURATIONS)
    reference = prepare_run(raw, CONFIG)
    zeros = raw.samples["t_lap_s"].to_numpy() == 0.0
    frame = raw.samples.loc[~zeros].reset_index(drop=True)  # plus d'échantillon à t = 0
    run = prepare_run(with_samples(raw, frame), CONFIG)
    for lap, ref in zip(run.laps, reference.laps, strict=True):
        assert lap.samples[0].t_lap_s == pytest.approx(0.01)  # sans décalage
        assert lap.lap_time_s == ref.lap_time_s  # dernier t_lap_s, inchangé


def test_a_lap_starting_at_zero_is_still_accepted() -> None:
    run = prepared()
    assert all(lap.samples[0].t_lap_s == 0.0 for lap in run.laps)


def test_a_lap_starting_later_than_one_period_or_negative_is_rejected() -> None:
    raw = make_raw_run()
    for offset in (0.05, -0.01):
        frame = raw.samples.copy()
        frame.loc[frame.index[:2101], "t_lap_s"] += offset
        with pytest.raises(PipelineError, match="ne part pas de zéro"):
            prepare_run(with_samples(raw, frame), CONFIG)


def test_a_missing_sample_is_still_detected_when_the_lap_starts_one_period_late() -> None:
    raw = make_raw_run()
    frame = raw.samples.copy()
    frame["t_lap_s"] += 0.01
    frame = frame.drop(index=500).reset_index(drop=True)
    with pytest.raises(PipelineError, match=r"tour 1 : temps au tour incohérent"):
        prepare_run(with_samples(raw, frame), CONFIG)


def test_every_faulty_lap_is_reported_not_only_the_first() -> None:
    raw = make_raw_run(DURATIONS)
    frame = raw.samples.copy()
    starts = np.flatnonzero(frame["t_lap_s"].to_numpy() == 0.0)
    frame.loc[frame.index[starts[0] + 50], "distance_m"] = 0.0  # tour 1 : distance décroissante
    frame = frame.drop(index=[int(starts[1]) + 20, int(starts[2]) + 20]).reset_index(drop=True)
    with pytest.raises(RunRejectedError) as caught:
        prepare_run(with_samples(raw, frame), CONFIG)
    assert len(caught.value.messages) == 3
    assert any("tour 1" in m for m in caught.value.messages)
    assert any("tour 2" in m for m in caught.value.messages)
    assert any("tour 3" in m for m in caught.value.messages)


def test_empty_run_is_rejected() -> None:
    raw = make_raw_run()
    with pytest.raises(PipelineError, match="aucun échantillon"):
        prepare_run(with_samples(raw, raw.samples.iloc[0:0]), CONFIG)


def test_errors_do_not_cite_source_column_names_or_values() -> None:
    raw = make_raw_run()
    frame = raw.samples.copy()
    frame["colonne_source_secrete"] = 123456.789
    frame.loc[50, "speed_kph"] = np.nan
    with pytest.raises(PipelineError) as raised:
        prepare_run(with_samples(raw, frame), CONFIG)
    assert "colonne_source_secrete" not in str(raised.value)
    assert "123456" not in str(raised.value)


def test_pipeline_config_is_validated() -> None:
    with pytest.raises(ValueError, match="target_rate_hz"):
        PipelineConfig(target_rate_hz=0, time_tolerance_s=0.005, slip_ratio_min_speed_kph=10.0)
    with pytest.raises(ValueError, match="time_tolerance_s"):
        PipelineConfig(target_rate_hz=10, time_tolerance_s=0, slip_ratio_min_speed_kph=10.0)


def test_a_second_run_is_independent() -> None:
    first = prepared(run_id=7)
    second = prepared(run_id=8)
    assert {lap.lap_id for lap in first.laps}.isdisjoint(lap.lap_id for lap in second.laps)


def test_degenerate_laps_are_rejected() -> None:
    raw = make_raw_run()
    lone = raw.samples.iloc[[0]]  # un tour d'un seul échantillon, à la fin du run
    with pytest.raises(PipelineError, match=r"tour 5 : moins de deux échantillons"):
        prepare_run(with_samples(raw, pd.concat([raw.samples, lone], ignore_index=True)), CONFIG)
    frame = raw.samples.copy()
    frame.loc[50, "t_lap_s"] = float(raw.samples["t_lap_s"].iloc[49])
    with pytest.raises(PipelineError, match="non strictement croissant"):
        prepare_run(with_samples(raw, frame), CONFIG)
    sub_millisecond = pd.concat([raw.samples.iloc[[0]]] * 2, ignore_index=True)
    sub_millisecond.loc[1, "t_lap_s"] = 0.0001
    with pytest.raises(PipelineError, match="temps au tour nul"):
        prepare_run(
            with_samples(raw, sub_millisecond),
            PipelineConfig(target_rate_hz=10, time_tolerance_s=1.0, slip_ratio_min_speed_kph=10.0),
        )


def test_a_boundary_right_after_the_start_line_gives_a_null_sector_and_is_rejected() -> None:
    circuit = Circuit(1, "Circuit Imaginaire", 1000.0, "clockwise", 0.001, 650.0)
    with pytest.raises(PipelineError, match="temps de secteur nul"):
        prepared(circuit=circuit)


def test_a_run_with_a_thousand_laps_is_rejected() -> None:
    raw = make_raw_run((0.2,) * 1000, rate_hz=10)
    with pytest.raises(PipelineError, match="1000 tours ou plus"):
        prepare_run(
            raw,
            PipelineConfig(
                target_rate_hz=10, time_tolerance_s=0.005, slip_ratio_min_speed_kph=10.0
            ),
        )


# --- Bornes physiques (les mêmes que les CHECK de la base) -----------------------------


@pytest.mark.parametrize(
    ("column", "marker", "expected"),
    [
        ("temp_c_FR", 777.123, r"run 7, tour 2, roue FR : tyre_sample\.temp_c hors bornes"),
        ("pressure_bar_RL", -4242.42, r"roue RL : tyre_sample\.pressure_bar hors bornes"),
        ("slip_angle_deg_RR", 999.777, r"roue RR : tyre_sample\.slip_angle_deg hors bornes"),
    ],
)
def test_tyre_value_out_of_bounds_is_rejected_without_citing_it(
    column: str, marker: float, expected: str
) -> None:
    raw = make_raw_run()
    frame = raw.samples.copy()
    frame.loc[2151, column] = marker  # tour 2 commence à 2101 : 2151 = échantillon retenu n° 5
    with pytest.raises(PipelineError, match=expected) as raised:
        prepare_run(with_samples(raw, frame), CONFIG)
    assert str(abs(marker)).split(".")[0] not in str(raised.value)


def test_an_out_of_bounds_value_between_kept_samples_is_not_stored_so_not_checked() -> None:
    """Seules les valeurs stockées sont contrôlées : c'est ce que la base verrait."""
    raw = make_raw_run()
    frame = raw.samples.copy()
    frame.loc[2152, "temp_c_FR"] = 777.0
    prepare_run(with_samples(raw, frame), CONFIG)


def test_run_and_circuit_values_out_of_bounds_are_rejected_without_citing_them() -> None:
    raw = make_raw_run()
    with pytest.raises(PipelineError, match=r"run 7 : run\.track_temp_c hors bornes") as raised:
        prepare_run(replace(raw, track_temp_c=912.5), CONFIG)
    assert "912" not in str(raised.value)
    with pytest.raises(PipelineError, match=r"run\.air_temp_c hors bornes"):
        prepare_run(replace(raw, air_temp_c=-77.0), CONFIG)
    with pytest.raises(PipelineError, match=r"circuit\.length_m hors bornes"):
        prepare_run(replace(raw, circuit=replace(raw.circuit, length_m=-5.0)), CONFIG)
    with pytest.raises(PipelineError, match=r"circuit\.sector1_end_m"):
        prepare_run(replace(raw, circuit=replace(raw.circuit, sector2_end_m=2000.0)), CONFIG)


def test_bounds_check_matches_the_sql_condition_it_generates() -> None:
    bound = BOUNDS["tyre_sample", "temp_c"]
    values = np.array([-41.0, -40.0, 250.0, 250.1, np.inf, -np.inf, np.nan])
    assert bound.contains(values).tolist() == [False, True, True, False, False, False, False]
    assert BOUNDS["lap", "lap_time_s"].contains(np.array([0.0, 1e-9, 2000.0, 2000.1])).tolist() == [
        False,
        True,
        True,
        False,
    ]


def test_blank_names_and_invalid_direction_are_rejected_without_citing_them() -> None:
    raw = make_raw_run()
    for broken, expected in (
        (replace(raw, tyre_type="  "), "run.tyre_type vide"),
        (replace(raw, driver=replace(raw.driver, alias="")), "driver.alias vide"),
        (replace(raw, car=replace(raw.car, label=" ")), "car.label vide"),
        (
            replace(raw, car=replace(raw.car, team=replace(raw.car.team, name=""))),
            "team.name vide",
        ),
        (replace(raw, circuit=replace(raw.circuit, name="")), "circuit.name vide"),
        (
            replace(raw, circuit=replace(raw.circuit, direction="MARQUEUR")),
            "circuit.direction invalide",
        ),
    ):
        with pytest.raises(PipelineError, match=expected) as raised:
            prepare_run(broken, CONFIG)
        assert "MARQUEUR" not in str(raised.value)


def test_unknown_run_metadata_is_accepted_and_kept_unknown() -> None:
    raw = make_raw_run()
    unknown = replace(
        raw,
        run_date=None,
        track_temp_c=None,
        air_temp_c=None,
        circuit=replace(raw.circuit, direction=None),
    )
    run = prepare_run(unknown, CONFIG)
    assert (run.run_date, run.track_temp_c, run.air_temp_c) == (None, None, None)
    assert run.circuit.direction is None


def test_a_known_but_invalid_direction_or_temperature_is_still_rejected() -> None:
    raw = make_raw_run()
    with pytest.raises(PipelineError, match=r"circuit\.direction invalide"):
        prepare_run(replace(raw, circuit=replace(raw.circuit, direction="nord")), CONFIG)
    with pytest.raises(PipelineError, match=r"run\.track_temp_c hors bornes"):
        prepare_run(replace(raw, track_temp_c=500.0), CONFIG)

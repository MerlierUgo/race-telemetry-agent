"""Propriétés des données synthétiques : plan des runs, profils de vitesse, pneus, statuts."""

import itertools
import math
from collections import Counter

import numpy as np
import pytest
from fixtures.synthetic_data import config_dict, prepare_all, small_dict

from race_telemetry_agent.pipeline import CanonicalRun, DataSource
from race_telemetry_agent.synthetic import SyntheticConfig, SyntheticDataSource, plan_runs


@pytest.fixture(scope="module")
def full_config() -> SyntheticConfig:
    return SyntheticConfig.model_validate(config_dict())


# --- Plan des runs -----------------------------------------------------------------------


def test_full_plan_has_about_three_hundred_laps(full_config: SyntheticConfig) -> None:
    plans = plan_runs(full_config)
    assert len(plans) == 46
    assert 280 <= sum(p.laps for p in plans) <= 340
    assert all(3 <= p.laps <= 10 for p in plans)
    assert [p.run_id for p in plans] == list(range(1, 47))


def test_every_driver_runs_on_every_circuit_and_every_tyre_is_used(
    full_config: SyntheticConfig,
) -> None:
    plans = plan_runs(full_config)
    pairs = Counter((p.driver.driver_id, p.circuit.circuit_id) for p in plans)
    assert len(pairs) == 18
    assert min(pairs.values()) >= 2
    assert {p.tyre.name for p in plans} == {t.name for t in full_config.tyre_types}


def test_every_circuit_sees_every_tyre_and_a_pair_changes_tyre_between_runs(
    full_config: SyntheticConfig,
) -> None:
    plans = plan_runs(full_config)
    names = {tyre.name for tyre in full_config.tyre_types}
    for circuit in full_config.circuits:
        used = Counter(p.tyre.name for p in plans if p.circuit.circuit_id == circuit.circuit_id)
        assert set(used) == names
        assert min(used.values()) >= 3
    by_pair: dict[tuple[int, int], list[str]] = {}
    for plan in plans:
        by_pair.setdefault((plan.driver.driver_id, plan.circuit.circuit_id), []).append(
            plan.tyre.name
        )
    assert all(len(set(tyres)) == len(tyres) for tyres in by_pair.values())


def test_incidents_never_hit_out_in_laps_nor_the_only_normal_lap(
    full_config: SyntheticConfig,
) -> None:
    plans = plan_runs(full_config)
    assert any(p.incident_laps for p in plans)
    for plan in plans:
        assert all(2 <= lap <= plan.laps - 1 for lap in plan.incident_laps)
        assert plan.laps - 2 - len(plan.incident_laps) >= 1


def test_plan_is_deterministic_and_depends_on_the_seed(full_config: SyntheticConfig) -> None:
    assert plan_runs(full_config) == plan_runs(full_config)
    other = SyntheticConfig.model_validate({**config_dict(), "seed": 1})
    assert plan_runs(other) != plan_runs(full_config)


def test_synthetic_source_is_a_data_source(small_config: SyntheticConfig) -> None:
    source: DataSource = SyntheticDataSource(small_config)
    assert source.kind == "synthetic"


# --- Statuts et chaîne commune ------------------------------------------------------------


def test_runs_go_through_the_common_pipeline_with_the_expected_statuses(
    small_config: SyntheticConfig, small_runs: list[CanonicalRun]
) -> None:
    plans = plan_runs(small_config)
    assert len(small_runs) == len(plans) == 4
    for run, plan in zip(small_runs, plans, strict=True):
        statuses = [lap.lap_status for lap in run.laps]
        assert statuses[0] == "outlap"
        assert statuses[-1] == "inlap"
        assert {n for n, s in enumerate(statuses, 1) if s == "incident"} == plan.incident_laps
        assert "normal" in statuses
        assert run.sample_rate_hz == 10
        assert len(run.laps) == plan.laps


def test_laps_have_three_sectors_that_add_up(small_runs: list[CanonicalRun]) -> None:
    for run in small_runs:
        for lap in run.laps:
            assert [s.sector for s in lap.sectors] == [1, 2, 3]
            assert sum(s.sector_time_s for s in lap.sectors) == pytest.approx(lap.lap_time_s)


# --- Vitesse -----------------------------------------------------------------------------


def test_speed_profile_is_plausible(
    small_config: SyntheticConfig, small_runs: list[CanonicalRun]
) -> None:
    top = small_config.physics.top_speed_kph
    for run in small_runs:
        for lap in run.laps:
            speeds = np.array([s.speed_kph for s in lap.samples])
            assert speeds.max() <= top + 1  # bruit de mesure compris
            assert speeds.min() > 20
            assert speeds.min() < 0.6 * speeds.max()  # virages lents, lignes droites rapides
            assert 120 < lap.avg_speed_kph < 260
            # Pas d'à-coup : à 10 Hz, une variation de plus de 40 km/h serait irréaliste.
            assert np.abs(np.diff(speeds)).max() < 40
            distance = np.array([s.distance_m for s in lap.samples])
            assert (np.diff(distance) >= 0).all()
            # Le chronomètre arrondit le temps au tour à 10 ms : la distance finale est à < 0,5 m.
        assert distance[-1] == pytest.approx(run.circuit.length_m, abs=0.5)


def test_speed_is_continuous_from_one_lap_to_the_next(small_runs: list[CanonicalRun]) -> None:
    for run in small_runs:
        for before, after in itertools.pairwise(run.laps):
            assert abs(after.samples[0].speed_kph - before.samples[-1].speed_kph) < 3


def test_out_and_in_laps_are_slower_than_normal_laps(small_runs: list[CanonicalRun]) -> None:
    for run in small_runs:
        normal = [lap.lap_time_s for lap in run.laps if lap.lap_status == "normal"]
        assert run.laps[0].lap_time_s > 1.05 * max(normal)
        assert run.laps[-1].lap_time_s > 1.05 * max(normal)
        assert run.laps[0].samples[0].speed_kph < 100  # départ des stands


def test_incident_laps_are_slower_than_normal_laps() -> None:
    data = small_dict()
    data["runs"]["incident_probability"] = 0.6
    runs = prepare_all(SyntheticConfig.model_validate(data))
    incidents = [lap.lap_time_s for r in runs for lap in r.laps if lap.lap_status == "incident"]
    normal = [lap.lap_time_s for r in runs for lap in r.laps if lap.lap_status == "normal"]
    assert incidents
    assert min(incidents) > np.mean(normal)


def test_tyre_wear_slows_the_normal_laps_down(small_runs: list[CanonicalRun]) -> None:
    early, late = [], []
    for run in small_runs:
        normal = [lap.lap_time_s for lap in run.laps if lap.lap_status == "normal"]
        early.append(normal[0])
        late.append(normal[-1])
    assert np.mean(late) > np.mean(early)


def test_the_better_driver_is_faster_on_average() -> None:
    data = small_dict()
    data["noise"]["lap_pace_sigma"] = 0.0
    data["runs"]["per_pair"] = 1
    data["tyre_types"] = data["tyre_types"][:1]  # seule la compétence du pilote diffère
    for car in data["cars"]:
        car["performance"] = 1.0
    runs = prepare_all(SyntheticConfig.model_validate(data))
    best = {
        r.driver.alias: min(lap.lap_time_s for lap in r.laps if lap.lap_status == "normal")
        for r in runs
    }
    assert best["Pilote Alder"] < best["Pilote Bram"]  # compétence 1.000 contre 0.994


# --- Pneus -------------------------------------------------------------------------------


def _wheel(run: CanonicalRun, position: str, lap_index: int, field: str) -> np.ndarray:
    lap = run.laps[lap_index]
    values = [getattr(r, field) for r in lap.tyre_samples if r.position == position]
    return np.array([math.nan if v is None else v for v in values])


def test_tyre_values_have_plausible_ranges(small_runs: list[CanonicalRun]) -> None:
    for run in small_runs:
        for lap in run.laps:
            for stat in lap.tyre_laps:
                assert stat.temp_min_c is not None
                assert 30 < stat.temp_min_c <= stat.temp_max_c < 140  # type: ignore[operator]
                assert stat.pressure_min_bar is not None
                assert 1.4 < stat.pressure_min_bar <= stat.pressure_max_bar < 2.6  # type: ignore[operator]


def test_tyres_warm_up_during_the_out_lap(small_runs: list[CanonicalRun]) -> None:
    for run in small_runs:
        start = np.nanmean(
            [np.nanmean(_wheel(run, p, 0, "temp_c")[:5]) for p in ("FL", "FR", "RL", "RR")]
        )
        working = np.nanmean(
            [np.nanmean(_wheel(run, p, 2, "temp_c")) for p in ("FL", "FR", "RL", "RR")]
        )
        assert working > start + 15


def test_temperature_is_continuous_from_one_lap_to_the_next(small_runs: list[CanonicalRun]) -> None:
    for run in small_runs:
        for position in ("FL", "FR", "RL", "RR"):
            for k in range(len(run.laps) - 1):
                end = np.nanmean(_wheel(run, position, k, "temp_c")[-3:])
                nxt = np.nanmean(_wheel(run, position, k + 1, "temp_c")[:3])
                assert abs(nxt - end) < 1.0


def test_pressure_follows_temperature(small_runs: list[CanonicalRun]) -> None:
    run = small_runs[0]
    temp = np.concatenate([_wheel(run, "FL", k, "temp_c") for k in range(len(run.laps))])
    pressure = np.concatenate([_wheel(run, "FL", k, "pressure_bar") for k in range(len(run.laps))])
    ok = ~np.isnan(temp) & ~np.isnan(pressure)
    assert np.corrcoef(temp[ok], pressure[ok])[0, 1] > 0.95


def test_outer_tyres_are_hotter_on_a_circuit_with_mostly_right_turns(
    small_runs: list[CanonicalRun],
) -> None:
    """Circuit des Pins : virages surtout à droite, donc roues gauches plus chargées."""
    for run in small_runs:
        mean = {p: np.nanmean(_wheel(run, p, 2, "temp_c")) for p in ("FL", "FR", "RL", "RR")}
        assert mean["FL"] > mean["FR"] + 3
        assert mean["RL"] > mean["RR"] + 3


def test_slip_follows_cornering_and_braking(small_runs: list[CanonicalRun]) -> None:
    run = small_runs[0]
    angle = _wheel(run, "FL", 2, "slip_angle_deg")
    ratio = _wheel(run, "FL", 2, "slip_ratio")
    assert np.nanmax(np.abs(angle)) > 3  # virages
    assert np.nanmin(ratio) < -0.03  # freinages
    assert np.nanmax(np.abs(angle)) < 20


def test_missing_tyre_values_are_about_one_percent_and_never_on_the_car_channels(
    small_runs: list[CanonicalRun],
) -> None:
    rows = [r for run in small_runs for lap in run.laps for r in lap.tyre_samples]
    share = sum(r.temp_c is None for r in rows) / len(rows)
    assert 0.005 < share < 0.015
    assert all(
        isinstance(s.speed_kph, float)
        for run in small_runs
        for lap in run.laps
        for s in lap.samples
    )


# --- Plusieurs graines ---------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(8))
def test_constraints_and_statuses_hold_for_several_seeds(seed: int) -> None:
    """`prepare_run` applique les bornes de la base : aucune graine ne doit les violer."""
    data = small_dict(seed=seed)
    data["runs"]["laps_min"], data["runs"]["laps_max"] = 3, 6
    data["runs"]["incident_probability"] = 0.4
    config = SyntheticConfig.model_validate(data)
    runs = prepare_all(config)
    for run, plan in zip(runs, plan_runs(config), strict=True):
        statuses = [lap.lap_status for lap in run.laps]
        assert statuses[0] == "outlap"
        assert statuses[-1] == "inlap"
        assert "normal" in statuses
        assert {n for n, s in enumerate(statuses, 1) if s == "incident"} == plan.incident_laps


# --- Reproductibilité ----------------------------------------------------------------------


def test_same_seed_same_raw_data_and_other_seed_other_data() -> None:
    first = SyntheticDataSource(SyntheticConfig.model_validate(small_dict()))
    again = SyntheticDataSource(SyntheticConfig.model_validate(small_dict()))
    other = SyntheticDataSource(SyntheticConfig.model_validate(small_dict(seed=5)))
    plan = plan_runs(first.config)[0]
    a, b = first.make_run(plan).samples, again.make_run(plan).samples
    assert a.equals(b)
    assert not first.make_run(plan).samples.equals(
        other.make_run(plan_runs(other.config)[0]).samples
    )


def test_runs_are_independent_of_each_other() -> None:
    """Un run ne dépend que de la graine et de son numéro : on peut le régénérer seul."""
    source = SyntheticDataSource(SyntheticConfig.model_validate(small_dict()))
    plans = plan_runs(source.config)
    in_order = [source.make_run(p).samples for p in plans]
    assert source.make_run(plans[2]).samples.equals(in_order[2])

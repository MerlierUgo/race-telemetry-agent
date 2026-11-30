"""Générateur synthétique : déterminisme, structure, propriétés physiques, anomalies."""

import io
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from race_telemetry_agent.db.schema import TYRE_POSITIONS, metadata
from race_telemetry_agent.synthetic import SyntheticConfig, SyntheticData, generate, load_config
from race_telemetry_agent.synthetic.export import render_csv

CONFIG_PATH = Path(__file__).resolve().parents[2] / "data" / "synthetic" / "config.yaml"
ANOMALY_TYPES = ("tyre_overheat", "pressure_drop", "slow_lap")
MIN_PRESSURE_CORRELATION = 0.90  # bruit de mesure compris


@pytest.fixture(scope="module")
def config() -> SyntheticConfig:
    return load_config(CONFIG_PATH)


@pytest.fixture(scope="module")
def data(config: SyntheticConfig) -> SyntheticData:
    return generate(config)


@pytest.fixture(scope="module")
def laps(data: SyntheticData) -> pd.DataFrame:
    """Un tour par ligne, avec son relais, son circuit, son rang et son éventuelle anomalie."""
    tables = data.dataset
    merged = (
        tables.lap.merge(tables.stint, on=["stint_id", "session_id"])
        .merge(tables.session[["session_id", "circuit_id", "session_type"]], on="session_id")
        .merge(tables.circuit[["circuit_id", "direction"]], on="circuit_id")
        .merge(data.anomalies[["lap_id", "type"]], on="lap_id", how="left")
        .sort_values("lap_id", ignore_index=True)
    )
    merged["lap_in_stint"] = merged.groupby("stint_id").cumcount() + 1
    return merged


@pytest.fixture(scope="module")
def tyres(data: SyntheticData, laps: pd.DataFrame) -> pd.DataFrame:
    return data.dataset.tyre_lap.merge(laps, on="lap_id")


def _normal(frame: pd.DataFrame) -> pd.DataFrame:
    """Tours ordinaires : ni stands, ni anomalie."""
    return frame[~frame["is_pit_lap"] & frame["type"].isna()]


def _long_runs(frame: pd.DataFrame) -> pd.DataFrame:
    """Essais et course : les relais assez longs pour observer une évolution."""
    return frame[frame["session_type"] != "qualifying"]


def _config_with(config: SyntheticConfig, **changes: Any) -> SyntheticConfig:
    """Copie revalidée de la configuration."""
    return SyntheticConfig.model_validate(config.model_dump() | changes)


# --- Déterminisme ----------------------------------------------------------------


def test_same_seed_gives_identical_files(config: SyntheticConfig, data: SyntheticData) -> None:
    assert render_csv(generate(config)) == render_csv(data)


def test_other_seed_gives_other_data(config: SyntheticConfig, data: SyntheticData) -> None:
    other = render_csv(generate(_config_with(config, seed=config.seed + 1)))
    reference = render_csv(data)
    for filename in ("lap.csv", "lap_sector.csv", "tyre_lap.csv", "anomalies.csv"):
        assert other[filename] != reference[filename], filename


def test_csv_files_follow_the_schema(data: SyntheticData) -> None:
    files = render_csv(data)
    tables = {t.name: [c.name for c in t.columns] for t in metadata.sorted_tables}
    assert set(files) == {f"{name}.csv" for name in tables} | {"anomalies.csv"}
    for name, columns in tables.items():
        assert pd.read_csv(io.BytesIO(files[f"{name}.csv"])).columns.tolist() == columns
    assert files["anomalies.csv"].startswith(b"type,lap_id,description\n")
    assert not any(b"\r" in content for content in files.values())


# --- Structure -------------------------------------------------------------------


def test_one_session_per_circuit_type_and_car(config: SyntheticConfig, data: SyntheticData) -> None:
    expected = len(config.circuits) * len(config.sessions) * len(config.cars)
    assert len(data.dataset.session) == expected
    assert len(data.dataset.stint) == (
        len(config.circuits) * len(config.cars) * sum(s.stints for s in config.sessions)
    )


@pytest.mark.parametrize(
    ("session_type", "low", "high"),
    [("practice", 15, 30), ("qualifying", 3, 8), ("race", 15, 30)],
)
def test_stint_length_depends_on_session_type(
    laps: pd.DataFrame, data: SyntheticData, session_type: str, low: int, high: int
) -> None:
    stints = data.dataset.stint.merge(data.dataset.session, on="session_id")
    expected = stints[stints["session_type"] == session_type]["stint_id"]
    sizes = laps[laps["session_type"] == session_type].groupby("stint_id").size()
    assert set(sizes.index) == set(expected)
    assert sizes.between(low, high).all()


def test_identifiers_are_sequential(data: SyntheticData) -> None:
    for name in ("circuit", "car", "session", "stint", "lap"):
        frame = data.dataset.tables()[name]
        assert frame[f"{name}_id"].tolist() == list(range(1, len(frame) + 1)), name


def test_lap_numbers_run_through_each_session(laps: pd.DataFrame) -> None:
    for _, session in laps.groupby("session_id"):
        assert session["lap_number"].tolist() == list(range(1, len(session) + 1))


def test_pit_laps_are_stint_boundaries(laps: pd.DataFrame) -> None:
    for _, session in laps.groupby("session_id"):
        last_stint = session["stint_number"].max()
        size = session.groupby("stint_id")["lap_id"].transform("size")
        qualifying = session["session_type"] == "qualifying"
        out_lap = (session["lap_in_stint"] == 1) & (qualifying | (session["stint_number"] > 1))
        in_lap = (session["lap_in_stint"] == size) & (
            qualifying | (session["stint_number"] < last_stint)
        )
        assert session["is_pit_lap"].tolist() == (out_lap | in_lap).tolist()


def test_every_lap_has_three_sectors_and_four_tyres(data: SyntheticData) -> None:
    lap_ids = set(data.dataset.lap["lap_id"])
    sectors = data.dataset.lap_sector.groupby("lap_id")["sector"].agg(list)
    positions = data.dataset.tyre_lap.groupby("lap_id")["position"].agg(list)
    assert set(sectors.index) == lap_ids == set(positions.index)
    assert all(value == [1, 2, 3] for value in sectors)
    assert all(value == list(TYRE_POSITIONS) for value in positions)


def test_sector_times_add_up_to_lap_time(data: SyntheticData) -> None:
    total = data.dataset.lap_sector.groupby("lap_id")["sector_time_s"].sum()
    gap = total - data.dataset.lap.set_index("lap_id")["lap_time_s"]
    assert gap.abs().max() < 1e-6


# --- Propriétés physiques ----------------------------------------------------------


def test_tyre_temperature_rises_during_every_long_stint(tyres: pd.DataFrame) -> None:
    """Des 3 premiers aux 3 derniers tours, hors stands et anomalies.

    Température moyennée sur les 4 pneus : un pneu seul est trop bruité sur 3 tours.
    """
    normal = _long_runs(_normal(tyres))
    means = normal.groupby(["stint_id", "lap_in_stint"])["temp_c"].mean()
    for stint_id, series in means.groupby(level="stint_id"):
        assert series.tail(3).mean() > series.head(3).mean() + 3, stint_id


def test_every_tyre_trends_upwards_during_every_long_stint(tyres: pd.DataFrame) -> None:
    """Pente de la régression linéaire, pneu par pneu, hors stands et anomalies.

    Complète la mesure moyennée, qui pourrait masquer un pneu qui ne chauffe pas.
    """
    normal = _long_runs(_normal(tyres))
    for key, group in normal.groupby(["stint_id", "position"]):
        slope = np.polyfit(group["lap_in_stint"], group["temp_c"], 1)[0]
        assert slope > 0, key


def test_tyre_temperature_rises_during_every_qualifying_stint(tyres: pd.DataFrame) -> None:
    """Moyenne des quatre pneus : du tour de sortie au tour de rentrée."""
    qualifying = tyres[tyres["session_type"] == "qualifying"]
    means = qualifying.groupby(["stint_id", "lap_in_stint"])["temp_c"].mean()
    for stint_id, series in means.groupby(level="stint_id"):
        assert series.iloc[-1] > series.iloc[0] + 2, stint_id


def test_warmer_track_gives_warmer_tyres(tyres: pd.DataFrame) -> None:
    warm = _normal(tyres)
    warm = warm[warm["lap_in_stint"] >= 10]
    by_stint = warm.groupby("stint_id")[["track_temp_c", "temp_c"]].mean()
    assert by_stint["track_temp_c"].corr(by_stint["temp_c"]) > 0.6


def test_outer_tyres_run_hotter(tyres: pd.DataFrame) -> None:
    normal = _normal(tyres)
    side = normal["position"].str[1]
    means = normal.groupby([normal["circuit_id"], normal["direction"], side])["temp_c"].mean()
    for circuit_id, direction in set(zip(normal["circuit_id"], normal["direction"], strict=True)):
        outer, inner = ("L", "R") if direction == "clockwise" else ("R", "L")
        assert means[circuit_id, direction, outer] > means[circuit_id, direction, inner] + 3


@pytest.mark.parametrize("position", TYRE_POSITIONS)
def test_pressure_follows_temperature(tyres: pd.DataFrame, position: str) -> None:
    normal = _normal(tyres)
    selected = normal[normal["position"] == position]
    assert selected["temp_c"].corr(selected["pressure_bar"]) > MIN_PRESSURE_CORRELATION


def test_lap_times_degrade_with_tyre_wear(laps: pd.DataFrame) -> None:
    gaps = []
    for _, stint in _long_runs(_normal(laps)).groupby("stint_id"):
        ordered = stint.sort_values("lap_in_stint")
        # Début de comparaison après la montée en température.
        settled = ordered[ordered["lap_in_stint"] >= 5]["lap_time_s"]
        gaps.append(settled.tail(5).mean() - settled.head(5).mean())
    assert sum(gaps) / len(gaps) > 0.3


# --- Anomalies -------------------------------------------------------------------


def test_anomalies_match_the_configuration(
    config: SyntheticConfig, data: SyntheticData, laps: pd.DataFrame
) -> None:
    counts = data.anomalies["type"].value_counts().to_dict()
    assert counts == {name: getattr(config.anomalies, name).count for name in ANOMALY_TYPES}
    assert data.anomalies["lap_id"].is_unique
    assert data.anomalies["lap_id"].is_monotonic_increasing
    assert data.anomalies["description"].str.len().gt(0).all()
    flagged = laps[laps["type"].notna()]
    assert len(flagged) == len(data.anomalies)  # chaque lap_id existe
    assert not flagged["is_pit_lap"].any()
    assert flagged["lap_in_stint"].ge(config.anomalies.first_lap_in_stint).all()
    assert set(flagged["session_type"]) <= {"practice", "race"}


def test_anomalies_are_the_only_outliers_in_the_data(
    config: SyntheticConfig, data: SyntheticData, laps: pd.DataFrame, tyres: pd.DataFrame
) -> None:
    """Chaque anomalie listée est visible dans les données, et rien d'autre ne l'est.

    Détecteurs simples : écart à la médiane des tours comparables du même relais.
    """

    first = config.anomalies.first_lap_in_stint

    def comparable(frame: pd.DataFrame) -> pd.DataFrame:
        return frame[~frame["is_pit_lap"] & (frame["lap_in_stint"] >= first)]

    tyre_laps = comparable(tyres)
    medians = tyre_laps.groupby(["stint_id", "position"])[["temp_c", "pressure_bar"]].transform(
        "median"
    )
    hot = tyre_laps[tyre_laps["temp_c"] - medians["temp_c"] > 10]["lap_id"]
    flat = tyre_laps[tyre_laps["pressure_bar"] - medians["pressure_bar"] < -0.15]["lap_id"]
    ordinary = comparable(laps)
    typical = ordinary.groupby("stint_id")["lap_time_s"].transform("median")
    slow = ordinary[ordinary["lap_time_s"] - typical > 3]["lap_id"]

    truth = data.anomalies.groupby("type")["lap_id"].agg(set)
    assert set(hot) == truth["tyre_overheat"]
    assert set(flat) == truth["pressure_drop"]
    assert set(slow) == truth["slow_lap"]


def test_qualifying_never_gets_anomalies(config: SyntheticConfig) -> None:
    """Même si des tours de qualification atteignaient le rang minimal."""
    anomalies = config.anomalies.model_dump() | {"first_lap_in_stint": 2}
    data = generate(_config_with(config, anomalies=anomalies))
    sessions = data.dataset.lap.merge(data.dataset.session, on="session_id")
    flagged = sessions[sessions["lap_id"].isin(data.anomalies["lap_id"])]
    assert len(flagged) == len(data.anomalies)
    assert "qualifying" not in set(flagged["session_type"])


def test_measurement_noise_only_changes_tyre_readings(
    config: SyntheticConfig, data: SyntheticData
) -> None:
    silent = {"tyre_temp_c": 0, "tyre_pressure_bar": 0}
    clean = generate(_config_with(config, measurement_noise=silent))
    pd.testing.assert_frame_equal(clean.dataset.lap, data.dataset.lap)
    pd.testing.assert_frame_equal(clean.dataset.lap_sector, data.dataset.lap_sector)
    readings = ["temp_c", "pressure_bar"]
    gap = data.dataset.tyre_lap[readings] - clean.dataset.tyre_lap[readings]
    expected = config.measurement_noise
    assert gap["temp_c"].std() == pytest.approx(expected.tyre_temp_c, rel=0.05)
    assert gap["pressure_bar"].std() == pytest.approx(expected.tyre_pressure_bar, rel=0.05)


def test_anomaly_counts_do_not_change_other_laps(
    config: SyntheticConfig, data: SyntheticData
) -> None:
    none = config.anomalies.model_dump()
    for name in ANOMALY_TYPES:
        none[name]["count"] = 0
    clean = generate(_config_with(config, anomalies=none))
    assert clean.anomalies.empty
    anomalous = set(data.anomalies["lap_id"])
    for name in ("lap", "lap_sector", "tyre_lap"):
        with_anomalies = data.dataset.tables()[name]
        untouched = ~with_anomalies["lap_id"].isin(anomalous)
        pd.testing.assert_frame_equal(
            with_anomalies[untouched], clean.dataset.tables()[name][untouched]
        )


def test_too_many_anomalies_is_rejected(config: SyntheticConfig) -> None:
    anomalies = config.anomalies.model_dump()
    anomalies["slow_lap"]["count"] = 100_000
    with pytest.raises(ValueError, match="tours éligibles"):
        generate(_config_with(config, anomalies=anomalies))


# --- Configuration -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        (("sessions", 0, "stint_laps", "min"), 14, "practice doit rester entre 15 et 30"),
        (("sessions", 2, "stint_laps", "max"), 31, "race doit rester entre 15 et 30"),
        (("sessions", 1, "stint_laps", "min"), 2, "qualifying doit rester entre 3 et 8"),
        (("sessions", 1, "stint_laps", "max"), 9, "qualifying doit rester entre 3 et 8"),
        (("sessions", 0, "stint_laps", "min"), 20.5, "valid integer"),
        (("sessions", 0, "stint_laps"), {"min": 25, "max": 20}, "inférieur ou égal"),
        (("measurement_noise", "tyre_temp_c"), -1, "greater than or equal to 0"),
        (("circuits", 0, "sector_shares"), [0.5, 0.4, 0.3], "somme de sector_shares"),
        (("circuits", 1, "name"), "Circuit A", "noms de circuits"),
        (("cars", 1, "label"), "Car 01", "labels de voitures"),
        (("circuits", 0, "track_temp_c"), {"min": 30, "max": 20}, "inférieur ou égal"),
        (("anomalies", "pressure_drop", "delta_bar", "max"), 1.5, "reference_pressure_bar"),
        (("tyres", "inconnu"), 1, "Extra inputs"),
        (("compounds",), {}, "compounds doit définir"),
    ],
)
def test_invalid_configuration_is_rejected(
    config: SyntheticConfig, path: tuple[str | int, ...], value: object, message: str
) -> None:
    raw: Any = config.model_dump()
    target = raw
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ValidationError, match=message):
        SyntheticConfig.model_validate(raw)

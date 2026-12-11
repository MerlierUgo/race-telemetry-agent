"""Lecture des Parquet : conversion d'unités, plages de validité, trous, erreurs sans fuite."""

from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fixtures.raw_runs import make_raw_run
from fixtures.real_files import (
    ALIASES,
    CIRCUIT_ALIAS,
    MARKER,
    file_name,
    source_column,
    write_dataset,
)

from race_telemetry_agent.pipeline import PipelineConfig, PipelineError, prepare_run
from race_telemetry_agent.pipeline.model import REQUIRED_COLUMNS
from race_telemetry_agent.real_data import RealDataError, RealRunReader

CONFIG = PipelineConfig(target_rate_hz=10, time_tolerance_s=0.005, slip_ratio_min_speed_kph=10.0)


def _reader(directory: Path) -> RealRunReader:
    return RealRunReader.load(directory)


def test_source_units_are_converted_to_canonical_units(tmp_path: Path) -> None:
    originals = write_dataset(tmp_path)
    runs = list(_reader(tmp_path).iter_runs())
    assert [r.run_id for r in runs] == [7, 8]
    for run in runs:
        original = originals[run.run_id].samples
        assert list(run.samples.columns) == list(REQUIRED_COLUMNS)
        for column in REQUIRED_COLUMNS:
            np.testing.assert_allclose(
                run.samples[column], original[column], rtol=1e-9, atol=1e-9, err_msg=column
            )


def test_run_metadata_and_ids_come_from_runs_yaml(tmp_path: Path) -> None:
    write_dataset(tmp_path)
    run = next(_reader(tmp_path).iter_runs())
    assert (run.circuit.name, run.car.label, run.car.team.name, run.driver.alias) == (
        CIRCUIT_ALIAS,
        ALIASES["car"],
        ALIASES["team"],
        ALIASES["driver"],
    )
    assert (run.circuit.circuit_id, run.car.car_id, run.driver.driver_id) == (1, 1, 1)
    assert (run.sample_rate_hz, run.track_temp_c, run.air_temp_c) == (100, 31.0, 22.0)


def test_real_source_and_synthetic_fixture_give_the_same_canonical_run(tmp_path: Path) -> None:
    write_dataset(tmp_path)
    reader = _reader(tmp_path)
    real = prepare_run(next(reader.iter_runs()), reader.pipeline_config)
    reference = prepare_run(make_raw_run(run_id=7), CONFIG)
    assert [lap.lap_time_s for lap in real.laps] == [lap.lap_time_s for lap in reference.laps]
    assert [lap.lap_status for lap in real.laps] == [lap.lap_status for lap in reference.laps]
    assert [lap.avg_speed_kph for lap in real.laps] == pytest.approx(
        [lap.avg_speed_kph for lap in reference.laps], abs=1e-3
    )


def test_nulls_in_the_file_become_nan_for_the_pipeline(tmp_path: Path) -> None:
    def edit(_: int, frame: pd.DataFrame) -> pd.DataFrame:
        frame[source_column("temp_c", "FL")] = frame[source_column("temp_c", "FL")].astype(object)
        frame.loc[10:19, source_column("temp_c", "FL")] = None
        frame[source_column("temp_c", "FL")] = frame[source_column("temp_c", "FL")].astype(float)
        return frame

    write_dataset(tmp_path, run_ids=(7,), edit=edit)
    reader = _reader(tmp_path)
    raw, report = reader.read_run(reader.specs()[0])
    assert raw.samples["temp_c_FL"].isna().sum() == 10
    assert report.missing["temp_c"] == 10 and report.filled == {
        "t_lap_s": 0,
        "distance_m": 0,
        "speed_kph": 0,
    }


# --- Plage de validité --------------------------------------------------------------------------


def test_valid_range_is_checked_in_source_units_before_conversion(tmp_path: Path) -> None:
    def edit(_: int, frame: pd.DataFrame) -> pd.DataFrame:
        frame.loc[5, source_column("temp_c", "RL")] = 123456.789  # valeur marqueur
        return frame

    write_dataset(tmp_path, run_ids=(7,), temp_valid="{min: 250, max: 500}", edit=edit)
    reader = _reader(tmp_path)
    with pytest.raises(
        RealDataError,
        match=r"^run 7, canal temp_c, roue RL : hors plage de validité \(mapping\), 1 échant",
    ) as error:
        reader.read_run(reader.specs()[0])
    assert "123456" not in str(error.value) and MARKER not in str(error.value)


def test_valid_range_ignores_missing_values_and_passes_when_inside(tmp_path: Path) -> None:
    write_dataset(tmp_path, run_ids=(7,), temp_valid="{min: 250, max: 500}")  # 353 à 365 K
    reader = _reader(tmp_path)
    reader.read_run(reader.specs()[0])


# --- Erreurs de lecture : aucune fuite -----------------------------------------------------------


def test_missing_source_column_is_reported_by_canonical_name_only(tmp_path: Path) -> None:
    def edit(_: int, frame: pd.DataFrame) -> pd.DataFrame:
        return frame.drop(columns=[source_column("pressure_bar", "RR"), source_column("speed_kph")])

    write_dataset(tmp_path, run_ids=(7,), edit=edit)
    reader = _reader(tmp_path)
    with pytest.raises(RealDataError) as error:
        reader.read_run(reader.specs()[0])
    assert str(error.value) == (
        "run 7 : colonne source absente pour : canal speed_kph ; canal pressure_bar, roue RR"
    )
    assert MARKER not in str(error.value)


def test_non_numeric_column_is_refused_without_its_content(tmp_path: Path) -> None:
    def edit(_: int, frame: pd.DataFrame) -> pd.DataFrame:
        frame[source_column("distance_m")] = "valeur-zq"
        return frame

    write_dataset(tmp_path, run_ids=(7,), edit=edit)
    reader = _reader(tmp_path)
    with pytest.raises(RealDataError, match="run 7, canal distance_m : type non numérique") as e:
        reader.read_run(reader.specs()[0])
    assert MARKER not in str(e.value)


def test_missing_or_corrupt_file_never_cites_path_or_system_message(tmp_path: Path) -> None:
    write_dataset(tmp_path, run_ids=(7, 8))
    (tmp_path / file_name(7)).unlink()
    (tmp_path / file_name(8)).write_bytes(b"pas du parquet zq")
    reader = _reader(tmp_path)
    for spec in reader.specs():
        with pytest.raises(RealDataError) as error:
            reader.read_run(spec)
        assert str(error.value) == f"run {spec.run_id} : fichier de données illisible ou absent"


def test_file_outside_the_data_directory_is_refused(tmp_path: Path) -> None:
    """Défense en profondeur : même si la validation de `runs.yaml` était contournée."""
    data = tmp_path / "donnees"
    data.mkdir()
    write_dataset(data, run_ids=(7,))
    reader = _reader(data)
    escaping = reader.specs()[0].model_copy(update={"file": "../hors.parquet"})
    with pytest.raises(RealDataError, match="run 7 : fichier hors du dossier de données"):
        reader.read_run(escaping)


def test_unexpected_parquet_extra_columns_are_ignored(tmp_path: Path) -> None:
    def edit(_: int, frame: pd.DataFrame) -> pd.DataFrame:
        frame["colonne_inutile_zq"] = 1.0
        return frame

    write_dataset(tmp_path, run_ids=(7,), edit=edit)
    raw = next(_reader(tmp_path).iter_runs())
    assert list(raw.samples.columns) == list(REQUIRED_COLUMNS)


# --- Trous isolés : tolérance --------------------------------------------------------------------


def _gap_edit(length: int, channel: str = "speed_kph", start: int = 500):  # type: ignore[no-untyped-def]
    def edit(_: int, frame: pd.DataFrame) -> pd.DataFrame:
        frame.loc[start : start + length - 1, source_column(channel)] = np.nan
        return frame

    return edit


def test_gaps_are_rejected_by_default(tmp_path: Path) -> None:
    write_dataset(tmp_path, run_ids=(7,), edit=_gap_edit(1))
    reader = _reader(tmp_path)
    assert reader.mapping.gaps.max_fill_samples == 0
    raw, report = reader.read_run(reader.specs()[0])
    assert report.filled["speed_kph"] == 0 and report.missing["speed_kph"] == 1
    with pytest.raises(PipelineError, match="run 7"):
        prepare_run(raw, reader.pipeline_config)


@pytest.mark.parametrize("channel", ["t_lap_s", "distance_m", "speed_kph"])
def test_isolated_gaps_up_to_the_limit_are_filled_when_enabled(
    tmp_path: Path, channel: str
) -> None:
    originals = write_dataset(tmp_path, run_ids=(7,), max_fill=3, edit=_gap_edit(3, channel))
    reader = _reader(tmp_path)
    raw, report = reader.read_run(reader.specs()[0])
    assert report.filled[channel] == 3 and report.missing[channel] == 3
    assert not raw.samples[channel].isna().any()
    np.testing.assert_allclose(
        raw.samples[channel], originals[7].samples[channel], rtol=1e-4, atol=1e-3
    )
    prepare_run(raw, reader.pipeline_config)


def test_gaps_longer_than_the_limit_still_reject_the_run(tmp_path: Path) -> None:
    write_dataset(tmp_path, run_ids=(7,), max_fill=3, edit=_gap_edit(4))
    reader = _reader(tmp_path)
    raw, report = reader.read_run(reader.specs()[0])
    assert report.filled["speed_kph"] == 0
    with pytest.raises(PipelineError):
        prepare_run(raw, reader.pipeline_config)


def test_gap_at_the_start_of_a_lap_is_not_filled(tmp_path: Path) -> None:
    write_dataset(tmp_path, run_ids=(7,), max_fill=3, edit=_gap_edit(1, "t_lap_s", start=0))
    reader = _reader(tmp_path)
    raw, report = reader.read_run(reader.specs()[0])
    assert report.filled["t_lap_s"] == 0 and raw.samples["t_lap_s"].isna().sum() == 1


def test_parquet_written_with_pyarrow_nulls_are_read(tmp_path: Path) -> None:
    """Les valeurs `null` Parquet (et pas seulement NaN) sont des trous."""
    write_dataset(tmp_path, run_ids=(7,))
    path = tmp_path / file_name(7)
    table = pq.read_table(path)
    column = source_column("slip_ratio", "FR")
    values = table.column(column).to_pylist()
    values[3] = None
    table = table.set_column(
        table.schema.get_field_index(column), column, pa.array(values, type=pa.float64())
    )
    pq.write_table(table, path)
    reader = _reader(tmp_path)
    raw, report = reader.read_run(reader.specs()[0])
    assert raw.samples["slip_ratio_FR"].isna().sum() == 1 and report.missing["slip_ratio"] == 1


def test_unknown_metadata_stays_unknown_and_goes_through_the_pipeline(tmp_path: Path) -> None:
    """Date, températures et sens du circuit facultatifs : absents = None, jamais inventés."""
    write_dataset(tmp_path, run_ids=(7,))
    runs_file = tmp_path / "runs.yaml"
    text = runs_file.read_text(encoding="utf-8")
    for key in ("    direction: clockwise\n", "    date: 2025-03-01\n"):
        assert key in text
        text = text.replace(key, "")
    text = text.replace("    track_temp_c: 31.0\n", "").replace("    air_temp_c: 22.0\n", "")
    runs_file.write_text(text, encoding="utf-8")

    raw = next(_reader(tmp_path).iter_runs())
    assert (raw.run_date, raw.track_temp_c, raw.air_temp_c, raw.circuit.direction) == (
        None,
        None,
        None,
        None,
    )
    run = prepare_run(raw, CONFIG)
    assert (run.run_date, run.track_temp_c, run.air_temp_c, run.circuit.direction) == (
        None,
        None,
        None,
        None,
    )

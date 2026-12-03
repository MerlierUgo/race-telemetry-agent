"""Garde-fou des données réelles et contrat commun des sources (synthétique et réelle)."""

from collections.abc import Callable
from pathlib import Path

import pytest
from fixtures.real_files import write_dataset
from fixtures.synthetic_data import prepare_all, small_dict

from race_telemetry_agent.pipeline import DataSource, PipelineConfig, RawRun, prepare_run
from race_telemetry_agent.pipeline.model import REQUIRED_COLUMNS
from race_telemetry_agent.real_data import RealDataNotAllowedError, RealDataSource
from race_telemetry_agent.real_data import reader as reader_module
from race_telemetry_agent.synthetic import SyntheticConfig, SyntheticDataSource


def test_real_source_refuses_before_any_disk_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*_: object, **__: object) -> None:
        raise AssertionError("accès disque avant le refus")

    monkeypatch.setattr(reader_module.RealRunReader, "load", classmethod(forbidden))
    with pytest.raises(RealDataNotAllowedError, match="ollama ou azure_openai"):
        RealDataSource(tmp_path / "inexistant", real_data_allowed=False)


def test_real_source_is_built_when_the_provider_is_allowed(tmp_path: Path) -> None:
    write_dataset(tmp_path, run_ids=(7,))
    source = RealDataSource(tmp_path, real_data_allowed=True)
    assert source.kind == "real"
    assert [r.run_id for r in source.iter_runs()] == [7]


def _synthetic(_: Path) -> tuple[DataSource, PipelineConfig]:
    config = SyntheticConfig.model_validate(small_dict(seed=3))
    return SyntheticDataSource(config), config.pipeline.pipeline_config()


def _real(directory: Path) -> tuple[DataSource, PipelineConfig]:
    write_dataset(directory)
    source = RealDataSource(directory, real_data_allowed=True)
    return source, source.pipeline_config


@pytest.fixture(params=["synthetic", "real"])
def source_and_config(
    request: pytest.FixtureRequest, tmp_path: Path
) -> tuple[DataSource, PipelineConfig]:
    build: Callable[[Path], tuple[DataSource, PipelineConfig]] = (
        _synthetic if request.param == "synthetic" else _real
    )
    return build(tmp_path)


def _signature(run: RawRun) -> tuple[int, int, str]:
    return run.run_id, len(run.samples), run.tyre_type


def test_contract_kind_and_stable_order(
    source_and_config: tuple[DataSource, PipelineConfig],
) -> None:
    source, _ = source_and_config
    assert source.kind in ("synthetic", "real")
    first = [_signature(r) for r in source.iter_runs()]
    assert first and first == [_signature(r) for r in source.iter_runs()]
    ids = [signature[0] for signature in first]
    assert len(set(ids)) == len(ids)


def test_contract_runs_have_the_canonical_columns_and_prepare_cleanly(
    source_and_config: tuple[DataSource, PipelineConfig],
) -> None:
    source, config = source_and_config
    for raw in source.iter_runs():
        assert isinstance(raw, RawRun)
        assert list(raw.samples.columns) == list(REQUIRED_COLUMNS)
        assert raw.sample_rate_hz % config.target_rate_hz == 0
        run = prepare_run(raw, config)
        assert run.laps[0].lap_status == "outlap" and run.laps[-1].lap_status == "inlap"
        for lap in run.laps:
            assert sum(s.sector_time_s for s in lap.sectors) == pytest.approx(lap.lap_time_s)


def test_synthetic_helper_still_prepares_everything() -> None:
    config = SyntheticConfig.model_validate(small_dict(seed=3))
    assert prepare_all(config)

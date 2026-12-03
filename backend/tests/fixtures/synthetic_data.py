"""Configurations réduites du générateur synthétique, partagées par les tests."""

from pathlib import Path
from typing import Any

import yaml

from race_telemetry_agent.pipeline import CanonicalRun, prepare_run
from race_telemetry_agent.synthetic import SyntheticConfig, SyntheticDataSource

CONFIG_PATH = Path(__file__).resolve().parents[3] / "data" / "synthetic" / "config.yaml"


def config_dict() -> dict[str, Any]:
    loaded = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def small_dict(seed: int | None = None) -> dict[str, Any]:
    """Un circuit, deux pilotes, quatre runs : assez pour les propriétés, vite généré."""
    data = config_dict()
    data["circuits"] = data["circuits"][:1]
    data["drivers"] = data["drivers"][:2]
    data["runs"]["per_pair"] = 2
    data["runs"]["extra"] = 0
    data["runs"]["laps_min"] = 6
    data["runs"]["laps_max"] = 7
    if seed is not None:
        data["seed"] = seed
    return data


def prepare_all(config: SyntheticConfig) -> list[CanonicalRun]:
    pipeline = config.pipeline.pipeline_config()
    return [prepare_run(raw, pipeline) for raw in SyntheticDataSource(config).iter_runs()]

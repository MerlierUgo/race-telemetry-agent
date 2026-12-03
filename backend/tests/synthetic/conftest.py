import pytest
from fixtures.synthetic_data import prepare_all, small_dict

from race_telemetry_agent.pipeline import CanonicalRun
from race_telemetry_agent.synthetic import SyntheticConfig


@pytest.fixture(scope="session")
def small_config() -> SyntheticConfig:
    return SyntheticConfig.model_validate(small_dict())


@pytest.fixture(scope="session")
def small_runs(small_config: SyntheticConfig) -> list[CanonicalRun]:
    return prepare_all(small_config)

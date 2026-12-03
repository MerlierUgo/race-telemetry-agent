"""Données synthétiques : même schéma et même chaîne que les données réelles."""

from race_telemetry_agent.synthetic.config import SyntheticConfig, load_config
from race_telemetry_agent.synthetic.generator import RunPlan, SyntheticDataSource, plan_runs

__all__ = ["RunPlan", "SyntheticConfig", "SyntheticDataSource", "load_config", "plan_runs"]

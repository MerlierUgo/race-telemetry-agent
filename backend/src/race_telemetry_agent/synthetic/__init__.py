"""Générateur de données synthétiques à graine fixe, au schéma canonique `telemetry`.

Paramètres : `data/synthetic/config.yaml` (source unique, aucune valeur par défaut dans le
code). Les données sont inventées : aucun nom ni valeur issu de données réelles.
"""

from race_telemetry_agent.synthetic.config import SyntheticConfig, load_config
from race_telemetry_agent.synthetic.generator import SyntheticData, generate

__all__ = ["SyntheticConfig", "SyntheticData", "generate", "load_config"]

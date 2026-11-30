"""Écriture CSV reproductible et empreinte des données générées.

L'empreinte porte sur les octets des CSV : fins de ligne, format des décimaux et des dates
sont fixés pour qu'elle soit la même sous Windows et sous Linux.
"""

import hashlib
from collections.abc import Mapping
from pathlib import Path

from race_telemetry_agent.synthetic.generator import SyntheticData

FLOAT_FORMAT = "%.3f"
DATE_FORMAT = "%Y-%m-%dT%H:%M:%S%z"
ANOMALIES_FILE = "anomalies.csv"
TOTAL_LABEL = "TOTAL"

UPDATE_COMMAND = "uv run python -m race_telemetry_agent.synthetic fingerprint --update"


def render_csv(data: SyntheticData) -> dict[str, bytes]:
    """Contenu de chaque fichier : un CSV par table, plus la vérité terrain."""
    frames = {f"{name}.csv": frame for name, frame in data.dataset.tables().items()}
    frames[ANOMALIES_FILE] = data.anomalies
    return {
        filename: frame.to_csv(
            index=False,
            lineterminator="\n",
            float_format=FLOAT_FORMAT,
            date_format=DATE_FORMAT,
        ).encode("utf-8")
        for filename, frame in frames.items()
    }


def write_files(files: Mapping[str, bytes], output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    for filename, content in files.items():
        (output_dir / filename).write_bytes(content)


def fingerprint(files: Mapping[str, bytes]) -> str:
    """Une ligne `sha256  fichier` par fichier (triés), puis une ligne pour l'ensemble."""
    lines = [f"{hashlib.sha256(files[name]).hexdigest()}  {name}" for name in sorted(files)]
    total = hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()
    return "\n".join([*lines, f"{total}  {TOTAL_LABEL}"]) + "\n"


def _parse(text: str) -> dict[str, str]:
    pairs = (line.split() for line in text.splitlines() if line.strip())
    return {parts[-1]: parts[0] for parts in pairs}


def changed_files(reference: str, current: str) -> list[str]:
    """Fichiers dont l'empreinte diffère, apparaît ou disparaît (hors ligne d'ensemble)."""
    old, new = _parse(reference), _parse(current)
    names = (set(old) | set(new)) - {TOTAL_LABEL}
    return sorted(name for name in names if old.get(name) != new.get(name))


def mismatch_message(reference: str, current: str) -> str:
    changed = ", ".join(changed_files(reference, current)) or "fichier de référence mal formé"
    return (
        "Les données synthétiques ont changé (nouvelle version de numpy ou de pandas, ou "
        "changement du générateur ou de config.yaml).\n"
        f"Fichiers différents : {changed}.\n"
        "Il faut régénérer anomalies.csv et la vérité terrain de l'évaluation "
        "(eval/questions.yaml, à venir).\n"
        f"Si le changement est voulu : {UPDATE_COMMAND}"
    )

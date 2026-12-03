"""Ligne de commande du générateur (depuis la racine du dépôt).

    python -m race_telemetry_agent.synthetic                 # vérifie l'empreinte de référence
    python -m race_telemetry_agent.synthetic --update        # l'accepte et la remplace

Affiche aussi les volumes et les durées de chaque étape (génération, chaîne commune, empreinte).
"""

import argparse
import sys
import time
from collections.abc import Sequence
from pathlib import Path

import yaml

from race_telemetry_agent.pipeline import CanonicalRun, prepare_run
from race_telemetry_agent.synthetic.config import load_config
from race_telemetry_agent.synthetic.fingerprint import fingerprint
from race_telemetry_agent.synthetic.generator import SyntheticDataSource

# Chemins relatifs au répertoire courant, remplaçables en ligne de commande.
DEFAULT_CONFIG = Path("data/synthetic/config.yaml")
DEFAULT_REFERENCE = Path("data/synthetic/fingerprint.txt")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m race_telemetry_agent.synthetic",
        description="Générateur de données de télémétrie synthétiques : empreinte et volumes.",
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--reference", type=Path, default=DEFAULT_REFERENCE)
    parser.add_argument("--update", action="store_true", help="Remplacer l'empreinte de référence")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = load_config(args.config)
    except (OSError, yaml.YAMLError, ValueError) as exc:
        print(f"Configuration invalide ({args.config}) :\n{exc}", file=sys.stderr)
        return 2
    source = SyntheticDataSource(config)
    pipeline = config.pipeline.pipeline_config()

    generation = preparation = 0.0
    prepared: list[CanonicalRun] = []
    raw_samples = 0
    runs = source.iter_runs()
    while True:
        started = time.perf_counter()
        raw = next(runs, None)
        generation += time.perf_counter() - started
        if raw is None:
            break
        raw_samples += len(raw.samples)
        started = time.perf_counter()
        prepared.append(prepare_run(raw, pipeline))
        preparation += time.perf_counter() - started
    started = time.perf_counter()
    current = fingerprint(prepared)
    hashing = time.perf_counter() - started

    laps = sum(len(run.laps) for run in prepared)
    samples = sum(len(lap.samples) for run in prepared for lap in run.laps)
    tyre_samples = sum(len(lap.tyre_samples) for run in prepared for lap in run.laps)
    print(
        f"{len(prepared)} runs, {laps} tours, {raw_samples} échantillons source, "
        f"{samples} sample, {tyre_samples} tyre_sample\n"
        f"génération {generation:.1f} s, chaîne commune {preparation:.1f} s, "
        f"empreinte {hashing:.1f} s\nempreinte {current}"
    )
    if args.update:
        args.reference.write_text(current + "\n", encoding="utf-8", newline="\n")
        print(f"Empreinte de référence mise à jour : {args.reference}")
        return 0
    if not args.reference.is_file():
        print(f"Empreinte de référence absente : {args.reference}", file=sys.stderr)
        return 1
    expected = args.reference.read_text(encoding="utf-8").strip()
    if expected != current:
        print(
            f"L'empreinte diffère de la référence ({expected}).\n"
            "Changement voulu : relancer avec --update et le consigner au journal.",
            file=sys.stderr,
        )
        return 1
    print("Empreinte conforme à la référence.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Ligne de commande du générateur.

Usage (depuis la racine du dépôt) :
    python -m race_telemetry_agent.synthetic generate
    python -m race_telemetry_agent.synthetic fingerprint            # vérifie l'empreinte
    python -m race_telemetry_agent.synthetic fingerprint --update   # l'accepte et régénère
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

import yaml

from race_telemetry_agent.synthetic.config import load_config
from race_telemetry_agent.synthetic.export import (
    fingerprint,
    mismatch_message,
    render_csv,
    write_files,
)
from race_telemetry_agent.synthetic.generator import generate

# Chemins relatifs au répertoire courant, remplaçables en ligne de commande.
DEFAULT_CONFIG = Path("data/synthetic/config.yaml")
DEFAULT_OUTPUT = Path("data/synthetic/generated")
DEFAULT_REFERENCE = Path("data/synthetic/fingerprint.txt")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m race_telemetry_agent.synthetic",
        description="Générateur de données de télémétrie synthétiques.",
    )
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    common.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)

    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("generate", parents=[common], help="Écrire les CSV")
    check = sub.add_parser(
        "fingerprint", parents=[common], help="Comparer à l'empreinte de référence"
    )
    check.add_argument("--reference", type=Path, default=DEFAULT_REFERENCE)
    check.add_argument(
        "--update",
        action="store_true",
        help="Remplacer l'empreinte de référence et régénérer les CSV (anomalies comprises)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        data = generate(load_config(args.config))
    # ValueError couvre les erreurs de validation pydantic.
    except (OSError, yaml.YAMLError, ValueError) as exc:
        print(f"Génération impossible ({args.config}) :\n{exc}", file=sys.stderr)
        return 2
    files = render_csv(data)

    if args.action == "generate":
        write_files(files, args.output)
        print(
            f"{len(files)} fichiers écrits dans {args.output} : {len(data.dataset.lap)} tours, "
            f"{len(data.anomalies)} anomalies."
        )
        return 0

    current = fingerprint(files)
    if args.update:
        write_files(files, args.output)
        args.reference.write_bytes(current.encode("utf-8"))
        print(f"Empreinte mise à jour : {args.reference} (CSV régénérés dans {args.output}).")
        return 0
    if not args.reference.is_file():
        print(f"Empreinte de référence absente : {args.reference}", file=sys.stderr)
        return 1
    reference = args.reference.read_text(encoding="utf-8")
    if reference != current:
        print(mismatch_message(reference, current), file=sys.stderr)
        return 1
    print("Empreinte identique à la référence.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

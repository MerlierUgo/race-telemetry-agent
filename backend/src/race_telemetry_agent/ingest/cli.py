"""Ligne de commande d'ingestion. Rôle utilisé : propriétaire (`MIGRATIONS_DATABASE_URL`).

    python -m race_telemetry_agent.ingest synthetic [--config data/synthetic/config.yaml]
                                                    [--if-empty]
    python -m race_telemetry_agent.ingest real [--dir data/real]

- `synthetic` : pile de développement (`db-init` au premier `up`), ou depuis la racine du dépôt.
- `real` : UNIQUEMENT dans la pile « données réelles », par le service `ingest` de
  `docker-compose.real.yml` (`run --rm ingest`), lancé par l'utilisateur, jamais par l'assistant
  de code ni par `db-init`. Avant toute lecture de fichier ou de base, elle exige :
  1. `REQUIRE_REAL_DATA_ALLOWED=true`, posé seulement par ce service : lancée depuis l'hôte, la
     commande lirait `.env`, donc l'URL de la base de développement ;
  2. un fournisseur LLM autorisé (`ollama` ou `azure_openai`).

Sortie : comptes et durées, jamais une valeur de donnée. Une erreur inattendue n'est décrite que
par son type (son message peut citer une valeur, une colonne ou un fichier). Code de sortie :
0 (ingérée, ou déjà ingérée avec `--if-empty`), 1 (refus ou erreur).
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

import psycopg
import yaml
from pydantic import ValidationError

from race_telemetry_agent.db.migrate import MigrationSettings
from race_telemetry_agent.ingest.writer import IngestError, IngestReport, describe_db_error, ingest
from race_telemetry_agent.pipeline import PipelineConfig, PipelineError, RunRejectedError
from race_telemetry_agent.pipeline.source import DataSource
from race_telemetry_agent.real_data.errors import RealDataError

DEFAULT_SYNTHETIC_CONFIG = Path("data/synthetic/config.yaml")
DEFAULT_REAL_DIR = Path("data/real")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m race_telemetry_agent.ingest",
        description="Ingestion des données dans PostgreSQL (COPY, une transaction).",
    )
    sub = parser.add_subparsers(dest="kind", required=True)
    synthetic = sub.add_parser("synthetic", help="Données synthétiques (pile de développement)")
    synthetic.add_argument("--config", type=Path, default=DEFAULT_SYNTHETIC_CONFIG)
    synthetic.add_argument(
        "--if-empty", action="store_true", help="Ne rien faire si la base est déjà ingérée"
    )
    real = sub.add_parser("real", help="Données réelles (pile « données réelles » uniquement)")
    real.add_argument("--dir", type=Path, default=DEFAULT_REAL_DIR, dest="data_dir")
    return parser


def _build_source(args: argparse.Namespace) -> tuple[DataSource, PipelineConfig]:
    if args.kind == "synthetic":
        from race_telemetry_agent.synthetic import SyntheticDataSource, load_config

        config = load_config(args.config)
        return SyntheticDataSource(config), config.pipeline.pipeline_config()
    from race_telemetry_agent.config import get_settings
    from race_telemetry_agent.real_data import RealDataSource

    # Refus avant tout accès aux fichiers ou à la base : hors de la pile « données réelles »
    # (verrou de pile), puis avec un fournisseur LLM non autorisé.
    settings = get_settings()
    if not settings.require_real_data_allowed:
        raise IngestError(
            "ingestion réelle refusée hors de la pile « données réelles » "
            "(REQUIRE_REAL_DATA_ALLOWED=true absent) : la lancer avec "
            "`docker compose ... -f docker-compose.real.yml ... run --rm ingest`, voir le README"
        )
    source = RealDataSource(args.data_dir, real_data_allowed=settings.real_data_allowed)
    return source, source.pipeline_config


def _print_report(report: IngestReport, out: TextIO) -> None:
    if report.skipped:
        print("Base déjà ingérée : rien à faire (--if-empty).", file=out)
        return
    print(
        f"Ingestion « {report.kind} » terminée en {report.seconds:.1f} s "
        f"(dont COPY : {report.copy_seconds:.1f} s).",
        file=out,
    )
    print(f"Runs : {report.runs} ; tours : {report.laps}", file=out)
    for table, count in report.rows.items():
        print(f"  {table} : {count}", file=out)


def main(argv: Sequence[str] | None = None, out: TextIO | None = None) -> int:
    out = out or sys.stdout
    args = build_parser().parse_args(argv)
    try:
        source, config = _build_source(args)
        url = str(MigrationSettings().migrations_database_url)
        report = ingest(source, config, url, if_empty=bool(getattr(args, "if_empty", False)))
    except RunRejectedError as error:
        print("Run inexploitable, rien n'a été inséré :", file=out)
        for message in error.messages:
            print(f"  {message}", file=out)
        return 1
    except psycopg.Error as error:
        print(f"Échec, rien n'a été inséré : {describe_db_error(error)}", file=out)
        return 1
    except ValidationError as error:  # variables d'environnement : noms seulement, sans valeur
        print(f"Configuration invalide : {error}", file=out)
        return 1
    except (yaml.YAMLError, OSError) as error:
        print(f"Configuration illisible ({type(error).__name__})", file=out)
        return 1
    except (IngestError, PipelineError, RealDataError) as error:
        # Exceptions du projet, dont RealDataNotAllowedError : messages sans valeur.
        print(f"Échec, rien n'a été inséré : {error}", file=out)
        return 1
    except Exception as error:  # message d'une erreur inattendue : peut contenir des valeurs
        print(f"Échec, rien n'a été inséré : erreur inattendue ({type(error).__name__})", file=out)
        return 1
    _print_report(report, out)
    return 0

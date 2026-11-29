"""Migrations Alembic, configurées dans le code (pas de `alembic.ini`).

Les migrations vivent dans le package (`db/migrations/`) : elles partent dans l'image Docker
avec le reste du code. Elles s'exécutent en tant que `telemetry_owner`
(`MIGRATIONS_DATABASE_URL`), jamais en superutilisateur.

Usage :
    python -m race_telemetry_agent.db.migrate upgrade [head]
    python -m race_telemetry_agent.db.migrate downgrade <révision|base>
    python -m race_telemetry_agent.db.migrate current
    python -m race_telemetry_agent.db.migrate history
    python -m race_telemetry_agent.db.migrate revision -m "message" [--autogenerate] [--rev-id 0002]
"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from alembic import command
from alembic.config import Config
from pydantic import Field, PostgresDsn, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


class MigrationSettings(BaseSettings):
    """URL du rôle propriétaire, lue uniquement par les migrations."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        env_ignore_empty=True,
        hide_input_in_errors=True,
    )

    migrations_database_url: PostgresDsn = Field(
        description="URL de telemetry_owner (postgresql+psycopg://...)"
    )


def make_config(database_url: str | None = None) -> Config:
    """Configuration Alembic construite en mémoire.

    L'URL passe par `Config.attributes` et non par `sqlalchemy.url` : configparser
    interpréterait un `%` du mot de passe, et l'URL n'apparaît dans aucun fichier.
    Sans URL explicite, `env.py` la lit dans l'environnement au moment de se connecter
    (une révision vide n'a pas besoin de base).
    """
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    # Fichiers nommés `0002_message.py` quand on passe --rev-id 0002.
    config.set_main_option("file_template", "%%(rev)s_%%(slug)s")
    if database_url is not None:
        config.attributes["database_url"] = database_url
    return config


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m race_telemetry_agent.db.migrate",
        description="Migrations Alembic du schéma telemetry.",
    )
    sub = parser.add_subparsers(dest="action", required=True)

    upgrade = sub.add_parser("upgrade", help="Appliquer les migrations")
    upgrade.add_argument("revision", nargs="?", default="head")

    downgrade = sub.add_parser("downgrade", help="Annuler des migrations")
    downgrade.add_argument("revision", help="Révision cible, ou 'base' pour tout annuler")

    sub.add_parser("current", help="Révision appliquée en base")
    sub.add_parser("history", help="Historique des révisions")

    revision = sub.add_parser("revision", help="Créer une nouvelle révision")
    revision.add_argument("-m", "--message", required=True)
    revision.add_argument(
        "--autogenerate",
        action="store_true",
        help="Comparer la base migrée à db/schema.py (nécessite MIGRATIONS_DATABASE_URL)",
    )
    revision.add_argument("--rev-id", help="Identifiant explicite, ex. 0002")
    return parser


def run(argv: Sequence[str] | None = None, config: Config | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = config or make_config()
    match args.action:
        case "upgrade":
            command.upgrade(config, args.revision)
            print(f"Migrations appliquées jusqu'à : {args.revision}")
        case "downgrade":
            command.downgrade(config, args.revision)
            print(f"Migrations annulées jusqu'à : {args.revision}")
        case "current":
            command.current(config)
        case "history":
            command.history(config)
        case "revision":
            command.revision(
                config,
                message=args.message,
                autogenerate=args.autogenerate,
                rev_id=args.rev_id,
            )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    try:
        return run(argv)
    except ValidationError as exc:
        print(f"Configuration des migrations invalide :\n{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

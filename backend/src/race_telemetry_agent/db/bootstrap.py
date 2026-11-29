"""Amorçage idempotent de la base, exécuté en superutilisateur (service `db-init`).

Ce que fait l'amorçage, et lui seul (Alembic n'a pas les droits nécessaires) :
- crée les 3 rôles s'ils n'existent pas, et réapplique à CHAQUE exécution leurs attributs
  (LOGIN, aucun privilège d'administration) et leurs mots de passe lus dans l'environnement ;
- crée les schémas `telemetry` (propriétaire `telemetry_owner`) et `agent_state`
  (propriétaire `agent_state_writer`) ;
- retire `CREATE` sur le schéma `public` à tout le monde ;
- règle les paramètres par rôle (`search_path`, lecture seule et `statement_timeout` du lecteur).

Les tables, les GRANT et les DEFAULT PRIVILEGES relèvent de la migration Alembic.

Usage : `python -m race_telemetry_agent.db.bootstrap`
"""

import sys

import psycopg
from psycopg import sql
from pydantic import Field, PostgresDsn, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

TELEMETRY_OWNER = "telemetry_owner"
TELEMETRY_READER = "telemetry_reader"
AGENT_STATE_WRITER = "agent_state_writer"
ROLES = (TELEMETRY_OWNER, TELEMETRY_READER, AGENT_STATE_WRITER)

TELEMETRY_SCHEMA = "telemetry"
AGENT_STATE_SCHEMA = "agent_state"


class BootstrapSettings(BaseSettings):
    """Paramètres de l'amorçage. Séparés de `Settings` : l'application ne voit jamais le
    compte superutilisateur ni les mots de passe des autres rôles."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        env_ignore_empty=True,
        hide_input_in_errors=True,
    )

    bootstrap_database_url: PostgresDsn = Field(
        description="URL du superutilisateur (postgresql+psycopg://...)"
    )
    telemetry_owner_password: SecretStr = Field(min_length=8)
    telemetry_reader_password: SecretStr = Field(min_length=8)
    agent_state_writer_password: SecretStr = Field(min_length=8)
    telemetry_reader_statement_timeout_ms: int = Field(
        default=5000,
        gt=0,
        description="Durée maximale d'une requête du lecteur (ms). Protection d'appoint : le "
        "rôle peut la modifier lui-même ; la limite applicative s'y ajoute (étape 3).",
    )

    def passwords(self) -> dict[str, SecretStr]:
        return {
            TELEMETRY_OWNER: self.telemetry_owner_password,
            TELEMETRY_READER: self.telemetry_reader_password,
            AGENT_STATE_WRITER: self.agent_state_writer_password,
        }


def to_libpq_url(url: str) -> str:
    """`postgresql+psycopg://...` (SQLAlchemy) → `postgresql://...` (psycopg)."""
    return make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)


def build_statements(settings: BootstrapSettings) -> list[sql.SQL | sql.Composed]:
    """Liste ordonnée des instructions de l'amorçage (toutes idempotentes)."""
    statements: list[sql.SQL | sql.Composed] = []

    for role, password in settings.passwords().items():
        # CREATE ROLE n'a pas de IF NOT EXISTS : bloc DO qui teste pg_roles.
        statements.append(
            sql.SQL(
                "DO $$ BEGIN "
                "IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = {name}) THEN "
                "CREATE ROLE {role}; "
                "END IF; END $$"
            ).format(name=sql.Literal(role), role=sql.Identifier(role))
        )
        # Attributs et mot de passe réappliqués à chaque exécution. ALTER ROLE n'accepte pas
        # de paramètre lié : le mot de passe est échappé par psycopg (sql.Literal).
        statements.append(
            sql.SQL(
                "ALTER ROLE {role} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                "NOREPLICATION NOBYPASSRLS INHERIT PASSWORD {password}"
            ).format(
                role=sql.Identifier(role),
                password=sql.Literal(password.get_secret_value()),
            )
        )

    for schema, owner in (
        (TELEMETRY_SCHEMA, TELEMETRY_OWNER),
        (AGENT_STATE_SCHEMA, AGENT_STATE_WRITER),
    ):
        statements.append(
            sql.SQL("CREATE SCHEMA IF NOT EXISTS {schema} AUTHORIZATION {owner}").format(
                schema=sql.Identifier(schema), owner=sql.Identifier(owner)
            )
        )
        # Si le schéma existait déjà avec un autre propriétaire, on le corrige.
        statements.append(
            sql.SQL("ALTER SCHEMA {schema} OWNER TO {owner}").format(
                schema=sql.Identifier(schema), owner=sql.Identifier(owner)
            )
        )

    statements.append(sql.SQL("REVOKE CREATE ON SCHEMA public FROM PUBLIC"))

    # Pas de search_path pour telemetry_owner : si `telemetry` était son schéma par défaut,
    # la réflexion d'Alembic y verrait des tables « sans schéma » et l'autogénération
    # proposerait de tout recréer. Ses migrations qualifient toujours le schéma.
    role_settings: list[tuple[str, str, sql.Composable]] = [
        (TELEMETRY_READER, "search_path", sql.Identifier(TELEMETRY_SCHEMA)),
        (TELEMETRY_READER, "default_transaction_read_only", sql.SQL("on")),
        (
            TELEMETRY_READER,
            "statement_timeout",
            sql.Literal(f"{settings.telemetry_reader_statement_timeout_ms}ms"),
        ),
        (AGENT_STATE_WRITER, "search_path", sql.Identifier(AGENT_STATE_SCHEMA)),
    ]
    for role, parameter, value in role_settings:
        statements.append(
            sql.SQL("ALTER ROLE {role} SET {parameter} = {value}").format(
                role=sql.Identifier(role), parameter=sql.Identifier(parameter), value=value
            )
        )
    return statements


def run_bootstrap(settings: BootstrapSettings) -> None:
    """Exécute l'amorçage dans une seule transaction (tout ou rien)."""
    url = to_libpq_url(str(settings.bootstrap_database_url))
    with psycopg.connect(url) as conn, conn.transaction():
        for statement in build_statements(settings):
            conn.execute(statement)


def main() -> int:
    try:
        settings = BootstrapSettings()
    except ValidationError as exc:
        # hide_input_in_errors : le message nomme les variables, sans leurs valeurs.
        print(f"Configuration de l'amorçage invalide :\n{exc}", file=sys.stderr)
        return 2
    run_bootstrap(settings)
    print(f"Amorçage terminé : rôles {', '.join(ROLES)} et schémas prêts.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())

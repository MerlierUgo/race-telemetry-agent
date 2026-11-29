"""PostgreSQL jetable pour les tests d'intégration (testcontainers).

Les tests tournent depuis l'hôte (`uv run pytest -m integration`), jamais dans le conteneur
backend : aucun socket Docker n'est monté dans un conteneur. Sans Docker, ils sont sautés.

Un seul conteneur par session de tests : amorçage puis `upgrade head`, comme `db-init`.
Les tests qui modifient l'état (mot de passe, downgrade) le restaurent eux-mêmes.
"""

from collections.abc import Iterator
from dataclasses import dataclass

import psycopg
import pytest
from alembic import command
from sqlalchemy.engine import make_url

from race_telemetry_agent.db.bootstrap import (
    AGENT_STATE_WRITER,
    TELEMETRY_OWNER,
    TELEMETRY_READER,
    BootstrapSettings,
    run_bootstrap,
)
from race_telemetry_agent.db.migrate import make_config

POSTGRES_IMAGE = "postgres:16-alpine"
SUPERUSER = "admin"
SUPERUSER_PASSWORD = "admin-test-pwd"  # conteneur jetable, local
PASSWORDS = {
    TELEMETRY_OWNER: "owner-test-pwd",
    TELEMETRY_READER: "reader-test-pwd",
    AGENT_STATE_WRITER: "writer-test-pwd",
}
# Court, pour que le test du timeout reste rapide.
READER_STATEMENT_TIMEOUT_MS = 300


@dataclass(frozen=True)
class Postgres:
    """Accès au Postgres de test, rôle par rôle."""

    superuser_url: str  # forme SQLAlchemy : postgresql+psycopg://...

    def url(self, role: str, password: str | None = None) -> str:
        """URL SQLAlchemy du rôle (mot de passe de test par défaut)."""
        return (
            make_url(self.superuser_url)
            .set(username=role, password=password or PASSWORDS[role])
            .render_as_string(hide_password=False)
        )

    def connect(
        self, role: str, password: str | None = None
    ) -> psycopg.Connection[tuple[object, ...]]:
        """Connexion psycopg en autocommit : chaque instruction est sa propre transaction."""
        libpq = make_url(self.url(role, password)).set(drivername="postgresql")
        return psycopg.connect(libpq.render_as_string(hide_password=False), autocommit=True)

    def connect_superuser(self) -> psycopg.Connection[tuple[object, ...]]:
        return self.connect(SUPERUSER, SUPERUSER_PASSWORD)

    def bootstrap_settings(self, **overrides: object) -> BootstrapSettings:
        values: dict[str, object] = {
            "bootstrap_database_url": self.superuser_url,
            "telemetry_owner_password": PASSWORDS[TELEMETRY_OWNER],
            "telemetry_reader_password": PASSWORDS[TELEMETRY_READER],
            "agent_state_writer_password": PASSWORDS[AGENT_STATE_WRITER],
            "telemetry_reader_statement_timeout_ms": READER_STATEMENT_TIMEOUT_MS,
            "_env_file": None,
        }
        values.update(overrides)
        return BootstrapSettings(**values)  # type: ignore[arg-type]


def _docker_available() -> bool:
    try:
        import docker

        client = docker.from_env()
        try:
            return bool(client.ping())
        finally:
            client.close()
    except Exception:
        return False


@pytest.fixture(scope="session")
def postgres() -> Iterator[Postgres]:
    if not _docker_available():
        pytest.skip("Docker indisponible : tests d'intégration PostgreSQL sautés")

    from testcontainers.community.postgres import PostgresContainer

    with PostgresContainer(
        POSTGRES_IMAGE,
        username=SUPERUSER,
        password=SUPERUSER_PASSWORD,
        dbname="telemetry",
        driver="psycopg",
    ) as container:
        pg = Postgres(superuser_url=container.get_connection_url())
        run_bootstrap(pg.bootstrap_settings())
        command.upgrade(make_config(pg.url(TELEMETRY_OWNER)), "head")
        yield pg

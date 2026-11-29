"""Droits par rôle. Seuls les droits (GRANT) sont une barrière : `default_transaction_read_only`
et `statement_timeout` sont des protections d'appoint, que le rôle peut désactiver lui-même
(les tests le montrent)."""

from collections.abc import Iterator

import pytest
from psycopg import errors

from race_telemetry_agent.db.bootstrap import AGENT_STATE_WRITER, TELEMETRY_OWNER, TELEMETRY_READER
from race_telemetry_agent.db.schema import TABLE_NAMES

from .conftest import Postgres

pytestmark = pytest.mark.integration

# Écritures tentées par le lecteur, une fois la lecture seule désactivée.
READER_WRITES = {
    "insert": "INSERT INTO telemetry.car (car_id, label) VALUES (999, 'intrus')",
    "update": "UPDATE telemetry.car SET label = label",
    "delete": "DELETE FROM telemetry.car",
    "truncate": "TRUNCATE telemetry.car CASCADE",
    "create": "CREATE TABLE telemetry.intrus (id int)",
    "drop": "DROP TABLE telemetry.car",
}


@pytest.fixture
def agent_state_table(postgres: Postgres) -> Iterator[str]:
    """Table créée par le checkpointer (simulé) dans agent_state."""
    with postgres.connect(AGENT_STATE_WRITER) as conn:
        conn.execute("CREATE TABLE agent_state.checkpoint_demo (id int PRIMARY KEY, data text)")
        conn.execute("INSERT INTO agent_state.checkpoint_demo VALUES (1, 'conversation')")
    yield "agent_state.checkpoint_demo"
    with postgres.connect(AGENT_STATE_WRITER) as conn:
        conn.execute("DROP TABLE agent_state.checkpoint_demo")


# --- telemetry_reader --------------------------------------------------------------


@pytest.mark.parametrize("table", TABLE_NAMES)
def test_reader_can_select_every_table(postgres: Postgres, table: str) -> None:
    with postgres.connect(TELEMETRY_READER) as conn:
        assert conn.execute(f"SELECT count(*) FROM telemetry.{table}").fetchone() == (0,)


def test_reader_session_is_read_only_by_default(postgres: Postgres) -> None:
    with postgres.connect(TELEMETRY_READER) as conn, pytest.raises(errors.ReadOnlySqlTransaction):
        conn.execute(READER_WRITES["insert"])


@pytest.mark.parametrize("statement", READER_WRITES.values(), ids=READER_WRITES.keys())
def test_reader_cannot_write_even_without_read_only(postgres: Postgres, statement: str) -> None:
    with postgres.connect(TELEMETRY_READER) as conn:
        # Le rôle peut lever la lecture seule lui-même : ce n'est pas une barrière...
        conn.execute("SET default_transaction_read_only = off")
        assert conn.execute("SHOW default_transaction_read_only").fetchone() == ("off",)
        # ... la vraie barrière, ce sont les droits.
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute(statement)


def test_reader_statement_timeout_applies_but_can_be_disabled(postgres: Postgres) -> None:
    with postgres.connect(TELEMETRY_READER) as conn:
        with pytest.raises(errors.QueryCanceled):
            conn.execute("SELECT pg_sleep(1)")
        # Le rôle peut aussi désactiver le timeout : la limite de durée sera donc
        # également appliquée côté application (étape 3).
        conn.execute("SET statement_timeout = 0")
        assert conn.execute("SELECT pg_sleep(0.5)").fetchone() == ("",)


def test_reader_can_select_future_tables_via_default_privileges(postgres: Postgres) -> None:
    with postgres.connect(TELEMETRY_OWNER) as conn:
        conn.execute("CREATE TABLE telemetry.future_table (id int)")
    try:
        with postgres.connect(TELEMETRY_READER) as conn:
            assert conn.execute("SELECT count(*) FROM telemetry.future_table").fetchone() == (0,)
    finally:
        with postgres.connect(TELEMETRY_OWNER) as conn:
            conn.execute("DROP TABLE telemetry.future_table")


def test_reader_cannot_read_agent_state(postgres: Postgres, agent_state_table: str) -> None:
    with postgres.connect(TELEMETRY_READER) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute(f"SELECT * FROM {agent_state_table}")


def test_reader_cannot_create_in_agent_state(postgres: Postgres) -> None:
    with postgres.connect(TELEMETRY_READER) as conn:
        conn.execute("SET default_transaction_read_only = off")
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("CREATE TABLE agent_state.intrus (id int)")


# --- agent_state_writer ------------------------------------------------------------


def test_writer_can_create_and_write_in_agent_state(
    postgres: Postgres, agent_state_table: str
) -> None:
    with postgres.connect(AGENT_STATE_WRITER) as conn:
        conn.execute(f"INSERT INTO {agent_state_table} VALUES (2, 'suite')")
        conn.execute(f"UPDATE {agent_state_table} SET data = 'modifiée' WHERE id = 1")
        assert conn.execute(f"SELECT count(*) FROM {agent_state_table}").fetchone() == (2,)


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT * FROM telemetry.car",
        "INSERT INTO telemetry.car (car_id, label) VALUES (999, 'intrus')",
        "CREATE TABLE telemetry.intrus (id int)",
    ],
    ids=["select", "insert", "create"],
)
def test_writer_cannot_touch_telemetry(postgres: Postgres, statement: str) -> None:
    with postgres.connect(AGENT_STATE_WRITER) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute(statement)


# --- telemetry_owner ---------------------------------------------------------------


def test_owner_cannot_create_roles(postgres: Postgres) -> None:
    with postgres.connect(TELEMETRY_OWNER) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute("CREATE ROLE intrus")


def test_owner_cannot_read_agent_state(postgres: Postgres, agent_state_table: str) -> None:
    with postgres.connect(TELEMETRY_OWNER) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute(f"SELECT * FROM {agent_state_table}")

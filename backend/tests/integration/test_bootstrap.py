"""Amorçage : rôles, schémas, réglages par rôle, idempotence, mots de passe réappliqués."""

import psycopg
import pytest
from psycopg import errors

from race_telemetry_agent.db.bootstrap import (
    AGENT_STATE_SCHEMA,
    AGENT_STATE_WRITER,
    ROLES,
    TELEMETRY_OWNER,
    TELEMETRY_READER,
    TELEMETRY_SCHEMA,
    run_bootstrap,
)

from .conftest import PASSWORDS, READER_STATEMENT_TIMEOUT_MS, Postgres

pytestmark = pytest.mark.integration


def test_bootstrap_is_idempotent(postgres: Postgres) -> None:
    run_bootstrap(postgres.bootstrap_settings())
    run_bootstrap(postgres.bootstrap_settings())

    with postgres.connect_superuser() as conn:
        rows = conn.execute(
            "SELECT rolname, rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, rolbypassrls "
            "FROM pg_roles WHERE rolname = ANY(%s) ORDER BY rolname",
            (list(ROLES),),
        ).fetchall()
    assert [r[0] for r in rows] == sorted(ROLES)
    for _, can_login, *admin_flags in rows:
        assert can_login is True
        assert not any(admin_flags), "aucun rôle applicatif ne doit avoir de droit d'admin"


def test_schemas_have_expected_owners(postgres: Postgres) -> None:
    with postgres.connect_superuser() as conn:
        rows = conn.execute(
            "SELECT nspname, pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = ANY(%s)",
            ([TELEMETRY_SCHEMA, AGENT_STATE_SCHEMA],),
        ).fetchall()
    owners = {row[0]: row[1] for row in rows}
    assert owners == {TELEMETRY_SCHEMA: TELEMETRY_OWNER, AGENT_STATE_SCHEMA: AGENT_STATE_WRITER}


@pytest.mark.parametrize("role", ROLES)
def test_nobody_can_create_in_public(postgres: Postgres, role: str) -> None:
    with postgres.connect(role) as conn:
        conn.execute("SET default_transaction_read_only = off")
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute("CREATE TABLE public.intrus (id int)")


def test_reader_role_settings(postgres: Postgres) -> None:
    with postgres.connect(TELEMETRY_READER) as conn:
        assert conn.execute("SHOW default_transaction_read_only").fetchone() == ("on",)
        assert conn.execute("SHOW statement_timeout").fetchone() == (
            f"{READER_STATEMENT_TIMEOUT_MS}ms",
        )
        assert conn.execute("SHOW search_path").fetchone() == (TELEMETRY_SCHEMA,)


def test_writer_search_path(postgres: Postgres) -> None:
    with postgres.connect(AGENT_STATE_WRITER) as conn:
        assert conn.execute("SHOW search_path").fetchone() == (AGENT_STATE_SCHEMA,)


def test_password_is_reapplied_on_each_run(postgres: Postgres) -> None:
    new_password = "reader-new-pwd"
    try:
        run_bootstrap(postgres.bootstrap_settings(telemetry_reader_password=new_password))
        with postgres.connect(TELEMETRY_READER, new_password) as conn:
            assert conn.execute("SELECT current_user").fetchone() == (TELEMETRY_READER,)
        with pytest.raises(psycopg.OperationalError):
            postgres.connect(TELEMETRY_READER, PASSWORDS[TELEMETRY_READER])
    finally:
        run_bootstrap(postgres.bootstrap_settings())
    with postgres.connect(TELEMETRY_READER) as conn:
        assert conn.execute("SELECT 1").fetchone() == (1,)

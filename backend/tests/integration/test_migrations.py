"""Migrations : conformité à db/schema.py, aller-retour downgrade/upgrade, autogénération."""

import shutil
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from alembic.util import CommandError
from sqlalchemy import create_engine

from race_telemetry_agent.db import migrate
from race_telemetry_agent.db.bootstrap import (
    AGENT_STATE_SCHEMA,
    ROLES,
    TELEMETRY_OWNER,
    TELEMETRY_READER,
    TELEMETRY_SCHEMA,
)
from race_telemetry_agent.db.schema import SCHEMA, TABLE_NAMES, metadata

from .conftest import Postgres

# (table, nom court) des CHECK remplacés par la 0003
CHECKS_0003 = [
    ("circuit", "length_valid"),
    ("run", "track_temp_range"),
    ("run", "air_temp_range"),
    ("lap", "lap_time_valid"),
    ("tyre_sample", "pressure_valid"),
    ("tyre_sample", "slip_ratio_valid"),
]

pytestmark = pytest.mark.integration


def _include_name(name: str | None, type_: str, parent_names: object) -> bool:
    return name == SCHEMA if type_ == "schema" else True


def _telemetry_tables(postgres: Postgres) -> set[str]:
    with postgres.connect_superuser() as conn:
        rows = conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = %s AND tablename <> "
            "'alembic_version'",
            (TELEMETRY_SCHEMA,),
        ).fetchall()
    return {str(r[0]) for r in rows}


def test_migrated_database_matches_schema(postgres: Postgres) -> None:
    engine = create_engine(postgres.url(TELEMETRY_OWNER))
    try:
        with engine.connect() as conn:
            context = MigrationContext.configure(
                conn,
                opts={
                    "include_schemas": True,
                    "include_name": _include_name,
                    "version_table_schema": SCHEMA,
                    "compare_type": True,
                },
            )
            diff = compare_metadata(context, metadata)
    finally:
        engine.dispose()
    assert diff == []


def test_downgrade_base_keeps_roles_and_schemas_then_upgrade_restores(
    postgres: Postgres,
) -> None:
    config = migrate.make_config(postgres.url(TELEMETRY_OWNER))
    assert _telemetry_tables(postgres) == set(TABLE_NAMES)

    command.downgrade(config, "base")
    try:
        assert _telemetry_tables(postgres) == set()
        with postgres.connect_superuser() as conn:
            roles = conn.execute(
                "SELECT count(*) FROM pg_roles WHERE rolname = ANY(%s)", (list(ROLES),)
            ).fetchone()
            schemas = conn.execute(
                "SELECT count(*) FROM pg_namespace WHERE nspname = ANY(%s)",
                ([TELEMETRY_SCHEMA, AGENT_STATE_SCHEMA],),
            ).fetchone()
            default_acl = conn.execute("SELECT count(*) FROM pg_default_acl").fetchone()
        assert roles == (len(ROLES),)
        assert schemas == (2,)
        assert default_acl == (0,), "le downgrade retire aussi les DEFAULT PRIVILEGES"
    finally:
        command.upgrade(config, "head")

    assert _telemetry_tables(postgres) == set(TABLE_NAMES)
    with postgres.connect(TELEMETRY_READER) as conn:
        assert conn.execute("SELECT count(*) FROM telemetry.lap").fetchone() == (0,)


def _check_conditions(postgres: Postgres, names: list[str]) -> dict[str, str]:
    with postgres.connect_superuser() as conn:
        rows = conn.execute(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE contype = 'c' AND conname = ANY(%s)",
            (names,),
        ).fetchall()
    return {str(name): str(definition) for name, definition in rows}


def test_revision_0003_replaces_the_validity_bounds_and_downgrade_restores_them(
    postgres: Postgres,
) -> None:
    """0003 remplace six CHECK ; `downgrade 0002` remet exactement ceux de la 0002."""
    names = [f"ck_{c[0]}_{c[1]}" for c in CHECKS_0003]
    config = migrate.make_config(postgres.url(TELEMETRY_OWNER))
    after = _check_conditions(postgres, names)
    assert len(after) == len(names)

    command.downgrade(config, "0002")
    try:
        before = _check_conditions(postgres, names)
        assert len(before) == len(names)
        assert before != after
        assert "-40" in before["ck_run_track_temp_range"]
        assert "80" in before["ck_run_air_temp_range"]
        assert "Infinity" in before["ck_tyre_sample_slip_ratio_valid"]
    finally:
        command.upgrade(config, "head")

    assert _check_conditions(postgres, names) == after


METADATA_COLUMNS_0004 = [
    ("run", "run_date"),
    ("run", "track_temp_c"),
    ("run", "air_temp_c"),
    ("circuit", "direction"),
]


def _nullable(postgres: Postgres) -> dict[tuple[str, str], str]:
    with postgres.connect_superuser() as conn:
        rows = conn.execute(
            "SELECT table_name, column_name, is_nullable FROM information_schema.columns "
            "WHERE table_schema = 'telemetry'"
        ).fetchall()
    return {(str(t), str(c)): str(n) for t, c, n in rows}


def test_revision_0004_makes_metadata_optional_and_downgrade_restores_not_null(
    postgres: Postgres,
) -> None:
    """Inconnu = NULL : date, températures du run et sens du circuit deviennent facultatifs."""
    config = migrate.make_config(postgres.url(TELEMETRY_OWNER))
    assert all(_nullable(postgres)[key] == "YES" for key in METADATA_COLUMNS_0004)

    command.downgrade(config, "0003")
    try:
        assert all(_nullable(postgres)[key] == "NO" for key in METADATA_COLUMNS_0004)
    finally:
        command.upgrade(config, "head")

    assert all(_nullable(postgres)[key] == "YES" for key in METADATA_COLUMNS_0004)


def test_downgrade_0004_fails_without_changing_anything_when_a_value_is_unknown(
    postgres: Postgres,
) -> None:
    """Un inconnu n'est jamais remplacé par une valeur inventée : le retour arrière échoue."""
    config = migrate.make_config(postgres.url(TELEMETRY_OWNER))
    with postgres.connect(TELEMETRY_OWNER) as conn:
        conn.execute(
            "INSERT INTO telemetry.circuit (circuit_id, name, length_m, direction, "
            "sector1_end_m, sector2_end_m) VALUES (9001, 'inconnu', 1000, NULL, 300, 650)"
        )
    try:
        with pytest.raises(Exception, match="null"):
            command.downgrade(config, "0003")
        assert _nullable(postgres)[("circuit", "direction")] == "YES"
    finally:
        with postgres.connect(TELEMETRY_OWNER) as conn:
            conn.execute("DELETE FROM telemetry.circuit WHERE circuit_id = 9001")


def test_database_left_on_the_old_base_revision_fails_loudly(postgres: Postgres) -> None:
    """Une base restée en 0001 (ancien modèle) ne doit pas sembler à jour."""
    config = migrate.make_config(postgres.url(TELEMETRY_OWNER))
    set_version = "UPDATE telemetry.alembic_version SET version_num = %s"
    with postgres.connect_superuser() as conn:
        conn.execute(set_version, ("0001",))
    try:
        with pytest.raises(CommandError, match="0001"):
            command.upgrade(config, "head")
    finally:
        with postgres.connect_superuser() as conn:
            conn.execute(set_version, ("0004",))


def test_autogenerate_detects_no_drift(postgres: Postgres, tmp_path: Path) -> None:
    """`revision --autogenerate` sur une base à jour produit une révision vide."""
    scripts = tmp_path / "migrations"
    shutil.copytree(migrate.MIGRATIONS_DIR, scripts, ignore=shutil.ignore_patterns("__pycache__"))
    config = migrate.make_config(postgres.url(TELEMETRY_OWNER))
    config.set_main_option("script_location", str(scripts))

    assert (
        migrate.run(["revision", "-m", "aucun écart", "--autogenerate", "--rev-id", "0099"], config)
        == 0
    )

    generated = (scripts / "versions" / "0099_aucun_écart.py").read_text(encoding="utf-8")
    assert "down_revision: str | None = '0004'" in generated
    assert "op." not in generated, "aucune opération attendue : la base correspond au schéma"

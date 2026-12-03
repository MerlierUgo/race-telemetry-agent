"""Contraintes du schéma, vérifiées par PostgreSQL : un jeu valide minimal, puis une violation
par contrainte CHECK, `NaN` sur chaque colonne décimale, et les clés.

Tout se passe dans une transaction annulée : la base de test reste vide.
`test_every_check_constraint_has_a_violation` échoue si une contrainte n'a pas de cas.
"""

import math
from collections.abc import Iterator

import numpy as np
import psycopg
import pytest
from psycopg import errors
from sqlalchemy import CheckConstraint, Double, create_engine, text
from sqlalchemy.engine import make_url

from race_telemetry_agent.db.bootstrap import TELEMETRY_OWNER
from race_telemetry_agent.db.bounds import COLUMN_BOUNDS, Bound, ColumnBound
from race_telemetry_agent.db.schema import metadata

from .conftest import Postgres

pytestmark = pytest.mark.integration

Connection = psycopg.Connection[tuple[object, ...]]

# Une ligne valide par table, dans l'ordre des dépendances.
VALID_ROWS = (
    "INSERT INTO telemetry.team VALUES (1, 'Écurie Test')",
    "INSERT INTO telemetry.driver VALUES (1, 'Pilote Test')",
    "INSERT INTO telemetry.car VALUES (1, 1, 'Voiture Test')",
    "INSERT INTO telemetry.circuit VALUES (1, 'Circuit Test', 4000, 'clockwise', 1300, 2700)",
    "INSERT INTO telemetry.run VALUES (1, 1, 1, 1, 'type test', DATE '2025-03-01', 30, 20)",
    "INSERT INTO telemetry.lap VALUES (1, 1, 1, 'normal', 90.5, 160, 280)",
    "INSERT INTO telemetry.sample VALUES (1, 0, 0, 0, 0, 100)",
    "INSERT INTO telemetry.tyre_sample VALUES (1, 'FL', 0, 90, 1.9, 2.5, 0.02)",
    "INSERT INTO telemetry.lap_sector VALUES (1, 1, 30.1)",
    "INSERT INTO telemetry.tyre_lap VALUES (1, 'FL', 90, 80, 100, 1.9, 1.8, 2.0)",
    "INSERT INTO telemetry.dataset_info VALUES (1, 'synthetic', 10, now())",
)

# Nom de contrainte → (table, affectation qui la viole, et elle seule).
CHECK_VIOLATIONS = {
    "ck_team_name_not_blank": ("team", "name = '  '"),
    "ck_driver_alias_not_blank": ("driver", "alias = ''"),
    "ck_car_label_not_blank": ("car", "label = ' '"),
    "ck_circuit_name_not_blank": ("circuit", "name = ''"),
    "ck_circuit_length_valid": ("circuit", "length_m = 'Infinity'"),
    "ck_circuit_direction_valid": ("circuit", "direction = 'est'"),
    "ck_circuit_sector_bounds_ordered": ("circuit", "sector1_end_m = 3000"),
    "ck_run_tyre_type_not_blank": ("run", "tyre_type = ''"),
    "ck_run_track_temp_range": ("run", "track_temp_c = 105"),
    "ck_run_air_temp_range": ("run", "air_temp_c = -60"),
    "ck_lap_lap_number_positive": ("lap", "lap_number = 0"),
    "ck_lap_lap_status_valid": ("lap", "lap_status = 'pit'"),
    "ck_lap_lap_time_valid": ("lap", "lap_time_s = 0"),
    "ck_lap_avg_speed_valid": ("lap", "avg_speed_kph = -1"),
    "ck_lap_speeds_consistent": ("lap", "max_speed_kph = 100"),
    "ck_sample_sample_index_valid": (
        "tyre_sample_parent",  # voir `_update` : la ligne enfant est retirée d'abord
        "sample_index = -1",
    ),
    "ck_sample_t_lap_valid": ("sample", "t_lap_s = -0.1"),
    "ck_sample_t_run_valid": ("sample", "t_lap_s = 5"),
    "ck_sample_distance_valid": ("sample", "distance_m = -1"),
    "ck_sample_speed_valid": ("sample", "speed_kph = -1"),
    "ck_tyre_sample_position_valid": ("tyre_sample", "position = 'XX'"),
    "ck_tyre_sample_temp_range": ("tyre_sample", "temp_c = 400"),
    "ck_tyre_sample_pressure_valid": ("tyre_sample", "pressure_bar = 0"),
    "ck_tyre_sample_slip_angle_range": ("tyre_sample", "slip_angle_deg = 200"),
    "ck_tyre_sample_slip_ratio_valid": ("tyre_sample", "slip_ratio = '-Infinity'"),
    "ck_lap_sector_sector_valid": ("lap_sector", "sector = 4"),
    "ck_lap_sector_sector_time_valid": ("lap_sector", "sector_time_s = 0"),
    "ck_tyre_lap_position_valid": ("tyre_lap", "position = 'XX'"),
    "ck_tyre_lap_temp_stats_ordered": ("tyre_lap", "temp_avg_c = 120"),
    "ck_tyre_lap_pressure_stats_ordered": ("tyre_lap", "pressure_avg_bar = NULL"),
    "ck_tyre_lap_pressure_positive": ("tyre_lap", "pressure_min_bar = -1"),
    "ck_dataset_info_single_row": ("dataset_info", "id = 2"),
    "ck_dataset_info_source_valid": ("dataset_info", "source = 'autre'"),
    "ck_dataset_info_sample_rate_positive": ("dataset_info", "sample_rate_hz = 0"),
}

DOUBLE_COLUMNS = [
    (table.name, column.name)
    for table in metadata.sorted_tables
    for column in table.columns
    if isinstance(column.type, Double)
]


@pytest.fixture
def conn(postgres: Postgres) -> Iterator[Connection]:
    """Connexion propriétaire avec le jeu valide, dans une transaction toujours annulée."""
    with (
        postgres.connect(TELEMETRY_OWNER) as connection,
        connection.transaction(force_rollback=True),
    ):
        for statement in VALID_ROWS:
            connection.execute(statement)
        yield connection


def _update(conn: Connection, table: str, assignment: str) -> None:
    if table == "tyre_sample_parent":
        conn.execute("DELETE FROM telemetry.tyre_sample")
        table = "sample"
    conn.execute(f"UPDATE telemetry.{table} SET {assignment}")


def test_every_check_constraint_has_a_violation() -> None:
    declared = {
        str(constraint.name)
        for table in metadata.sorted_tables
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }
    assert declared == set(CHECK_VIOLATIONS)


def _check_definitions(connection: Connection) -> dict[str, str]:
    rows = connection.execute(
        "SELECT conname, pg_get_constraintdef(c.oid) FROM pg_constraint c "
        "JOIN pg_namespace n ON n.oid = c.connamespace "
        "WHERE n.nspname = 'telemetry' AND c.contype = 'c'"
    ).fetchall()
    return {str(name): str(definition) for name, definition in rows}


def test_migrated_check_conditions_match_schema(postgres: Postgres) -> None:
    """`compare_metadata` ignore les CHECK : on compare les conditions de la base migrée à
    celles d'une base créée directement depuis db/schema.py."""
    reference = "schema_reference"
    url = make_url(postgres.superuser_url).set(database=reference)
    with postgres.connect_superuser() as admin:
        admin.execute(f"CREATE DATABASE {reference}")
    try:
        engine = create_engine(url)
        try:
            with engine.begin() as connection:
                connection.execute(text("CREATE SCHEMA telemetry"))
                metadata.create_all(connection)
        finally:
            engine.dispose()
        libpq = url.set(drivername="postgresql").render_as_string(hide_password=False)
        with psycopg.connect(libpq) as connection:
            expected = _check_definitions(connection)
    finally:
        with postgres.connect_superuser() as admin:
            admin.execute(f"DROP DATABASE {reference}")
    with postgres.connect_superuser() as connection:
        migrated = _check_definitions(connection)
    assert set(expected) == set(CHECK_VIOLATIONS)
    assert migrated == expected


def test_valid_rows_are_accepted_in_every_table(conn: Connection) -> None:
    for table in metadata.sorted_tables:
        assert conn.execute(f"SELECT count(*) FROM telemetry.{table.name}").fetchone() == (1,)


@pytest.mark.parametrize("name", CHECK_VIOLATIONS)
def test_check_constraint_rejects_invalid_value(conn: Connection, name: str) -> None:
    with pytest.raises(errors.CheckViolation) as raised, conn.transaction():
        _update(conn, *CHECK_VIOLATIONS[name])
    assert raised.value.diag.constraint_name == name


@pytest.mark.parametrize(("table", "column"), DOUBLE_COLUMNS, ids=lambda value: str(value))
def test_nan_is_rejected_in_every_decimal_column(conn: Connection, table: str, column: str) -> None:
    with pytest.raises(errors.CheckViolation), conn.transaction():
        _update(conn, table, f"{column} = 'NaN'")


def test_missing_tyre_measurements_are_accepted(conn: Connection) -> None:
    conn.execute(
        "UPDATE telemetry.tyre_sample SET temp_c = NULL, pressure_bar = NULL, "
        "slip_angle_deg = NULL, slip_ratio = NULL"
    )
    conn.execute(
        "UPDATE telemetry.tyre_lap SET temp_avg_c = NULL, temp_min_c = NULL, temp_max_c = NULL, "
        "pressure_avg_bar = NULL, pressure_min_bar = NULL, pressure_max_bar = NULL"
    )


@pytest.mark.parametrize(
    ("statement", "error"),
    [
        (
            "INSERT INTO telemetry.car VALUES (2, 99, 'Autre')",
            errors.ForeignKeyViolation,
        ),
        (
            "INSERT INTO telemetry.run VALUES (2, 1, 1, 99, 't', DATE '2025-03-01', 30, 20)",
            errors.ForeignKeyViolation,
        ),
        (
            "INSERT INTO telemetry.tyre_sample (lap_id, position, sample_index) "
            "VALUES (1, 'FL', 7)",  # instant absent de `sample`
            errors.ForeignKeyViolation,
        ),
        (
            "INSERT INTO telemetry.lap VALUES (2, 1, 1, 'normal', 90, 160, 280)",
            errors.UniqueViolation,
        ),
        ("INSERT INTO telemetry.driver VALUES (2, 'Pilote Test')", errors.UniqueViolation),
        (
            "INSERT INTO telemetry.sample VALUES (1, 0, 1, 1, 1, 100)",
            errors.UniqueViolation,
        ),
        (
            "INSERT INTO telemetry.dataset_info VALUES (1, 'real', 10, now())",
            errors.UniqueViolation,
        ),
        ("UPDATE telemetry.sample SET speed_kph = NULL", errors.NotNullViolation),
        ("UPDATE telemetry.lap SET lap_time_s = NULL", errors.NotNullViolation),
    ],
    ids=[
        "écurie inconnue",
        "pilote inconnu",
        "instant inconnu",
        "numéro de tour en double",
        "alias en double",
        "instant en double",
        "deuxième nature de données",
        "vitesse absente",
        "temps au tour absent",
    ],
)
def test_keys_and_required_values_are_enforced(
    conn: Connection, statement: str, error: type[Exception]
) -> None:
    with pytest.raises(error), conn.transaction():
        conn.execute(statement)


def _probes(bound: Bound) -> list[tuple[str, float]]:
    values = [("NaN", math.nan), ("Infinity", math.inf), ("-Infinity", -math.inf)]
    for limit in (bound.low, bound.high):
        if limit is not None:
            values += [(repr(limit + d), limit + d) for d in (-1e-6, 0.0, 1e-6)]
    if bound.low is None and bound.high is None:
        values.append(("0.0", 0.0))
    return values


@pytest.mark.parametrize("entry", COLUMN_BOUNDS, ids=lambda e: f"{e.table}.{e.column}")
def test_pipeline_bounds_match_the_checks_of_the_migrated_database(
    conn: Connection, entry: ColumnBound
) -> None:
    """Pour chaque borne partagée, le pipeline et la base migrée acceptent et refusent les
    mêmes valeurs (`NaN`, infinis et valeurs aux limites compris)."""
    name = f"ck_{entry.table}_{entry.constraint}"
    for literal, value in _probes(entry.bound):
        accepted = bool(entry.bound.contains(np.array([value]))[0])
        try:
            with conn.transaction():
                _update(conn, entry.table, f"{entry.column} = '{literal}'")
        except errors.CheckViolation as violation:
            # Une autre contrainte (relation entre colonnes) peut refuser une valeur valide.
            rejected_by_bound = violation.diag.constraint_name == name
        else:
            rejected_by_bound = False
        assert rejected_by_bound is (not accepted), (entry.table, entry.column, literal)

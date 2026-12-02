"""Schéma de base telemetry : modèle par run et échantillons, droits de telemetry_reader.

Révision : 0002
Précédente :
Créée le : 2026-12-01

Migration de base : elle remplace la 0001 (modèle par sessions et relais), jamais déployée.
Son identifiant diffère volontairement : sur une base restée en 0001, Alembic échoue avec
« Can't locate revision » au lieu de ne rien faire. Il faut alors recréer le volume de
développement (voir ADR 0004).

Écrite explicitement (pas d'import de db/schema.py : une migration est figée, le module de
schéma évoluera). Le test `test_migrated_database_matches_schema` vérifie que la base migrée
correspond à db/schema.py.

Exécutée en tant que telemetry_owner : rôles et schémas sont créés par l'amorçage, et
`downgrade` n'y touche pas.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "telemetry"
READER = "telemetry_reader"
OWNER = "telemetry_owner"
# Ordre des dépendances (clés étrangères).
TABLES = (
    "team",
    "driver",
    "car",
    "circuit",
    "run",
    "lap",
    "sample",
    "tyre_sample",
    "lap_sector",
    "tyre_lap",
    "dataset_info",
)


def _id(name: str, type_: type[sa.types.TypeEngine[int]] = sa.Integer) -> sa.Column[int]:
    return sa.Column(name, type_(), autoincrement=False, nullable=False)


def _text(name: str) -> sa.Column[str]:
    return sa.Column(name, sa.Text(), nullable=False)


def _double(name: str, nullable: bool = False) -> sa.Column[float]:
    return sa.Column(name, sa.Double(), nullable=nullable)


def _check(table: str, name: str, condition: str) -> sa.CheckConstraint:
    # op.f : nom définitif. Sans lui, la convention de db/schema.py (appliquée par Alembic)
    # le préfixerait une seconde fois.
    return sa.CheckConstraint(condition, name=op.f(f"ck_{table}_{name}"))


def _foreign_key(table: str, columns: list[str], target: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        columns,
        [f"{SCHEMA}.{target}.{column}" for column in columns],
        name=f"fk_{table}_{'_'.join(columns)}_{target}",
    )


def _primary_key(table: str, *columns: str) -> sa.PrimaryKeyConstraint:
    return sa.PrimaryKeyConstraint(*columns, name=f"pk_{table}")


def _index(table: str, column: str) -> None:
    op.create_index(f"ix_{table}_{column}", table, [column], schema=SCHEMA)


def upgrade() -> None:
    op.create_table(
        "team",
        _id("team_id"),
        _text("name"),
        _check("team", "name_not_blank", "btrim(name) <> ''"),
        _primary_key("team", "team_id"),
        sa.UniqueConstraint("name", name="uq_team_name"),
        schema=SCHEMA,
    )
    op.create_table(
        "driver",
        _id("driver_id"),
        _text("alias"),
        _check("driver", "alias_not_blank", "btrim(alias) <> ''"),
        _primary_key("driver", "driver_id"),
        sa.UniqueConstraint("alias", name="uq_driver_alias"),
        schema=SCHEMA,
    )
    op.create_table(
        "car",
        _id("car_id"),
        sa.Column("team_id", sa.Integer(), nullable=False),
        _text("label"),
        _check("car", "label_not_blank", "btrim(label) <> ''"),
        _foreign_key("car", ["team_id"], "team"),
        _primary_key("car", "car_id"),
        sa.UniqueConstraint("label", name="uq_car_label"),
        schema=SCHEMA,
    )
    _index("car", "team_id")
    op.create_table(
        "circuit",
        _id("circuit_id"),
        _text("name"),
        _double("length_m"),
        _text("direction"),
        _double("sector1_end_m"),
        _double("sector2_end_m"),
        _check("circuit", "name_not_blank", "btrim(name) <> ''"),
        _check("circuit", "length_valid", "length_m > 0 AND length_m < 'Infinity'"),
        _check("circuit", "direction_valid", "direction IN ('clockwise', 'counterclockwise')"),
        _check(
            "circuit",
            "sector_bounds_ordered",
            "sector1_end_m > 0 AND sector2_end_m > sector1_end_m AND sector2_end_m < length_m",
        ),
        _primary_key("circuit", "circuit_id"),
        sa.UniqueConstraint("name", name="uq_circuit_name"),
        schema=SCHEMA,
    )
    op.create_table(
        "run",
        _id("run_id"),
        sa.Column("circuit_id", sa.Integer(), nullable=False),
        sa.Column("car_id", sa.Integer(), nullable=False),
        sa.Column("driver_id", sa.Integer(), nullable=False),
        _text("tyre_type"),
        sa.Column("run_date", sa.Date(), nullable=False),
        _double("track_temp_c"),
        _double("air_temp_c"),
        _check("run", "tyre_type_not_blank", "btrim(tyre_type) <> ''"),
        _check("run", "track_temp_range", "track_temp_c BETWEEN -40 AND 80"),
        _check("run", "air_temp_range", "air_temp_c BETWEEN -40 AND 80"),
        _foreign_key("run", ["circuit_id"], "circuit"),
        _foreign_key("run", ["car_id"], "car"),
        _foreign_key("run", ["driver_id"], "driver"),
        _primary_key("run", "run_id"),
        schema=SCHEMA,
    )
    for column in ("circuit_id", "car_id", "driver_id"):
        _index("run", column)
    op.create_table(
        "lap",
        _id("lap_id"),
        sa.Column("run_id", sa.Integer(), nullable=False),
        sa.Column("lap_number", sa.SmallInteger(), nullable=False),
        _text("lap_status"),
        _double("lap_time_s"),
        _double("avg_speed_kph"),
        _double("max_speed_kph"),
        _check("lap", "lap_number_positive", "lap_number >= 1"),
        _check(
            "lap", "lap_status_valid", "lap_status IN ('outlap', 'inlap', 'incident', 'normal')"
        ),
        _check("lap", "lap_time_valid", "lap_time_s > 0 AND lap_time_s < 'Infinity'"),
        _check("lap", "avg_speed_valid", "avg_speed_kph >= 0 AND avg_speed_kph < 'Infinity'"),
        _check(
            "lap",
            "speeds_consistent",
            "max_speed_kph >= avg_speed_kph AND max_speed_kph < 'Infinity'",
        ),
        _foreign_key("lap", ["run_id"], "run"),
        _primary_key("lap", "lap_id"),
        sa.UniqueConstraint("run_id", "lap_number", name="uq_lap_run_id_lap_number"),
        schema=SCHEMA,
    )
    op.create_table(
        "sample",
        sa.Column("lap_id", sa.Integer(), nullable=False),
        _id("sample_index"),
        _double("t_lap_s"),
        _double("t_run_s"),
        _double("distance_m"),
        _double("speed_kph"),
        _check("sample", "sample_index_valid", "sample_index >= 0"),
        _check("sample", "t_lap_valid", "t_lap_s >= 0 AND t_lap_s < 'Infinity'"),
        _check("sample", "t_run_valid", "t_run_s >= t_lap_s AND t_run_s < 'Infinity'"),
        _check("sample", "distance_valid", "distance_m >= 0 AND distance_m < 'Infinity'"),
        _check("sample", "speed_valid", "speed_kph >= 0 AND speed_kph < 'Infinity'"),
        _foreign_key("sample", ["lap_id"], "lap"),
        _primary_key("sample", "lap_id", "sample_index"),
        schema=SCHEMA,
    )
    op.create_table(
        "tyre_sample",
        _id("lap_id"),
        _text("position"),
        _id("sample_index"),
        _double("temp_c", nullable=True),
        _double("pressure_bar", nullable=True),
        _double("slip_angle_deg", nullable=True),
        _double("slip_ratio", nullable=True),
        _check("tyre_sample", "position_valid", "position IN ('FL', 'FR', 'RL', 'RR')"),
        _check("tyre_sample", "temp_range", "temp_c BETWEEN -40 AND 250"),
        _check("tyre_sample", "pressure_valid", "pressure_bar > 0 AND pressure_bar < 'Infinity'"),
        _check("tyre_sample", "slip_angle_range", "slip_angle_deg BETWEEN -180 AND 180"),
        _check(
            "tyre_sample",
            "slip_ratio_valid",
            "slip_ratio > '-Infinity' AND slip_ratio < 'Infinity'",
        ),
        _foreign_key("tyre_sample", ["lap_id", "sample_index"], "sample"),
        _primary_key("tyre_sample", "lap_id", "position", "sample_index"),
        schema=SCHEMA,
    )
    op.create_table(
        "lap_sector",
        sa.Column("lap_id", sa.Integer(), nullable=False),
        _id("sector", sa.SmallInteger),
        _double("sector_time_s"),
        _check("lap_sector", "sector_valid", "sector BETWEEN 1 AND 3"),
        _check(
            "lap_sector",
            "sector_time_valid",
            "sector_time_s > 0 AND sector_time_s < 'Infinity'",
        ),
        _foreign_key("lap_sector", ["lap_id"], "lap"),
        _primary_key("lap_sector", "lap_id", "sector"),
        schema=SCHEMA,
    )
    op.create_table(
        "tyre_lap",
        sa.Column("lap_id", sa.Integer(), nullable=False),
        _text("position"),
        _double("temp_avg_c", nullable=True),
        _double("temp_min_c", nullable=True),
        _double("temp_max_c", nullable=True),
        _double("pressure_avg_bar", nullable=True),
        _double("pressure_min_bar", nullable=True),
        _double("pressure_max_bar", nullable=True),
        _check("tyre_lap", "position_valid", "position IN ('FL', 'FR', 'RL', 'RR')"),
        _check(
            "tyre_lap",
            "temp_stats_ordered",
            "num_nulls(temp_min_c, temp_avg_c, temp_max_c) IN (0, 3) "
            "AND temp_min_c <= temp_avg_c AND temp_avg_c <= temp_max_c "
            "AND temp_min_c > '-Infinity' AND temp_max_c < 'Infinity'",
        ),
        _check(
            "tyre_lap",
            "pressure_stats_ordered",
            "num_nulls(pressure_min_bar, pressure_avg_bar, pressure_max_bar) IN (0, 3) "
            "AND pressure_min_bar <= pressure_avg_bar AND pressure_avg_bar <= pressure_max_bar "
            "AND pressure_min_bar > '-Infinity' AND pressure_max_bar < 'Infinity'",
        ),
        _check("tyre_lap", "pressure_positive", "pressure_min_bar > 0"),
        _foreign_key("tyre_lap", ["lap_id"], "lap"),
        _primary_key("tyre_lap", "lap_id", "position"),
        schema=SCHEMA,
    )
    op.create_table(
        "dataset_info",
        _id("id", sa.SmallInteger),
        _text("source"),
        sa.Column("sample_rate_hz", sa.Integer(), nullable=False),
        sa.Column("ingested_at", sa.DateTime(timezone=True), nullable=False),
        _check("dataset_info", "single_row", "id = 1"),
        _check("dataset_info", "source_valid", "source IN ('synthetic', 'real')"),
        _check("dataset_info", "sample_rate_positive", "sample_rate_hz > 0"),
        _primary_key("dataset_info", "id"),
        schema=SCHEMA,
    )

    # --- Droits du lecteur ----------------------------------------------------------
    op.execute(f"GRANT USAGE ON SCHEMA {SCHEMA} TO {READER}")
    op.execute(f"GRANT SELECT ON {', '.join(f'{SCHEMA}.{t}' for t in TABLES)} TO {READER}")
    # Tables créées plus tard par telemetry_owner (migrations futures) : lisibles d'office.
    op.execute(
        f"ALTER DEFAULT PRIVILEGES FOR ROLE {OWNER} IN SCHEMA {SCHEMA} "
        f"GRANT SELECT ON TABLES TO {READER}"
    )


def downgrade() -> None:
    op.execute(
        f"ALTER DEFAULT PRIVILEGES FOR ROLE {OWNER} IN SCHEMA {SCHEMA} "
        f"REVOKE SELECT ON TABLES FROM {READER}"
    )
    for table in reversed(TABLES):
        op.drop_table(table, schema=SCHEMA)
    op.execute(f"REVOKE USAGE ON SCHEMA {SCHEMA} FROM {READER}")

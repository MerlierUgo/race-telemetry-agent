"""Schéma initial telemetry : 7 tables, droits de telemetry_reader.

Révision : 0001
Précédente :
Créée le : 2026-11-27

Écrite explicitement (pas d'import de db/schema.py : une migration est figée, le module
de schéma évoluera). Le test `test_migrated_database_matches_schema` vérifie que la base
migrée correspond exactement à db/schema.py.

Exécutée en tant que telemetry_owner : rôles et schémas sont créés par l'amorçage, et
`downgrade` n'y touche pas.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "telemetry"
READER = "telemetry_reader"
OWNER = "telemetry_owner"
TABLES = ("circuit", "car", "session", "stint", "lap", "lap_sector", "tyre_lap")


def upgrade() -> None:
    op.create_table(
        "circuit",
        sa.Column("circuit_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("length_m", sa.Double(), nullable=False),
        sa.Column("turns", sa.SmallInteger(), nullable=False),
        sa.Column("direction", sa.Text(), nullable=False),
        sa.CheckConstraint("length_m > 0", name="ck_circuit_length_positive"),
        sa.CheckConstraint("turns > 0", name="ck_circuit_turns_positive"),
        sa.CheckConstraint(
            "direction IN ('clockwise', 'counterclockwise')", name="ck_circuit_direction_valid"
        ),
        sa.PrimaryKeyConstraint("circuit_id", name="pk_circuit"),
        sa.UniqueConstraint("name", name="uq_circuit_name"),
        schema=SCHEMA,
    )
    op.create_table(
        "car",
        sa.Column("car_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("car_id", name="pk_car"),
        sa.UniqueConstraint("label", name="uq_car_label"),
        schema=SCHEMA,
    )
    op.create_table(
        "session",
        sa.Column("session_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("circuit_id", sa.Integer(), nullable=False),
        sa.Column("car_id", sa.Integer(), nullable=False),
        sa.Column("session_type", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "session_type IN ('practice', 'qualifying', 'race')",
            name="ck_session_session_type_valid",
        ),
        sa.ForeignKeyConstraint(
            ["circuit_id"],
            [f"{SCHEMA}.circuit.circuit_id"],
            name="fk_session_circuit_id_circuit",
        ),
        sa.ForeignKeyConstraint(["car_id"], [f"{SCHEMA}.car.car_id"], name="fk_session_car_id_car"),
        sa.PrimaryKeyConstraint("session_id", name="pk_session"),
        schema=SCHEMA,
    )
    op.create_index("ix_session_circuit_id", "session", ["circuit_id"], schema=SCHEMA)
    op.create_index("ix_session_car_id", "session", ["car_id"], schema=SCHEMA)
    op.create_table(
        "stint",
        sa.Column("stint_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("session_id", sa.Integer(), nullable=False),
        sa.Column("stint_number", sa.SmallInteger(), nullable=False),
        sa.Column("compound", sa.Text(), nullable=False),
        sa.CheckConstraint("stint_number >= 1", name="ck_stint_stint_number_positive"),
        sa.CheckConstraint(
            "compound IN ('soft', 'medium', 'hard')", name="ck_stint_compound_valid"
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            [f"{SCHEMA}.session.session_id"],
            name="fk_stint_session_id_session",
        ),
        sa.PrimaryKeyConstraint("stint_id", name="pk_stint"),
        sa.UniqueConstraint("session_id", "stint_number", name="uq_stint_session_id_stint_number"),
        # Cible de la clé étrangère composite de lap.
        sa.UniqueConstraint("stint_id", "session_id", name="uq_stint_stint_id_session_id"),
        schema=SCHEMA,
    )
    op.create_table(
        "lap",
        sa.Column("lap_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("session_id", sa.Integer(), nullable=False),
        sa.Column("stint_id", sa.Integer(), nullable=False),
        sa.Column("lap_number", sa.SmallInteger(), nullable=False),
        sa.Column("lap_time_s", sa.Double(), nullable=False),
        sa.Column("track_temp_c", sa.Double(), nullable=False),
        sa.Column("air_temp_c", sa.Double(), nullable=False),
        sa.Column("max_speed_kph", sa.Double(), nullable=False),
        sa.Column("avg_speed_kph", sa.Double(), nullable=False),
        sa.Column("is_pit_lap", sa.Boolean(), nullable=False),
        sa.CheckConstraint("lap_number >= 1", name="ck_lap_lap_number_positive"),
        sa.CheckConstraint("lap_time_s > 0", name="ck_lap_lap_time_positive"),
        sa.CheckConstraint("max_speed_kph >= avg_speed_kph", name="ck_lap_speeds_consistent"),
        sa.CheckConstraint("avg_speed_kph > 0", name="ck_lap_avg_speed_positive"),
        sa.ForeignKeyConstraint(
            ["stint_id", "session_id"],
            [f"{SCHEMA}.stint.stint_id", f"{SCHEMA}.stint.session_id"],
            name="fk_lap_stint_id_session_id_stint",
        ),
        sa.PrimaryKeyConstraint("lap_id", name="pk_lap"),
        sa.UniqueConstraint("session_id", "lap_number", name="uq_lap_session_id_lap_number"),
        schema=SCHEMA,
    )
    op.create_index("ix_lap_stint_id", "lap", ["stint_id"], schema=SCHEMA)
    op.create_table(
        "lap_sector",
        sa.Column("lap_id", sa.Integer(), nullable=False),
        sa.Column("sector", sa.SmallInteger(), nullable=False),
        sa.Column("sector_time_s", sa.Double(), nullable=False),
        sa.CheckConstraint("sector BETWEEN 1 AND 3", name="ck_lap_sector_sector_valid"),
        sa.CheckConstraint("sector_time_s > 0", name="ck_lap_sector_sector_time_positive"),
        sa.ForeignKeyConstraint(
            ["lap_id"], [f"{SCHEMA}.lap.lap_id"], name="fk_lap_sector_lap_id_lap"
        ),
        sa.PrimaryKeyConstraint("lap_id", "sector", name="pk_lap_sector"),
        schema=SCHEMA,
    )
    op.create_table(
        "tyre_lap",
        sa.Column("lap_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Text(), nullable=False),
        sa.Column("temp_c", sa.Double(), nullable=False),
        sa.Column("pressure_bar", sa.Double(), nullable=False),
        sa.CheckConstraint(
            "position IN ('FL', 'FR', 'RL', 'RR')", name="ck_tyre_lap_position_valid"
        ),
        sa.CheckConstraint("pressure_bar > 0", name="ck_tyre_lap_pressure_positive"),
        sa.ForeignKeyConstraint(
            ["lap_id"], [f"{SCHEMA}.lap.lap_id"], name="fk_tyre_lap_lap_id_lap"
        ),
        sa.PrimaryKeyConstraint("lap_id", "position", name="pk_tyre_lap"),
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

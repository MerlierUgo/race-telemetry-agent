"""Schéma canonique `telemetry` : source de vérité unique des 7 tables (SQLAlchemy Core).

Utilisé par :
- la migration 0001 (écrite explicitement, mais vérifiée contre ce module par un test
  `compare_metadata`) et l'autogénération des révisions suivantes ;
- les outils de l'agent (étape 3), qui construiront leurs requêtes paramétrées à partir de
  ces objets `Table`.

Conventions : colonnes en anglais et en snake_case, unité en suffixe (`_c`, `_bar`, `_s`,
`_kph`, `_m`). Identifiants entiers fournis par le générateur ou l'adaptateur (pas de SERIAL
ni d'IDENTITY) : ils sont stables d'une ingestion à l'autre, ce qui permet à la vérité
terrain des anomalies de référencer des `lap_id`.
"""

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Double,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    MetaData,
    SmallInteger,
    Table,
    Text,
    UniqueConstraint,
)

SCHEMA = "telemetry"

# Noms de contraintes déterministes : identiques entre la migration et ce module, donc
# comparables par Alembic et stables pour les migrations futures.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

metadata = MetaData(schema=SCHEMA, naming_convention=NAMING_CONVENTION)

COMPOUNDS = ("soft", "medium", "hard")
SESSION_TYPES = ("practice", "qualifying", "race")
DIRECTIONS = ("clockwise", "counterclockwise")
TYRE_POSITIONS = ("FL", "FR", "RL", "RR")


def _in(column: str, values: tuple[str, ...]) -> str:
    """Expression SQL `column IN ('a', 'b')` pour une contrainte CHECK (valeurs constantes)."""
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


circuit = Table(
    "circuit",
    metadata,
    Column("circuit_id", Integer, primary_key=True, autoincrement=False),
    Column("name", Text, nullable=False, unique=True),
    Column("length_m", Double, nullable=False),
    Column("turns", SmallInteger, nullable=False),
    Column("direction", Text, nullable=False),
    CheckConstraint("length_m > 0", name="length_positive"),
    CheckConstraint("turns > 0", name="turns_positive"),
    CheckConstraint(_in("direction", DIRECTIONS), name="direction_valid"),
)

car = Table(
    "car",
    metadata,
    Column("car_id", Integer, primary_key=True, autoincrement=False),
    Column("label", Text, nullable=False, unique=True),
)

# Une session = le roulage d'une voiture sur un circuit (essais, qualification, course).
session = Table(
    "session",
    metadata,
    Column("session_id", Integer, primary_key=True, autoincrement=False),
    Column("circuit_id", Integer, ForeignKey("circuit.circuit_id"), nullable=False, index=True),
    Column("car_id", Integer, ForeignKey("car.car_id"), nullable=False, index=True),
    Column("session_type", Text, nullable=False),
    Column("started_at", DateTime(timezone=True), nullable=False),
    CheckConstraint(_in("session_type", SESSION_TYPES), name="session_type_valid"),
)

# Relais : suite de tours sur un même train de pneus.
stint = Table(
    "stint",
    metadata,
    Column("stint_id", Integer, primary_key=True, autoincrement=False),
    Column("session_id", Integer, ForeignKey("session.session_id"), nullable=False),
    Column("stint_number", SmallInteger, nullable=False),
    Column("compound", Text, nullable=False),
    UniqueConstraint("session_id", "stint_number"),
    # Cible de la clé étrangère composite de `lap` : garantit qu'un tour et son relais
    # appartiennent à la même session.
    UniqueConstraint("stint_id", "session_id"),
    CheckConstraint("stint_number >= 1", name="stint_number_positive"),
    CheckConstraint(_in("compound", COMPOUNDS), name="compound_valid"),
)

lap = Table(
    "lap",
    metadata,
    Column("lap_id", Integer, primary_key=True, autoincrement=False),
    Column("session_id", Integer, nullable=False),
    Column("stint_id", Integer, nullable=False, index=True),
    # Numéroté par session (1..N), sans remise à zéro d'un relais à l'autre.
    Column("lap_number", SmallInteger, nullable=False),
    Column("lap_time_s", Double, nullable=False),
    Column("track_temp_c", Double, nullable=False),
    Column("air_temp_c", Double, nullable=False),
    Column("max_speed_kph", Double, nullable=False),
    Column("avg_speed_kph", Double, nullable=False),
    Column("is_pit_lap", Boolean, nullable=False),
    ForeignKeyConstraint(["stint_id", "session_id"], ["stint.stint_id", "stint.session_id"]),
    UniqueConstraint("session_id", "lap_number"),
    CheckConstraint("lap_number >= 1", name="lap_number_positive"),
    CheckConstraint("lap_time_s > 0", name="lap_time_positive"),
    CheckConstraint("max_speed_kph >= avg_speed_kph", name="speeds_consistent"),
    CheckConstraint("avg_speed_kph > 0", name="avg_speed_positive"),
)

lap_sector = Table(
    "lap_sector",
    metadata,
    Column("lap_id", Integer, ForeignKey("lap.lap_id"), primary_key=True),
    Column("sector", SmallInteger, primary_key=True),
    Column("sector_time_s", Double, nullable=False),
    CheckConstraint("sector BETWEEN 1 AND 3", name="sector_valid"),
    CheckConstraint("sector_time_s > 0", name="sector_time_positive"),
)

# Format long : une ligne par pneu et par tour.
tyre_lap = Table(
    "tyre_lap",
    metadata,
    Column("lap_id", Integer, ForeignKey("lap.lap_id"), primary_key=True),
    Column("position", Text, primary_key=True),
    Column("temp_c", Double, nullable=False),
    Column("pressure_bar", Double, nullable=False),
    CheckConstraint(_in("position", TYRE_POSITIONS), name="position_valid"),
    CheckConstraint("pressure_bar > 0", name="pressure_positive"),
)

TABLE_NAMES: tuple[str, ...] = tuple(metadata.tables[k].name for k in metadata.tables)

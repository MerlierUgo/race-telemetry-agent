"""Schéma canonique `telemetry` : source de vérité unique des tables (SQLAlchemy Core).

Utilisé par :
- la migration de base 0002 (écrite explicitement, mais vérifiée contre ce module par un test
  `compare_metadata`) et l'autogénération des révisions suivantes ;
- l'ingestion, et les requêtes paramétrées de l'agent (étape 3), construites à partir de ces
  objets `Table`.

Choix expliqués dans l'ADR 0004. Conventions : colonnes en anglais et en snake_case, unité en
suffixe (`_c`, `_bar`, `_s`, `_kph`, `_m`, `_deg`, `_hz`). Identifiants entiers fournis par la
source (pas de SERIAL ni d'IDENTITY) : ils sont stables d'une ingestion à l'autre.

Nombres : PostgreSQL accepte `NaN` et le considère plus grand que tout, donc `x > 0` le laisse
passer. Chaque colonne décimale est bornée des deux côtés (au besoin par `< 'Infinity'`) pour
que `NaN` soit refusé : une mesure absente est `NULL`.
"""

from sqlalchemy import (
    CheckConstraint,
    Column,
    Date,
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

DIRECTIONS = ("clockwise", "counterclockwise")
LAP_STATUSES = ("outlap", "inlap", "incident", "normal")
TYRE_POSITIONS = ("FL", "FR", "RL", "RR")
DATA_SOURCES = ("synthetic", "real")


def _in(column: str, values: tuple[str, ...]) -> str:
    """Expression SQL `column IN ('a', 'b')` pour une contrainte CHECK (valeurs constantes)."""
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _not_blank(column: str) -> str:
    return f"btrim({column}) <> ''"


def _finite_positive(column: str) -> str:
    return f"{column} > 0 AND {column} < 'Infinity'"


def _finite_non_negative(column: str) -> str:
    return f"{column} >= 0 AND {column} < 'Infinity'"


def _ordered_stats(prefix: str, unit: str) -> str:
    """Les trois agrégats sont tous absents, ou tous présents, ordonnés et finis."""
    low, mean, high = (f"{prefix}_{stat}_{unit}" for stat in ("min", "avg", "max"))
    return (
        f"num_nulls({low}, {mean}, {high}) IN (0, 3) AND {low} <= {mean} AND {mean} <= {high} "
        f"AND {low} > '-Infinity' AND {high} < 'Infinity'"
    )


# --- Référentiels --------------------------------------------------------------------
# Pour les données réelles, noms et labels sont des alias (pseudonymisation à l'ingestion).

team = Table(
    "team",
    metadata,
    Column("team_id", Integer, primary_key=True, autoincrement=False),
    Column("name", Text, nullable=False, unique=True),
    CheckConstraint(_not_blank("name"), name="name_not_blank"),
)

driver = Table(
    "driver",
    metadata,
    Column("driver_id", Integer, primary_key=True, autoincrement=False),
    Column("alias", Text, nullable=False, unique=True),
    CheckConstraint(_not_blank("alias"), name="alias_not_blank"),
)

car = Table(
    "car",
    metadata,
    Column("car_id", Integer, primary_key=True, autoincrement=False),
    Column("team_id", Integer, ForeignKey("team.team_id"), nullable=False, index=True),
    Column("label", Text, nullable=False, unique=True),
    CheckConstraint(_not_blank("label"), name="label_not_blank"),
)

circuit = Table(
    "circuit",
    metadata,
    Column("circuit_id", Integer, primary_key=True, autoincrement=False),
    Column("name", Text, nullable=False, unique=True),
    Column("length_m", Double, nullable=False),
    Column("direction", Text, nullable=False),
    # Distances depuis la ligne ; le secteur 3 va de sector2_end_m à la fin du tour.
    Column("sector1_end_m", Double, nullable=False),
    Column("sector2_end_m", Double, nullable=False),
    CheckConstraint(_not_blank("name"), name="name_not_blank"),
    CheckConstraint(_finite_positive("length_m"), name="length_valid"),
    CheckConstraint(_in("direction", DIRECTIONS), name="direction_valid"),
    CheckConstraint(
        "sector1_end_m > 0 AND sector2_end_m > sector1_end_m AND sector2_end_m < length_m",
        name="sector_bounds_ordered",
    ),
)

# --- Roulage -------------------------------------------------------------------------

# Un run : un circuit, une voiture, un pilote, un type de pneu sur les 4 roues. L'écurie est
# celle de la voiture.
run = Table(
    "run",
    metadata,
    Column("run_id", Integer, primary_key=True, autoincrement=False),
    Column("circuit_id", Integer, ForeignKey("circuit.circuit_id"), nullable=False, index=True),
    Column("car_id", Integer, ForeignKey("car.car_id"), nullable=False, index=True),
    Column("driver_id", Integer, ForeignKey("driver.driver_id"), nullable=False, index=True),
    Column("tyre_type", Text, nullable=False),
    Column("run_date", Date, nullable=False),
    Column("track_temp_c", Double, nullable=False),
    Column("air_temp_c", Double, nullable=False),
    CheckConstraint(_not_blank("tyre_type"), name="tyre_type_not_blank"),
    CheckConstraint("track_temp_c BETWEEN -40 AND 80", name="track_temp_range"),
    CheckConstraint("air_temp_c BETWEEN -40 AND 80", name="air_temp_range"),
)

lap = Table(
    "lap",
    metadata,
    Column("lap_id", Integer, primary_key=True, autoincrement=False),
    Column("run_id", Integer, ForeignKey("run.run_id"), nullable=False),
    # Numéroté dans le run, à partir de 1.
    Column("lap_number", SmallInteger, nullable=False),
    Column("lap_status", Text, nullable=False),
    # Agrégats des échantillons du tour.
    Column("lap_time_s", Double, nullable=False),
    Column("avg_speed_kph", Double, nullable=False),
    Column("max_speed_kph", Double, nullable=False),
    UniqueConstraint("run_id", "lap_number"),
    CheckConstraint("lap_number >= 1", name="lap_number_positive"),
    CheckConstraint(_in("lap_status", LAP_STATUSES), name="lap_status_valid"),
    CheckConstraint(_finite_positive("lap_time_s"), name="lap_time_valid"),
    CheckConstraint(_finite_non_negative("avg_speed_kph"), name="avg_speed_valid"),
    CheckConstraint(
        "max_speed_kph >= avg_speed_kph AND max_speed_kph < 'Infinity'", name="speeds_consistent"
    ),
)

# Échantillons stockés (10 Hz). La clé primaire sert les lectures d'un tour, déjà triées par
# instant, donc par distance.
sample = Table(
    "sample",
    metadata,
    Column("lap_id", Integer, ForeignKey("lap.lap_id"), primary_key=True),
    Column("sample_index", Integer, primary_key=True, autoincrement=False),
    Column("t_lap_s", Double, nullable=False),
    Column("t_run_s", Double, nullable=False),
    Column("distance_m", Double, nullable=False),
    Column("speed_kph", Double, nullable=False),
    CheckConstraint("sample_index >= 0", name="sample_index_valid"),
    CheckConstraint(_finite_non_negative("t_lap_s"), name="t_lap_valid"),
    CheckConstraint("t_run_s >= t_lap_s AND t_run_s < 'Infinity'", name="t_run_valid"),
    CheckConstraint(_finite_non_negative("distance_m"), name="distance_valid"),
    CheckConstraint(_finite_non_negative("speed_kph"), name="speed_valid"),
)

# Format long : une ligne par instant et par roue. Mesures nullables (trous de capteur).
tyre_sample = Table(
    "tyre_sample",
    metadata,
    Column("lap_id", Integer, primary_key=True, autoincrement=False),
    Column("position", Text, primary_key=True),
    Column("sample_index", Integer, primary_key=True, autoincrement=False),
    Column("temp_c", Double),
    Column("pressure_bar", Double),
    Column("slip_angle_deg", Double),
    Column("slip_ratio", Double),
    # Un échantillon de pneu appartient à un instant existant : c'est lui qui porte la distance.
    ForeignKeyConstraint(["lap_id", "sample_index"], ["sample.lap_id", "sample.sample_index"]),
    CheckConstraint(_in("position", TYRE_POSITIONS), name="position_valid"),
    CheckConstraint("temp_c BETWEEN -40 AND 250", name="temp_range"),
    CheckConstraint(_finite_positive("pressure_bar"), name="pressure_valid"),
    CheckConstraint("slip_angle_deg BETWEEN -180 AND 180", name="slip_angle_range"),
    CheckConstraint(
        "slip_ratio > '-Infinity' AND slip_ratio < 'Infinity'", name="slip_ratio_valid"
    ),
)

# --- Agrégats par tour ---------------------------------------------------------------

# Une ligne par secteur effectivement parcouru (un tour de sortie peut en manquer).
lap_sector = Table(
    "lap_sector",
    metadata,
    Column("lap_id", Integer, ForeignKey("lap.lap_id"), primary_key=True),
    Column("sector", SmallInteger, primary_key=True, autoincrement=False),
    Column("sector_time_s", Double, nullable=False),
    CheckConstraint("sector BETWEEN 1 AND 3", name="sector_valid"),
    CheckConstraint(_finite_positive("sector_time_s"), name="sector_time_valid"),
)

tyre_lap = Table(
    "tyre_lap",
    metadata,
    Column("lap_id", Integer, ForeignKey("lap.lap_id"), primary_key=True),
    Column("position", Text, primary_key=True),
    Column("temp_avg_c", Double),
    Column("temp_min_c", Double),
    Column("temp_max_c", Double),
    Column("pressure_avg_bar", Double),
    Column("pressure_min_bar", Double),
    Column("pressure_max_bar", Double),
    CheckConstraint(_in("position", TYRE_POSITIONS), name="position_valid"),
    CheckConstraint(_ordered_stats("temp", "c"), name="temp_stats_ordered"),
    CheckConstraint(_ordered_stats("pressure", "bar"), name="pressure_stats_ordered"),
    CheckConstraint("pressure_min_bar > 0", name="pressure_positive"),
)

# --- Nature des données --------------------------------------------------------------

# Une seule ligne : le backend refuse de démarrer sur des données réelles avec un fournisseur
# LLM non autorisé.
dataset_info = Table(
    "dataset_info",
    metadata,
    Column("id", SmallInteger, primary_key=True, autoincrement=False),
    Column("source", Text, nullable=False),
    Column("sample_rate_hz", Integer, nullable=False),
    Column("ingested_at", DateTime(timezone=True), nullable=False),
    CheckConstraint("id = 1", name="single_row"),
    CheckConstraint(_in("source", DATA_SOURCES), name="source_valid"),
    CheckConstraint("sample_rate_hz > 0", name="sample_rate_positive"),
)

TABLE_NAMES: tuple[str, ...] = tuple(metadata.tables[k].name for k in metadata.tables)

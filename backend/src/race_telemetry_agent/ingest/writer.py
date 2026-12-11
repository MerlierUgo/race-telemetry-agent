"""Écriture des runs canoniques en base : `COPY`, une seule transaction, idempotente.

Utilisée UNIQUEMENT avec le rôle propriétaire (`telemetry_owner`) ; l'agent, lui, lit via
`telemetry_reader` et n'utilise jamais ce module ni `DataSource`.

- **Une transaction** : tout ou rien. Une erreur (run inexploitable, contrainte violée) annule
  tout, y compris `dataset_info` ; la base garde son état précédent.
- **Idempotente** : une ingestion remplace tout le contenu de `telemetry` (TRUNCATE puis
  chargement) : relancer donne le même résultat. Un verrou consultatif sérialise deux
  ingestions simultanées.
- **Jamais de mélange** : si la base porte déjà des données d'une autre nature (synthétique
  contre réelle), l'ingestion est refusée. Pour changer, recréer le volume de la pile.
- **`if_empty`** : ne fait rien si `dataset_info` est déjà renseignée (`db-init` à chaque `up`).
- **Un run à la fois** en mémoire (la source fournit les runs un par un).
- Les erreurs de base ne citent ni valeur ni ligne (un message PostgreSQL contient la ligne
  fautive) : seulement le type, le code SQLSTATE, la table et la contrainte (`describe_db_error`).
"""

import time
from dataclasses import dataclass, field

import psycopg
from sqlalchemy.engine import make_url

from race_telemetry_agent.db.schema import TABLE_NAMES
from race_telemetry_agent.pipeline import CanonicalRun, PipelineConfig, prepare_run
from race_telemetry_agent.pipeline.source import DataSource

# Verrou consultatif de l'ingestion (valeur arbitraire, propre à ce projet).
LOCK_KEY = 7_204_001
SCHEMA = "telemetry"

Connection = psycopg.Connection[tuple[object, ...]]
Seen = dict[str, dict[int, tuple[object, ...]]]


class IngestError(RuntimeError):
    """Ingestion refusée ou échouée. Le message ne contient aucune valeur de donnée."""


@dataclass(slots=True)
class IngestReport:
    kind: str
    skipped: bool = False
    runs: int = 0
    laps: int = 0
    rows: dict[str, int] = field(default_factory=dict)
    seconds: float = 0.0
    # Part de `seconds` passée dans les COPY (le reste : source, chaîne commune, INSERT, ANALYZE).
    copy_seconds: float = 0.0


def describe_db_error(error: psycopg.Error) -> str:
    """Résumé d'une erreur PostgreSQL sans valeur (le message d'origine peut citer une ligne)."""
    diag = error.diag
    parts = [type(error).__name__]
    if error.sqlstate:
        parts.append(f"SQLSTATE {error.sqlstate}")
    if diag.table_name:
        parts.append(f"table {diag.table_name}")
    if diag.constraint_name:
        parts.append(f"contrainte {diag.constraint_name}")
    return "erreur de base de données (" + ", ".join(parts) + ")"


def _conninfo(database_url: str) -> str:
    return make_url(database_url).set(drivername="postgresql").render_as_string(hide_password=False)


def _tables() -> str:
    return ", ".join(f"{SCHEMA}.{t}" for t in TABLE_NAMES)


def ingest(
    source: DataSource,
    config: PipelineConfig,
    database_url: str,
    *,
    if_empty: bool = False,
) -> IngestReport:
    """Charge tous les runs de `source` ; lève `IngestError`, `PipelineError` ou une erreur de
    source (`RealDataError`...), dont les messages ne citent aucune valeur.

    Les erreurs `psycopg.Error` sont laissées telles quelles : l'appelant les résume avec
    `describe_db_error`, sans jamais afficher leur message.
    """
    started = time.perf_counter()
    report = IngestReport(kind=source.kind, rows=dict.fromkeys(TABLE_NAMES, 0))
    with psycopg.connect(_conninfo(database_url)) as connection:
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
        existing = [
            row[0]
            for row in connection.execute(f"SELECT source FROM {SCHEMA}.dataset_info").fetchall()
        ]
        if existing and if_empty:
            report.skipped = True
            report.seconds = time.perf_counter() - started
            return report
        if existing and existing[0] != source.kind:
            raise IngestError(
                f"la base contient des données « {existing[0]} » : ingestion « {source.kind} » "
                "refusée (jamais de mélange). Recréer le volume de cette pile pour changer."
            )
        connection.execute(f"TRUNCATE {_tables()}")
        _load(connection, source, config, report)
        report.seconds = time.perf_counter() - started
    return report


def _load(
    connection: Connection, source: DataSource, config: PipelineConfig, report: IngestReport
) -> None:
    seen: Seen = {"team": {}, "driver": {}, "car": {}, "circuit": {}}
    for raw in source.iter_runs():
        run = prepare_run(raw, config)
        _write_referentials(connection, run, seen, report)
        _write_run(connection, run, report)
        report.runs += 1
        report.laps += len(run.laps)
    if report.runs == 0:
        raise IngestError("la source ne contient aucun run")
    connection.execute(
        f"INSERT INTO {SCHEMA}.dataset_info (id, source, sample_rate_hz, ingested_at) "
        "VALUES (1, %s, %s, now())",
        (source.kind, config.target_rate_hz),
    )
    report.rows["dataset_info"] = 1
    # Statistiques pour le planificateur : sans elles, les premières requêtes sont mal planifiées.
    connection.execute(f"ANALYZE {_tables()}")


def _remember(seen: Seen, table: str, key: int, row: tuple[object, ...]) -> bool:
    """Vrai si la ligne est nouvelle ; une même clé avec un autre contenu est une erreur."""
    previous = seen[table].get(key)
    if previous is None:
        seen[table][key] = row
        return True
    if previous != row:
        raise IngestError(f"identifiant {table} réutilisé avec un contenu différent")
    return False


def _write_referentials(
    connection: Connection, run: CanonicalRun, seen: Seen, report: IngestReport
) -> None:
    team, car, driver, circuit = run.car.team, run.car, run.driver, run.circuit
    entries: tuple[tuple[str, int, tuple[object, ...]], ...] = (
        ("team", team.team_id, (team.team_id, team.name)),
        ("driver", driver.driver_id, (driver.driver_id, driver.alias)),
        ("car", car.car_id, (car.car_id, team.team_id, car.label)),
        (
            "circuit",
            circuit.circuit_id,
            (
                circuit.circuit_id,
                circuit.name,
                circuit.length_m,
                circuit.direction,
                circuit.sector1_end_m,
                circuit.sector2_end_m,
            ),
        ),
    )
    for table, key, row in entries:
        if _remember(seen, table, key, row):
            marks = ", ".join(["%s"] * len(row))
            connection.execute(f"INSERT INTO {SCHEMA}.{table} VALUES ({marks})", row)
            report.rows[table] += 1


def _copy(
    connection: Connection,
    report: IngestReport,
    table: str,
    columns: str,
    types: tuple[str, ...],
    rows: list[tuple[object, ...]],
) -> None:
    started = time.perf_counter()
    with (
        connection.cursor() as cursor,
        cursor.copy(f"COPY {SCHEMA}.{table} ({columns}) FROM STDIN (FORMAT BINARY)") as copy,
    ):
        # Format binaire : pas de conversion texte des flottants, nettement plus rapide.
        copy.set_types(list(types))
        for row in rows:
            copy.write_row(row)
    report.rows[table] += len(rows)
    report.copy_seconds += time.perf_counter() - started


def _write_run(connection: Connection, run: CanonicalRun, report: IngestReport) -> None:
    connection.execute(
        f"INSERT INTO {SCHEMA}.run (run_id, circuit_id, car_id, driver_id, tyre_type, run_date, "
        "track_temp_c, air_temp_c) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        (
            run.run_id,
            run.circuit.circuit_id,
            run.car.car_id,
            run.driver.driver_id,
            run.tyre_type,
            run.run_date,
            run.track_temp_c,
            run.air_temp_c,
        ),
    )
    report.rows["run"] += 1
    _copy(
        connection,
        report,
        "lap",
        "lap_id, run_id, lap_number, lap_status, lap_time_s, avg_speed_kph, max_speed_kph",
        ("int4", "int4", "int2", "text", "float8", "float8", "float8"),
        [
            (
                lap.lap_id,
                run.run_id,
                lap.lap_number,
                lap.lap_status,
                lap.lap_time_s,
                lap.avg_speed_kph,
                lap.max_speed_kph,
            )
            for lap in run.laps
        ],
    )
    # `sample` avant `tyre_sample` : la seconde référence la première.
    _copy(
        connection,
        report,
        "sample",
        "lap_id, sample_index, t_lap_s, t_run_s, distance_m, speed_kph",
        ("int4", "int4", "float8", "float8", "float8", "float8"),
        [(lap.lap_id, *row) for lap in run.laps for row in lap.samples],
    )
    _copy(
        connection,
        report,
        "tyre_sample",
        "lap_id, position, sample_index, temp_c, pressure_bar, slip_angle_deg, slip_ratio",
        ("int4", "text", "int4", "float8", "float8", "float8", "float8"),
        [(lap.lap_id, *row) for lap in run.laps for row in lap.tyre_samples],
    )
    _copy(
        connection,
        report,
        "lap_sector",
        "lap_id, sector, sector_time_s",
        ("int4", "int2", "float8"),
        [(lap.lap_id, *row) for lap in run.laps for row in lap.sectors],
    )
    _copy(
        connection,
        report,
        "tyre_lap",
        "lap_id, position, temp_avg_c, temp_min_c, temp_max_c, "
        "pressure_avg_bar, pressure_min_bar, pressure_max_bar",
        ("int4", "text", "float8", "float8", "float8", "float8", "float8", "float8"),
        [(lap.lap_id, *row) for lap in run.laps for row in lap.tyre_laps],
    )

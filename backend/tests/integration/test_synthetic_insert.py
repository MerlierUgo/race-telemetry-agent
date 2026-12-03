"""Les lignes canoniques des données synthétiques sont acceptées par la base migrée.

Insertion simple, dans une transaction annulée : l'ingestion par COPY vient au bloc D. Ce test
vérifie que chaque CHECK, clé étrangère et clé primaire du schéma accepte ce que la chaîne
commune produit, y compris les valeurs de pneu absentes (NULL).
"""

from collections.abc import Iterator

import psycopg
import pytest
from fixtures.synthetic_data import prepare_all, small_dict

from race_telemetry_agent.db.bootstrap import TELEMETRY_OWNER
from race_telemetry_agent.pipeline import CanonicalRun
from race_telemetry_agent.synthetic import SyntheticConfig

from .conftest import Postgres

pytestmark = pytest.mark.integration


def _insert(connection: "psycopg.Connection[tuple[object, ...]]", run: CanonicalRun) -> None:
    cursor = connection.cursor()
    team, car, driver, circuit = run.car.team, run.car, run.driver, run.circuit
    cursor.execute(
        "INSERT INTO telemetry.team VALUES (%s, %s) ON CONFLICT DO NOTHING",
        (team.team_id, team.name),
    )
    cursor.execute(
        "INSERT INTO telemetry.car VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
        (car.car_id, team.team_id, car.label),
    )
    cursor.execute(
        "INSERT INTO telemetry.driver VALUES (%s, %s) ON CONFLICT DO NOTHING",
        (driver.driver_id, driver.alias),
    )
    cursor.execute(
        "INSERT INTO telemetry.circuit VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
        (
            circuit.circuit_id,
            circuit.name,
            circuit.length_m,
            circuit.direction,
            circuit.sector1_end_m,
            circuit.sector2_end_m,
        ),
    )
    cursor.execute(
        "INSERT INTO telemetry.run VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        (
            run.run_id,
            circuit.circuit_id,
            car.car_id,
            driver.driver_id,
            run.tyre_type,
            run.run_date,
            run.track_temp_c,
            run.air_temp_c,
        ),
    )
    for lap in run.laps:
        cursor.execute(
            "INSERT INTO telemetry.lap VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (
                lap.lap_id,
                run.run_id,
                lap.lap_number,
                lap.lap_status,
                lap.lap_time_s,
                lap.avg_speed_kph,
                lap.max_speed_kph,
            ),
        )
        cursor.executemany(
            "INSERT INTO telemetry.sample VALUES (%s, %s, %s, %s, %s, %s)",
            [(lap.lap_id, *row) for row in lap.samples],
        )
        cursor.executemany(
            "INSERT INTO telemetry.tyre_sample VALUES (%s, %s, %s, %s, %s, %s, %s)",
            [(lap.lap_id, row[0], *row[1:]) for row in lap.tyre_samples],
        )
        cursor.executemany(
            "INSERT INTO telemetry.lap_sector VALUES (%s, %s, %s)",
            [(lap.lap_id, *row) for row in lap.sectors],
        )
        cursor.executemany(
            "INSERT INTO telemetry.tyre_lap VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            [(lap.lap_id, *row) for row in lap.tyre_laps],
        )


@pytest.fixture(scope="module", params=[0, 1, 2], ids=lambda seed: f"graine {seed}")
def runs(request: pytest.FixtureRequest) -> list[CanonicalRun]:
    data = small_dict(seed=request.param)
    data["runs"]["per_pair"] = 1
    data["runs"]["incident_probability"] = 0.5
    return prepare_all(SyntheticConfig.model_validate(data))


@pytest.fixture
def connection(postgres: Postgres) -> Iterator["psycopg.Connection[tuple[object, ...]]"]:
    with (
        postgres.connect(TELEMETRY_OWNER) as conn,
        conn.transaction(force_rollback=True),
    ):
        yield conn


def test_synthetic_rows_are_accepted_by_the_database(
    connection: "psycopg.Connection[tuple[object, ...]]", runs: list[CanonicalRun]
) -> None:
    for run in runs:
        _insert(connection, run)
    laps = sum(len(run.laps) for run in runs)
    assert connection.execute("SELECT count(*) FROM telemetry.lap").fetchone() == (laps,)
    nulls = connection.execute(
        "SELECT count(*) FROM telemetry.tyre_sample WHERE temp_c IS NULL"
    ).fetchone()
    assert nulls is not None
    assert isinstance(nulls[0], int)
    assert nulls[0] > 0  # des trous de capteur sont bien passés en NULL
    row = connection.execute(
        "SELECT count(*) FROM telemetry.lap l JOIN telemetry.lap_sector s USING (lap_id) "
        "GROUP BY l.lap_id, l.lap_time_s HAVING abs(sum(s.sector_time_s) - l.lap_time_s) > 1e-6"
    ).fetchall()
    assert row == []  # la somme des secteurs égale le temps au tour, en base aussi

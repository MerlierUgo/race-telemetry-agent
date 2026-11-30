"""PostgreSQL accepte les données générées : vraies contraintes CHECK, clés et unicité.

Insertion en `telemetry_owner`, dans une transaction toujours annulée.
"""

import io
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from sqlalchemy import Connection, create_engine, func, insert, select
from sqlalchemy.exc import IntegrityError

from race_telemetry_agent.db.bootstrap import TELEMETRY_OWNER
from race_telemetry_agent.db.schema import metadata
from race_telemetry_agent.synthetic import generate, load_config
from race_telemetry_agent.synthetic.export import render_csv

from .conftest import Postgres

pytestmark = pytest.mark.integration

CONFIG_PATH = Path(__file__).resolve().parents[3] / "data" / "synthetic" / "config.yaml"
Records = dict[str, list[dict[str, Any]]]


@pytest.fixture(scope="module")
def records() -> Records:
    """Lignes relues depuis les CSV, dans l'ordre d'insertion."""
    files = render_csv(generate(load_config(CONFIG_PATH)))
    result: Records = {}
    for table in metadata.sorted_tables:
        dates = ["started_at"] if "started_at" in table.columns else []
        frame = pd.read_csv(io.BytesIO(files[f"{table.name}.csv"]), parse_dates=dates)
        result[table.name] = [
            {str(key): value for key, value in row.items()} for row in frame.to_dict("records")
        ]
    return result


@pytest.fixture
def owner(postgres: Postgres) -> Iterator[Connection]:
    engine = create_engine(postgres.url(TELEMETRY_OWNER))
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                yield connection
            finally:
                transaction.rollback()
    finally:
        engine.dispose()


def _insert_all(connection: Connection, records: Records) -> None:
    for table in metadata.sorted_tables:
        connection.execute(insert(table), records[table.name])


def test_postgres_accepts_every_generated_row(owner: Connection, records: Records) -> None:
    _insert_all(owner, records)
    for table in metadata.sorted_tables:
        count = owner.execute(select(func.count()).select_from(table)).scalar_one()
        assert count == len(records[table.name]), table.name

    started_at = owner.execute(
        select(func.min(metadata.tables["telemetry.session"].c.started_at))
    ).scalar_one()
    assert started_at == records["session"][0]["started_at"]


def test_postgres_rejects_an_inconsistent_row(owner: Connection, records: Records) -> None:
    """Témoin négatif : le test précédent vérifie bien les contraintes."""
    broken = dict(records)
    first = records["lap"][0]
    broken["lap"] = [first | {"max_speed_kph": first["avg_speed_kph"] - 1}, *records["lap"][1:]]
    with pytest.raises(IntegrityError, match="ck_lap_speeds_consistent"):
        _insert_all(owner, broken)

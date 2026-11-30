"""Les CSV générés respectent les contraintes de `db/schema.py` (test rapide, sans base).

Les clés, l'unicité et le caractère obligatoire sont déduits du schéma. Chaque contrainte
CHECK a son prédicat ci-dessous : une nouvelle contrainte fait échouer
`test_every_check_constraint_is_covered` tant qu'elle n'en a pas. Le test d'intégration
`test_synthetic_insert.py` fait vérifier les mêmes données par PostgreSQL.
"""

import io
from collections.abc import Callable
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import CheckConstraint, Table, UniqueConstraint

from race_telemetry_agent.db.schema import (
    COMPOUNDS,
    DIRECTIONS,
    SESSION_TYPES,
    TYRE_POSITIONS,
    metadata,
)
from race_telemetry_agent.synthetic import SyntheticConfig, generate, load_config
from race_telemetry_agent.synthetic.export import render_csv

CONFIG_PATH = Path(__file__).resolve().parents[2] / "data" / "synthetic" / "config.yaml"

Predicate = Callable[[pd.DataFrame], "pd.Series[bool]"]

CHECK_PREDICATES: dict[str, Predicate] = {
    "ck_circuit_length_positive": lambda f: f["length_m"] > 0,
    "ck_circuit_turns_positive": lambda f: f["turns"] > 0,
    "ck_circuit_direction_valid": lambda f: f["direction"].isin(DIRECTIONS),
    "ck_session_session_type_valid": lambda f: f["session_type"].isin(SESSION_TYPES),
    "ck_stint_stint_number_positive": lambda f: f["stint_number"] >= 1,
    "ck_stint_compound_valid": lambda f: f["compound"].isin(COMPOUNDS),
    "ck_lap_lap_number_positive": lambda f: f["lap_number"] >= 1,
    "ck_lap_lap_time_positive": lambda f: f["lap_time_s"] > 0,
    "ck_lap_speeds_consistent": lambda f: f["max_speed_kph"] >= f["avg_speed_kph"],
    "ck_lap_avg_speed_positive": lambda f: f["avg_speed_kph"] > 0,
    "ck_lap_sector_sector_valid": lambda f: f["sector"].between(1, 3),
    "ck_lap_sector_sector_time_positive": lambda f: f["sector_time_s"] > 0,
    "ck_tyre_lap_position_valid": lambda f: f["position"].isin(TYRE_POSITIONS),
    "ck_tyre_lap_pressure_positive": lambda f: f["pressure_bar"] > 0,
}


def _check_names(table: Table) -> list[str]:
    return sorted(str(c.name) for c in table.constraints if isinstance(c, CheckConstraint))


@pytest.fixture(scope="module", params=[0, 1, 2, 3], ids=lambda offset: f"graine+{offset}")
def frames(request: pytest.FixtureRequest) -> dict[str, pd.DataFrame]:
    """CSV relus, pour la graine de référence et quelques autres."""
    raw = load_config(CONFIG_PATH).model_dump()
    raw["seed"] += request.param
    files = render_csv(generate(SyntheticConfig.model_validate(raw)))
    return {
        table.name: pd.read_csv(io.BytesIO(files[f"{table.name}.csv"]))
        for table in metadata.sorted_tables
    }


def test_every_check_constraint_is_covered() -> None:
    declared = {name for table in metadata.sorted_tables for name in _check_names(table)}
    assert declared == set(CHECK_PREDICATES)


@pytest.mark.parametrize("table", metadata.sorted_tables, ids=lambda t: t.name)
def test_generated_rows_satisfy_check_constraints(
    frames: dict[str, pd.DataFrame], table: Table
) -> None:
    frame = frames[table.name]
    for name in _check_names(table):
        assert CHECK_PREDICATES[name](frame).all(), name


@pytest.mark.parametrize("table", metadata.sorted_tables, ids=lambda t: t.name)
def test_generated_rows_satisfy_keys_and_not_null(
    frames: dict[str, pd.DataFrame], table: Table
) -> None:
    frame = frames[table.name]
    assert not frame.empty
    required = [c.name for c in table.columns if not c.nullable]
    assert not frame[required].isna().any().any()

    unique_sets = [[c.name for c in table.primary_key.columns]]
    unique_sets += [
        [c.name for c in constraint.columns]
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint)
    ]
    unique_sets += [[c.name] for c in table.columns if c.unique]
    for columns in unique_sets:
        assert not frame.duplicated(columns).any(), columns

    for foreign_key in table.foreign_key_constraints:
        local = [element.parent.name for element in foreign_key.elements]
        remote = [element.column.name for element in foreign_key.elements]
        target = frames[foreign_key.referred_table.name]
        known = set(target[remote].itertuples(index=False, name=None))
        used = set(frame[local].itertuples(index=False, name=None))
        assert used <= known, (local, foreign_key.referred_table.name)

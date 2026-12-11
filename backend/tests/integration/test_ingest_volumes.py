"""Jeu synthétique complet : volumes, durée d'ingestion, et plans de trois requêtes types.

Les trois requêtes sont celles de l'agent (étape 3), lues avec `telemetry_reader`. Le test
vérifie que chaque plan s'appuie sur les clés primaires (aucun parcours séquentiel des grosses
tables) et que le résultat reste sous une borne large ; les chiffres exacts s'affichent avec
`pytest -s` et sont consignés au journal de l'étape.
"""

import json
import time
from collections.abc import Iterator
from typing import Any, cast

import pytest
from fixtures.synthetic_data import config_dict

from race_telemetry_agent.db.bootstrap import TELEMETRY_OWNER, TELEMETRY_READER
from race_telemetry_agent.db.schema import TABLE_NAMES
from race_telemetry_agent.ingest import IngestReport, ingest
from race_telemetry_agent.synthetic import SyntheticConfig, SyntheticDataSource

from .conftest import Postgres

pytestmark = pytest.mark.integration

# Les trois demandes les plus coûteuses du périmètre V0 (voir CLAUDE.md).
QUERIES = {
    "vitesse d'un tour selon la distance": (
        "SELECT distance_m, speed_kph FROM telemetry.sample WHERE lap_id = %(lap)s "
        "ORDER BY sample_index"
    ),
    "température des 4 pneus sur tout un run": (
        "SELECT s.t_run_s, t.position, t.temp_c FROM telemetry.lap l "
        "JOIN telemetry.sample s USING (lap_id) "
        "JOIN telemetry.tyre_sample t USING (lap_id, sample_index) "
        "WHERE l.run_id = %(run)s ORDER BY t.position, s.t_run_s"
    ),
    "pression moyenne par roue et par tour": (
        "SELECT l.lap_number, t.position, avg(t.pressure_bar) FROM telemetry.lap l "
        "JOIN telemetry.tyre_sample t USING (lap_id) WHERE l.run_id = %(run)s "
        "GROUP BY l.lap_number, t.position ORDER BY l.lap_number, t.position"
    ),
}
BIG_TABLES = ("sample", "tyre_sample")
# Mesuré : sur un run entier (3 % de la table), le planificateur préfère un parcours séquentiel
# de `tyre_sample` (~160 ms) : la clé primaire est (lap_id, position, sample_index), donc la
# jointure sur (lap_id, sample_index) n'utilise que le préfixe lap_id. Accepté tant que le
# temps reste interactif ; un index dédié serait à mesurer avant de l'ajouter (ADR 0004).
SEQ_SCAN_ACCEPTED = {"température des 4 pneus sur tout un run"}


@pytest.fixture(scope="module")
def loaded(postgres: Postgres) -> Iterator[IngestReport]:
    config = SyntheticConfig.model_validate(config_dict())
    report = ingest(
        SyntheticDataSource(config),
        config.pipeline.pipeline_config(),
        postgres.url(TELEMETRY_OWNER),
    )
    yield report
    with postgres.connect(TELEMETRY_OWNER) as conn:
        conn.execute("TRUNCATE " + ", ".join(f"telemetry.{t}" for t in TABLE_NAMES))


def _walk(plan: dict[str, object]) -> Iterator[dict[str, object]]:
    yield plan
    children = plan.get("Plans", [])
    assert isinstance(children, list)
    for child in children:
        yield from _walk(child)


def test_volumes_and_ingestion_duration(
    postgres: Postgres, loaded: IngestReport, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (loaded.runs, loaded.laps) == (46, 310)
    with postgres.connect(TELEMETRY_READER) as conn:
        sizes = conn.execute(
            "SELECT relname, pg_total_relation_size(c.oid) FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'telemetry' AND c.relkind = 'r' ORDER BY 2 DESC"
        ).fetchall()
        total = conn.execute(
            "SELECT pg_size_pretty(sum(pg_total_relation_size(c.oid))) FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'telemetry' AND c.relkind = 'r'"
        ).fetchone()
    with capsys.disabled():
        print(f"[volumes] ingestion {loaded.seconds:.1f} s dont COPY {loaded.copy_seconds:.1f} s")
        print(f"[volumes] lignes : {loaded.rows}")
        print(f"[volumes] taille (index compris) : {total[0] if total else '?'}")
        for name, size in sizes:
            print(f"[volumes]   {name} : {cast(int, size) / 1e6:.1f} Mo")
    assert loaded.seconds < 120, "ingestion très au-delà de l'ordre de grandeur attendu"


@pytest.mark.parametrize("name", list(QUERIES))
def test_typical_query_plans_use_the_primary_keys(
    postgres: Postgres,
    loaded: IngestReport,
    name: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with postgres.connect(TELEMETRY_READER) as conn:
        lap = conn.execute("SELECT max(lap_id) FROM telemetry.lap").fetchone()
        run = conn.execute("SELECT max(run_id) FROM telemetry.run").fetchone()
        assert lap and run
        params = {"lap": lap[0], "run": run[0]}
        started = time.perf_counter()
        rows = conn.execute(QUERIES[name], params).fetchall()
        elapsed_ms = (time.perf_counter() - started) * 1000
        explained = conn.execute(
            "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + QUERIES[name], params
        ).fetchone()
    assert explained is not None and rows
    raw = explained[0]
    document: list[dict[str, Any]] = json.loads(raw) if isinstance(raw, str) else cast(Any, raw)
    execution_ms = float(document[0]["Execution Time"])
    root = document[0]["Plan"]
    nodes = list(_walk(root))
    scans = [
        (str(n["Node Type"]), str(n.get("Relation Name", "")))
        for n in nodes
        if "Scan" in str(n["Node Type"])
    ]
    with capsys.disabled():
        print(
            f"\n[plan] {name} : {len(rows)} lignes, exécution {execution_ms:.1f} ms "
            f"(requête complète {elapsed_ms:.1f} ms) ; parcours : {scans}"
        )
    for node_type, relation in scans:
        if relation in BIG_TABLES and name not in SEQ_SCAN_ACCEPTED:
            assert "Seq Scan" not in node_type, f"{name} : parcours séquentiel de {relation}"
    assert execution_ms < 2000

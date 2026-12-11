"""Ingestion par COPY : fidélité, idempotence, atomicité, refus de mélange, métadonnées inconnues.

Chaque test repart d'une base vide (TRUNCATE en fin de test) : les autres tests d'intégration
insèrent des identifiants fixes dans la même base.
"""

import dataclasses
import io
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import psycopg
import pytest
import yaml
from fixtures.synthetic_data import prepare_all, small_dict

from race_telemetry_agent.db.bootstrap import TELEMETRY_OWNER, TELEMETRY_READER
from race_telemetry_agent.db.schema import TABLE_NAMES
from race_telemetry_agent.ingest import IngestError, describe_db_error, ingest
from race_telemetry_agent.ingest import cli as ingest_cli
from race_telemetry_agent.pipeline import CanonicalRun, PipelineConfig, RawRun, SourceKind
from race_telemetry_agent.synthetic import SyntheticConfig, SyntheticDataSource

from .conftest import Postgres

pytestmark = pytest.mark.integration

Conn = "psycopg.Connection[tuple[object, ...]]"


class ListSource:
    """Source en mémoire : les runs fournis, tels quels (kind modifiable)."""

    def __init__(self, runs: list[RawRun], kind: SourceKind = "synthetic") -> None:
        self._runs, self.kind = runs, kind

    def iter_runs(self) -> Iterator[RawRun]:
        return iter(self._runs)


@pytest.fixture(scope="module")
def config() -> SyntheticConfig:
    data = small_dict(seed=3)
    data["runs"]["per_pair"] = 1
    data["runs"]["incident_probability"] = 0.5
    return SyntheticConfig.model_validate(data)


@pytest.fixture(scope="module")
def pipeline(config: SyntheticConfig) -> PipelineConfig:
    return config.pipeline.pipeline_config()


@pytest.fixture(scope="module")
def raws(config: SyntheticConfig) -> list[RawRun]:
    return list(SyntheticDataSource(config).iter_runs())


@pytest.fixture(scope="module")
def canonical(config: SyntheticConfig) -> list[CanonicalRun]:
    return prepare_all(config)


@pytest.fixture(autouse=True)
def clean_database(postgres: Postgres) -> Iterator[None]:
    yield
    with postgres.connect(TELEMETRY_OWNER) as conn:
        conn.execute("TRUNCATE " + ", ".join(f"telemetry.{t}" for t in TABLE_NAMES))


def _url(postgres: Postgres) -> str:
    return postgres.url(TELEMETRY_OWNER)


def _count(postgres: Postgres, table: str) -> int:
    with postgres.connect(TELEMETRY_READER) as conn:
        row = conn.execute(f"SELECT count(*) FROM telemetry.{table}").fetchone()
    assert row is not None
    return int(cast(int, row[0]))


def _dump(postgres: Postgres) -> dict[str, list[tuple[object, ...]]]:
    """Contenu complet des tables (sauf `ingested_at`), lu avec le rôle en lecture seule."""
    out: dict[str, list[tuple[object, ...]]] = {}
    with postgres.connect(TELEMETRY_READER) as conn:
        for table in TABLE_NAMES:
            columns = "source, sample_rate_hz" if table == "dataset_info" else "*"
            rows = conn.execute(f"SELECT {columns} FROM telemetry.{table} ORDER BY 1, 2").fetchall()
            out[table] = [tuple(r) for r in rows]
    return out


def test_ingested_rows_are_exactly_the_canonical_rows(
    postgres: Postgres,
    raws: list[RawRun],
    pipeline: PipelineConfig,
    canonical: list[CanonicalRun],
) -> None:
    report = ingest(SyntheticDataSource_of(raws), pipeline, _url(postgres))
    assert (report.runs, report.laps) == (len(canonical), sum(len(r.laps) for r in canonical))
    laps = [lap for run in canonical for lap in run.laps]
    expected = {
        "run": len(canonical),
        "lap": len(laps),
        "sample": sum(len(lap.samples) for lap in laps),
        "tyre_sample": sum(len(lap.tyre_samples) for lap in laps),
        "lap_sector": sum(len(lap.sectors) for lap in laps),
        "tyre_lap": sum(len(lap.tyre_laps) for lap in laps),
        "dataset_info": 1,
    }
    for table, count in expected.items():
        assert report.rows[table] == count == _count(postgres, table), table

    with postgres.connect(TELEMETRY_READER) as conn:
        assert conn.execute(
            "SELECT source, sample_rate_hz FROM telemetry.dataset_info"
        ).fetchall() == [("synthetic", pipeline.target_rate_hz)]
        for lap in laps:  # égalité exacte, flottants compris ; NULL pour les trous de capteur
            got = conn.execute(
                "SELECT sample_index, t_lap_s, t_run_s, distance_m, speed_kph "
                "FROM telemetry.sample WHERE lap_id = %s ORDER BY sample_index",
                (lap.lap_id,),
            ).fetchall()
            assert got == [tuple(row) for row in lap.samples]
            got_tyres = conn.execute(
                "SELECT position, sample_index, temp_c, pressure_bar, slip_angle_deg, slip_ratio "
                "FROM telemetry.tyre_sample WHERE lap_id = %s ORDER BY position, sample_index",
                (lap.lap_id,),
            ).fetchall()
            assert got_tyres == sorted(lap.tyre_samples, key=lambda r: (r.position, r.sample_index))
        nulls = conn.execute(
            "SELECT count(*) FROM telemetry.tyre_sample WHERE temp_c IS NULL"
        ).fetchone()
    assert nulls is not None and cast(int, nulls[0]) > 0


def SyntheticDataSource_of(raws: list[RawRun]) -> ListSource:  # noqa: N802
    return ListSource(raws)


def test_ingestion_is_idempotent(
    postgres: Postgres, raws: list[RawRun], pipeline: PipelineConfig
) -> None:
    ingest(ListSource(raws), pipeline, _url(postgres))
    first = _dump(postgres)
    again = ingest(ListSource(raws), pipeline, _url(postgres))
    assert not again.skipped and _dump(postgres) == first


def test_if_empty_does_nothing_on_an_ingested_database(
    postgres: Postgres, raws: list[RawRun], pipeline: PipelineConfig
) -> None:
    ingest(ListSource(raws), pipeline, _url(postgres), if_empty=True)
    stamp = _query_one(postgres, "SELECT ingested_at FROM telemetry.dataset_info")
    skipped = ingest(ListSource(raws[:1]), pipeline, _url(postgres), if_empty=True)
    assert skipped.skipped and skipped.runs == 0
    assert _query_one(postgres, "SELECT ingested_at FROM telemetry.dataset_info") == stamp
    assert _count(postgres, "run") == len(raws)


def _query_one(postgres: Postgres, sql: str) -> object:
    with postgres.connect(TELEMETRY_READER) as conn:
        row = conn.execute(sql).fetchone()
    assert row is not None
    return row[0]


def test_a_database_never_mixes_synthetic_and_real_data(
    postgres: Postgres, raws: list[RawRun], pipeline: PipelineConfig
) -> None:
    ingest(ListSource(raws), pipeline, _url(postgres))
    before = _dump(postgres)
    with pytest.raises(IngestError, match="jamais de mélange"):
        ingest(ListSource(raws[:1], kind="real"), pipeline, _url(postgres))
    assert _dump(postgres) == before

    with postgres.connect(TELEMETRY_OWNER) as conn:  # et dans l'autre sens
        conn.execute("UPDATE telemetry.dataset_info SET source = 'real'")
    with pytest.raises(IngestError, match="jamais de mélange"):
        ingest(ListSource(raws), pipeline, _url(postgres))


def test_a_failure_rolls_everything_back_and_keeps_the_previous_content(
    postgres: Postgres, raws: list[RawRun], pipeline: PipelineConfig
) -> None:
    ingest(ListSource(raws[:1]), pipeline, _url(postgres))
    before = _dump(postgres)
    duplicate = dataclasses.replace(raws[0], run_id=raws[1].run_id)
    with pytest.raises(psycopg.errors.UniqueViolation) as error:
        ingest(ListSource([raws[1], duplicate]), pipeline, _url(postgres))
    assert _dump(postgres) == before, "TRUNCATE et chargements partiels annulés"

    summary = describe_db_error(error.value)
    assert "UniqueViolation" in summary and "SQLSTATE 23505" in summary
    assert "table run" in summary and "pk_run" in summary
    for secret in (raws[1].driver.alias, raws[1].tyre_type, raws[1].car.label):
        assert secret not in summary, "ni valeur ni ligne dans le résumé"


def test_an_unusable_run_leaves_the_empty_database_empty(
    postgres: Postgres, raws: list[RawRun], pipeline: PipelineConfig
) -> None:
    bad = dataclasses.replace(raws[1], samples=raws[1].samples.iloc[:1], incident_laps=frozenset())
    with pytest.raises(Exception, match="moins de deux échantillons"):
        ingest(ListSource([raws[0], bad]), pipeline, _url(postgres))
    assert all(_count(postgres, t) == 0 for t in TABLE_NAMES)


def test_an_empty_source_is_refused(postgres: Postgres, pipeline: PipelineConfig) -> None:
    with pytest.raises(IngestError, match="aucun run"):
        ingest(ListSource([]), pipeline, _url(postgres))
    assert _count(postgres, "dataset_info") == 0


def test_a_reused_identifier_with_other_content_is_refused(
    postgres: Postgres, raws: list[RawRun], pipeline: PipelineConfig
) -> None:
    other = dataclasses.replace(
        raws[1], circuit=dataclasses.replace(raws[0].circuit, name="Circuit Autre")
    )
    with pytest.raises(IngestError, match="réutilisé avec un contenu différent") as error:
        ingest(ListSource([raws[0], other]), pipeline, _url(postgres))
    assert "Circuit Autre" not in str(error.value)


def test_unknown_metadata_is_stored_as_null_never_as_a_plausible_value(
    postgres: Postgres, raws: list[RawRun], pipeline: PipelineConfig
) -> None:
    unknown = dataclasses.replace(
        raws[0],
        run_date=None,
        track_temp_c=None,
        air_temp_c=None,
        circuit=dataclasses.replace(raws[0].circuit, direction=None),
    )
    ingest(ListSource([unknown]), pipeline, _url(postgres))
    with postgres.connect(TELEMETRY_READER) as conn:
        run = conn.execute(
            "SELECT run_date, track_temp_c, air_temp_c FROM telemetry.run"
        ).fetchall()
        direction = conn.execute("SELECT direction FROM telemetry.circuit").fetchall()
    assert run == [(None, None, None)] and direction == [(None,)]


def test_the_reader_role_cannot_ingest(postgres: Postgres, pipeline: PipelineConfig) -> None:
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        ingest(ListSource([]), pipeline, postgres.url(TELEMETRY_READER))


# --- Ligne de commande -------------------------------------------------------------------


def _write_config(tmp_path: Path) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(small_dict(seed=5)), encoding="utf-8")
    return path


def _cli(argv: list[str]) -> tuple[int, str]:
    out = io.StringIO()
    return ingest_cli.main(argv, out), out.getvalue()


def test_cli_ingests_then_skips_with_if_empty(
    postgres: Postgres, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MIGRATIONS_DATABASE_URL", _url(postgres))
    config = str(_write_config(tmp_path))
    code, text = _cli(["synthetic", "--config", config, "--if-empty"])
    assert code == 0 and "terminée" in text and "tyre_sample :" in text
    runs = _count(postgres, "run")
    assert runs > 0

    code, text = _cli(["synthetic", "--config", config, "--if-empty"])
    assert code == 0 and "déjà ingérée" in text and _count(postgres, "run") == runs


def test_cli_reports_a_database_error_without_any_value(
    postgres: Postgres, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MIGRATIONS_DATABASE_URL", postgres.url(TELEMETRY_READER))
    code, text = _cli(["synthetic", "--config", str(_write_config(tmp_path))])
    assert code == 1 and "ReadOnlySqlTransaction" in text and "rien n'a été inséré" in text
    assert "reader-test-pwd" not in text


def test_cli_real_data_is_refused_with_an_unauthorized_provider_before_any_file_access(
    postgres: Postgres, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MIGRATIONS_DATABASE_URL", _url(postgres))
    monkeypatch.setenv("DATABASE_URL", postgres.url(TELEMETRY_READER))
    monkeypatch.setenv("REQUIRE_REAL_DATA_ALLOWED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "mistral")
    monkeypatch.setenv("MISTRAL_API_KEY", "sk-test")
    monkeypatch.setenv("MISTRAL_MODEL", "mistral-small-latest")
    code, text = _cli(["real", "--dir", str(tmp_path / "absent")])
    assert code == 1 and "ollama ou azure_openai" in text
    assert "illisible" not in text, "refusé avant de toucher au disque"
    assert "sk-test" not in text
    assert _count(postgres, "dataset_info") == 0


def test_cli_real_data_is_refused_outside_the_real_data_stack(
    postgres: Postgres, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fournisseur autorisé, mais sans le marqueur de la pile réelle (cas d'une commande lancée
    depuis l'hôte, qui lirait `.env` et viserait la base de développement) : refus, avant tout
    accès aux fichiers ou à la base."""
    monkeypatch.setenv("MIGRATIONS_DATABASE_URL", _url(postgres))
    monkeypatch.setenv("DATABASE_URL", postgres.url(TELEMETRY_READER))
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://localhost:11434")
    monkeypatch.setenv("OLLAMA_MODEL", "modele-test")
    code, text = _cli(["real", "--dir", str(tmp_path / "absent")])
    assert code == 1 and "hors de la pile « données réelles »" in text
    assert "illisible" not in text, "refusé avant de toucher au disque"
    assert _count(postgres, "dataset_info") == 0


class _FailingSource:
    """Source qui échoue avec un message contenant une valeur (comme pandas ou pyarrow)."""

    kind: SourceKind = "synthetic"

    def __init__(self, error: Exception) -> None:
        self._error = error

    def iter_runs(self) -> Iterator[RawRun]:
        raise self._error


@pytest.mark.parametrize("error_type", [ValueError, KeyError, TypeError, RuntimeError])
def test_cli_reports_an_unexpected_error_by_its_type_only(
    postgres: Postgres,
    pipeline: PipelineConfig,
    monkeypatch: pytest.MonkeyPatch,
    error_type: type[Exception],
) -> None:
    sentinel = "SENTINELLE-colonne_source-42.17"
    monkeypatch.setenv("MIGRATIONS_DATABASE_URL", _url(postgres))
    monkeypatch.setattr(
        ingest_cli,
        "_build_source",
        lambda args: (_FailingSource(error_type(sentinel)), pipeline),
    )
    code, text = _cli(["synthetic"])
    assert code == 1
    assert f"erreur inattendue ({error_type.__name__})" in text
    assert sentinel not in text
    assert _count(postgres, "dataset_info") == 0

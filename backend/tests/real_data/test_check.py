"""Commande `real_data check` : sans valeur, sans nom, hors ligne, sans insertion."""

import io
import os
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest
from fixtures.real_files import ALIASES, CIRCUIT_ALIAS, MARKER, source_column, write_dataset

from race_telemetry_agent.real_data import check
from race_telemetry_agent.real_data.reader import RealRunReader


def _run(directory: Path) -> tuple[int, str]:
    out = io.StringIO()
    code = check.run_check(directory, out)
    return code, out.getvalue()


def test_check_reports_only_counts_on_a_valid_dataset(tmp_path: Path) -> None:
    write_dataset(tmp_path)
    code, text = _run(tmp_path)
    assert code == 0
    assert "Runs lus : 2 sur 2" in text
    assert "Tours : 8" in text
    assert "Échantillons source : " in text and "Échantillons à 10 Hz : " in text
    assert "Erreurs : 0" in text
    assert "Rien n'a été inséré en base." in text
    for name in ("t_lap_s", "distance_m", "speed_kph", "temp_c", "pressure_bar", "slip_ratio"):
        assert f"  {name} : " in text
    assert MARKER not in text.lower(), "ni colonne source, ni alias, ni nom de fichier"


def test_check_counts_gaps_and_interpolated_values(tmp_path: Path) -> None:
    def edit(_: int, frame: pd.DataFrame) -> pd.DataFrame:
        frame.loc[500:501, source_column("speed_kph")] = float("nan")
        frame.loc[10:19, source_column("temp_c", "FL")] = float("nan")
        return frame

    write_dataset(tmp_path, run_ids=(7,), max_fill=3, edit=edit)
    code, text = _run(tmp_path)
    assert code == 0
    assert "  speed_kph : 2\n" in text  # trous à la source
    assert "  temp_c : 10\n" in text
    assert text.count("  speed_kph : 2\n") == 2, (
        "une fois comme trou, une fois comme valeur comblée"
    )
    # 10 trous à 100 Hz : un seul tombe sur un point conservé à 10 Hz
    assert "  temp_c : 1 (" in text


def test_check_lists_errors_in_the_usual_format_and_keeps_going(tmp_path: Path) -> None:
    def edit(run_id: int, frame: pd.DataFrame) -> pd.DataFrame:
        if run_id == 7:
            frame.loc[500, source_column("speed_kph")] = float("nan")  # trou, non toléré
            frame.loc[600, source_column("pressure_bar", "FR")] = 987654321.0  # marqueur
        return frame

    write_dataset(tmp_path, edit=edit)
    code, text = _run(tmp_path)
    assert code == 1
    assert "Runs lus : 1 sur 2" in text and "Erreurs : 1" in text
    assert "  run 7" in text
    assert "987654321" not in text and MARKER not in text.lower()


def test_check_lists_every_faulty_lap_of_a_run(tmp_path: Path) -> None:
    def edit(_: int, frame: pd.DataFrame) -> pd.DataFrame:
        starts = (frame[source_column("t_lap_s")].to_numpy() == 0.0).nonzero()[0]
        # un échantillon manquant dans chacun des trois premiers tours
        return frame.drop(index=[int(i) + 20 for i in starts[:3]]).reset_index(drop=True)

    write_dataset(tmp_path, run_ids=(7,), edit=edit)
    code, text = _run(tmp_path)
    assert code == 1 and "Erreurs : 3" in text
    for lap in (1, 2, 3):
        assert f"run 7, tour {lap} : temps au tour incohérent" in text


def test_check_reports_unreadable_descriptions_without_traceback(tmp_path: Path) -> None:
    write_dataset(tmp_path, run_ids=(7,))
    (tmp_path / "mapping.yaml").write_text("version: 2\n", encoding="utf-8")
    code, text = _run(tmp_path)
    assert code == 1 and text.startswith("Erreur : mapping : ")
    assert MARKER not in text.lower() and "Traceback" not in text


def test_unexpected_exception_is_reported_by_type_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_dataset(tmp_path, run_ids=(7,))

    def boom(*_: object, **__: object) -> None:
        raise RuntimeError("valeur-secrete-zq 12345")

    monkeypatch.setattr(RealRunReader, "read_run", boom)
    code, text = _run(tmp_path)
    assert code == 1
    assert "run 7 : erreur inattendue (RuntimeError)" in text
    assert "secrete" not in text and "12345" not in text


def test_check_never_writes_to_the_data_directory(tmp_path: Path) -> None:
    write_dataset(tmp_path, run_ids=(7,))
    before = sorted(p.name for p in tmp_path.iterdir())
    _run(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == before


def test_check_works_without_the_llm_provider_or_a_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Hors ligne : aucune variable d'environnement de l'application n'est nécessaire."""
    for name in ("LLM_PROVIDER", "DATABASE_URL", "MISTRAL_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    write_dataset(tmp_path, run_ids=(7,))
    assert _run(tmp_path)[0] == 0


FORBIDDEN = (
    "race_telemetry_agent.config",
    "race_telemetry_agent.db.engine",
    "race_telemetry_agent.db.migrate",
    "race_telemetry_agent.db.bootstrap",
    "race_telemetry_agent.main",
    "race_telemetry_agent.api",
    "race_telemetry_agent.services",
    "psycopg",
    "psycopg_pool",
    "asyncpg",
    "alembic",
    "sqlalchemy.ext.asyncio",
    "fastapi",
    "httpx",
    "langchain",
    "langchain_core",
    "langgraph",
    "mistralai",
    "openai",
    "ollama",
)


def test_check_imports_neither_an_llm_client_nor_the_database_layer() -> None:
    code = (
        "import sys\n"
        "import race_telemetry_agent.real_data.check, race_telemetry_agent.real_data\n"
        f"forbidden = {FORBIDDEN!r}\n"
        "loaded = sorted(m for m in sys.modules "
        "if any(m == f or m.startswith(f + '.') for f in forbidden))\n"
        "print(','.join(loaded))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "", f"modules interdits chargés : {result.stdout.strip()}"


def test_cli_entry_point_runs_as_a_module(tmp_path: Path) -> None:
    write_dataset(tmp_path, run_ids=(7,))
    result = subprocess.run(
        [sys.executable, "-m", "race_telemetry_agent.real_data", "check", "--dir", str(tmp_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    assert result.returncode == 0, result.stderr
    assert "Runs lus : 1 sur 1" in result.stdout
    assert MARKER not in result.stdout.lower() + result.stderr.lower()
    assert ALIASES["driver"] not in result.stdout and CIRCUIT_ALIAS not in result.stdout

"""Tests unitaires (sans base) de l'amorçage et du module de migrations."""

from pathlib import Path
from typing import Any

import pytest
from alembic import command as alembic_command
from alembic.config import Config
from pydantic import ValidationError

from race_telemetry_agent.db import bootstrap, migrate
from race_telemetry_agent.db.schema import TABLE_NAMES

SECRET = "pwd-NE-DOIT-JAMAIS-FUIR-1"


def _bootstrap_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOOTSTRAP_DATABASE_URL", "postgresql+psycopg://admin:x@localhost/db")
    monkeypatch.setenv("TELEMETRY_OWNER_PASSWORD", SECRET)
    monkeypatch.setenv("TELEMETRY_READER_PASSWORD", "it's-a-reader-pwd")
    monkeypatch.setenv("AGENT_STATE_WRITER_PASSWORD", "writer-pwd-123")


# --- Schéma --------------------------------------------------------------------------


def test_schema_declares_the_expected_tables() -> None:
    assert set(TABLE_NAMES) == {
        "team",
        "driver",
        "car",
        "circuit",
        "run",
        "lap",
        "sample",
        "tyre_sample",
        "lap_sector",
        "tyre_lap",
        "dataset_info",
    }


# --- Amorçage ------------------------------------------------------------------------


def test_bootstrap_settings_require_every_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BOOTSTRAP_DATABASE_URL", "postgresql+psycopg://admin:x@localhost/db")
    monkeypatch.setenv("TELEMETRY_OWNER_PASSWORD", SECRET)
    with pytest.raises(ValidationError) as exc_info:
        bootstrap.BootstrapSettings(_env_file=None)
    missing = {err["loc"][0] for err in exc_info.value.errors()}
    assert missing == {"telemetry_reader_password", "agent_state_writer_password"}


def test_bootstrap_settings_reject_short_password_without_showing_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _bootstrap_env(monkeypatch)
    monkeypatch.setenv("TELEMETRY_READER_PASSWORD", "court")
    with pytest.raises(ValidationError) as exc_info:
        bootstrap.BootstrapSettings(_env_file=None)
    assert "court" not in str(exc_info.value)


def test_bootstrap_statements_escape_passwords(monkeypatch: pytest.MonkeyPatch) -> None:
    _bootstrap_env(monkeypatch)
    settings = bootstrap.BootstrapSettings(_env_file=None)
    rendered = [s.as_string(None) for s in bootstrap.build_statements(settings)]

    # Apostrophe doublée par psycopg : pas d'injection possible via le mot de passe.
    assert any("PASSWORD 'it''s-a-reader-pwd'" in s for s in rendered)
    assert any(
        'ALTER ROLE "telemetry_reader" SET "statement_timeout" = \'5000ms\'' in s for s in rendered
    )
    assert "REVOKE CREATE ON SCHEMA public FROM PUBLIC" in rendered


def test_to_libpq_url_drops_the_driver() -> None:
    assert (
        bootstrap.to_libpq_url("postgresql+psycopg://u:p%40ss@h:5432/db")
        == "postgresql://u:p%40ss@h:5432/db"
    )


def test_bootstrap_main_reports_invalid_config_without_secrets(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("TELEMETRY_OWNER_PASSWORD", SECRET)
    assert bootstrap.main() == 2
    err = capsys.readouterr().err
    assert "bootstrap_database_url" in err
    assert SECRET not in err


def test_bootstrap_main_runs_with_valid_config(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _bootstrap_env(monkeypatch)
    received: list[bootstrap.BootstrapSettings] = []
    monkeypatch.setattr(bootstrap, "run_bootstrap", received.append)

    assert bootstrap.main() == 0
    assert len(received) == 1
    assert SECRET not in capsys.readouterr().out


# --- Migrations ----------------------------------------------------------------------


def test_make_config_keeps_url_out_of_ini_options() -> None:
    config = migrate.make_config("postgresql+psycopg://o:p%ss@h/db")
    assert config.attributes["database_url"] == "postgresql+psycopg://o:p%ss@h/db"
    assert config.get_main_option("sqlalchemy.url") is None
    assert Path(str(config.get_main_option("script_location"))) == migrate.MIGRATIONS_DIR


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["upgrade"], ("upgrade", ("head",), {})),
        (["upgrade", "0002"], ("upgrade", ("0002",), {})),
        (["downgrade", "base"], ("downgrade", ("base",), {})),
        (["current"], ("current", (), {})),
        (["history"], ("history", (), {})),
        (
            ["revision", "-m", "ajout", "--autogenerate", "--rev-id", "0003"],
            ("revision", (), {"message": "ajout", "autogenerate": True, "rev_id": "0003"}),
        ),
    ],
)
def test_migrate_dispatches_to_alembic(
    monkeypatch: pytest.MonkeyPatch,
    argv: list[str],
    expected: tuple[str, tuple[Any, ...], dict[str, Any]],
) -> None:
    calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
    for name in ("upgrade", "downgrade", "current", "history", "revision"):
        monkeypatch.setattr(
            alembic_command,
            name,
            lambda _cfg, *a, _n=name, **kw: calls.append((_n, a, kw)),
        )
    assert migrate.run(argv) == 0
    assert calls == [expected]


def test_migrate_revision_creates_numbered_file(tmp_path: Path) -> None:
    """Création d'une révision sans base : fichier `0004_<slug>.py` chaîné à 0003."""
    import shutil

    scripts = tmp_path / "migrations"
    shutil.copytree(migrate.MIGRATIONS_DIR, scripts, ignore=shutil.ignore_patterns("__pycache__"))
    config = Config()
    config.set_main_option("script_location", str(scripts))
    config.set_main_option("file_template", "%%(rev)s_%%(slug)s")

    assert migrate.run(["revision", "-m", "ajout colonne", "--rev-id", "0004"], config) == 0

    content = (scripts / "versions" / "0004_ajout_colonne.py").read_text(encoding="utf-8")
    assert "revision: str = '0004'" in content
    assert "down_revision: str | None = '0003'" in content


def test_migrate_main_reports_missing_url(capsys: pytest.CaptureFixture[str]) -> None:
    assert migrate.main(["upgrade"]) == 2
    assert "migrations_database_url" in capsys.readouterr().err


def test_migrate_requires_an_action() -> None:
    with pytest.raises(SystemExit):
        migrate.run([])

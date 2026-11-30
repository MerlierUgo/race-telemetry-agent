"""Empreinte de référence des données générées, et ligne de commande du générateur."""

from pathlib import Path

import pytest

from race_telemetry_agent.synthetic import generate, load_config
from race_telemetry_agent.synthetic.__main__ import main
from race_telemetry_agent.synthetic.export import (
    UPDATE_COMMAND,
    changed_files,
    fingerprint,
    mismatch_message,
    render_csv,
)

SYNTHETIC_DIR = Path(__file__).resolve().parents[2] / "data" / "synthetic"
CONFIG_PATH = SYNTHETIC_DIR / "config.yaml"
REFERENCE_PATH = SYNTHETIC_DIR / "fingerprint.txt"


def test_generated_data_matches_the_committed_fingerprint() -> None:
    reference = REFERENCE_PATH.read_text(encoding="utf-8")
    current = fingerprint(render_csv(generate(load_config(CONFIG_PATH))))
    if current != reference:
        pytest.fail(mismatch_message(reference, current), pytrace=False)


def test_mismatch_message_names_changed_files_and_the_update_command() -> None:
    files = {"anomalies.csv": b"a\n", "lap.csv": b"b\n", "car.csv": b"c\n"}
    reference = fingerprint(files)
    current = fingerprint({**files, "lap.csv": b"autre\n"})

    assert changed_files(reference, current) == ["lap.csv"]
    message = mismatch_message(reference, current)
    for expected in ("lap.csv", "numpy", "anomalies.csv", "vérité terrain", UPDATE_COMMAND):
        assert expected in message
    assert "car.csv" not in message


def test_added_or_removed_file_changes_the_fingerprint() -> None:
    reference = fingerprint({"a.csv": b"1\n"})
    current = fingerprint({"b.csv": b"1\n"})
    assert changed_files(reference, current) == ["a.csv", "b.csv"]


# --- Ligne de commande ---------------------------------------------------------------


def _args(tmp_path: Path, *extra: str) -> list[str]:
    return [*extra, "--config", str(CONFIG_PATH), "--output", str(tmp_path / "out")]


def test_generate_writes_every_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(_args(tmp_path, "generate")) == 0
    written = {path.name: path.read_bytes() for path in (tmp_path / "out").iterdir()}
    data = generate(load_config(CONFIG_PATH))
    assert written == render_csv(data)
    assert f"{len(data.anomalies)} anomalies" in capsys.readouterr().out


def test_fingerprint_update_then_check(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    reference = tmp_path / "fingerprint.txt"
    check = _args(tmp_path, "fingerprint", "--reference", str(reference))

    assert main(check) == 1  # référence absente
    assert "absente" in capsys.readouterr().err

    assert main([*check, "--update"]) == 0
    assert (tmp_path / "out" / "anomalies.csv").is_file()  # CSV régénérés avec l'empreinte
    assert main(check) == 0

    reference.write_text(reference.read_text(encoding="utf-8").replace("a", "b"), "utf-8")
    assert main(check) == 1
    assert UPDATE_COMMAND in capsys.readouterr().err


def test_check_does_not_modify_anything(tmp_path: Path) -> None:
    reference = tmp_path / "fingerprint.txt"
    reference.write_text("périmée\n", encoding="utf-8")
    assert main(_args(tmp_path, "fingerprint", "--reference", str(reference))) == 1
    assert reference.read_text(encoding="utf-8") == "périmée\n"
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(
    "content", [None, "seed: [", "seed: 1\n"], ids=["absent", "yaml", "champs"]
)
def test_invalid_config_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str | None
) -> None:
    config = tmp_path / "config.yaml"
    if content is not None:
        config.write_text(content, encoding="utf-8")
    assert main(["generate", "--config", str(config), "--output", str(tmp_path / "out")]) == 2
    assert "Génération impossible" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()

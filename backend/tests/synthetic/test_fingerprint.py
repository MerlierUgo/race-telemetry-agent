"""Empreinte de référence, ligne de commande et validation de la configuration."""

from pathlib import Path
from typing import Any

import pytest
import yaml
from fixtures.synthetic_data import CONFIG_PATH, config_dict, prepare_all, small_dict
from pydantic import ValidationError

from race_telemetry_agent.synthetic import SyntheticConfig
from race_telemetry_agent.synthetic.__main__ import main
from race_telemetry_agent.synthetic.fingerprint import fingerprint

REFERENCE = CONFIG_PATH.with_name("fingerprint.txt")


def test_full_dataset_matches_the_committed_fingerprint() -> None:
    """Si ce test échoue, les données ont changé : `python -m race_telemetry_agent.synthetic
    --update`, et le consigner au journal (et refaire la vérification sous Linux)."""
    config = SyntheticConfig.model_validate(config_dict())
    assert fingerprint(prepare_all(config)) == REFERENCE.read_text(encoding="utf-8").strip()


def test_fingerprint_changes_with_the_seed_and_with_any_parameter() -> None:
    base = fingerprint(prepare_all(SyntheticConfig.model_validate(small_dict())))
    assert base == fingerprint(prepare_all(SyntheticConfig.model_validate(small_dict())))
    assert base != fingerprint(prepare_all(SyntheticConfig.model_validate(small_dict(seed=3))))
    tweaked = small_dict()
    tweaked["noise"]["temp_c"] += 0.01
    assert base != fingerprint(prepare_all(SyntheticConfig.model_validate(tweaked)))


# --- Ligne de commande ---------------------------------------------------------------------


@pytest.fixture
def small_files(tmp_path: Path) -> tuple[Path, Path]:
    config = tmp_path / "config.yaml"
    config.write_text(yaml.safe_dump(small_dict(), allow_unicode=True), encoding="utf-8")
    return config, tmp_path / "fingerprint.txt"


def test_cli_update_then_check(
    small_files: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    config, reference = small_files
    args = ["--config", str(config), "--reference", str(reference)]
    assert main([*args, "--update"]) == 0
    assert len(reference.read_text(encoding="utf-8").strip()) == 64
    assert main(args) == 0
    assert "conforme" in capsys.readouterr().out


def test_cli_reports_a_difference_a_missing_reference_and_a_bad_config(
    small_files: tuple[Path, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config, reference = small_files
    args = ["--config", str(config), "--reference", str(reference)]
    assert main(args) == 1  # référence absente
    assert "absente" in capsys.readouterr().err
    reference.write_text("0" * 64 + "\n", encoding="utf-8")
    assert main(args) == 1
    assert "diffère" in capsys.readouterr().err
    broken = tmp_path / "broken.yaml"
    broken.write_text("seed: 1\n", encoding="utf-8")
    assert main(["--config", str(broken), "--reference", str(reference)]) == 2
    assert main(["--config", str(tmp_path / "absent.yaml")]) == 2


# --- Configuration -------------------------------------------------------------------------


def _invalid(mutate: Any) -> SyntheticConfig:
    data = config_dict()
    mutate(data)
    return SyntheticConfig.model_validate(data)


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d["cars"][0].update(team_id=99), "écurie inconnue"),
        (lambda d: d["drivers"][0].update(car_id=99), "voiture inconnue"),
        (lambda d: d["drivers"][1].update(driver_id=1), "en double"),
        (lambda d: d.update(source_rate_hz=95), "multiple"),
        (lambda d: d["circuits"][0].update(sector_fractions=[0.7, 0.4]), "sector_fractions"),
        (lambda d: d["circuits"][0]["segments"][1].update(radius_m=None), "virage"),
        (lambda d: d["circuits"][0]["segments"][0].update(radius_m=50, side="left"), "virage"),
        (lambda d: d["runs"].update(laps_min=2), "greater than or equal to 3"),
        (lambda d: d["runs"].update(laps_max=2), "laps_max"),
        (lambda d: d["physics"].update(accel_mps2=0), "greater than 0"),
        (lambda d: d["noise"].update(missing_rate=1.0), "less than 1"),
        (lambda d: d.update(inconnu=1), "Extra inputs"),
        (lambda d: d["runs"]["track_temp_c"].update(min=50), "min doit"),
    ],
)
def test_invalid_configuration_is_rejected(mutate: Any, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        _invalid(mutate)

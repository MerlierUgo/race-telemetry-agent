"""`mapping.yaml` et `runs.yaml` : format, erreurs sans valeur ni nom, identifiants."""

from collections.abc import Callable
from pathlib import Path
from typing import get_args

import pytest
from fixtures.real_files import CIRCUIT_ALIAS, MARKER, mapping_text, runs_text

from race_telemetry_agent.db.schema import DIRECTIONS, LAP_STATUSES
from race_telemetry_agent.real_data import RealDataError
from race_telemetry_agent.real_data.mapping import load_mapping
from race_telemetry_agent.real_data.runs import Direction, LapStatus, load_runs
from race_telemetry_agent.real_data.units import UNITS


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_example_mapping_and_runs_are_valid(tmp_path: Path) -> None:
    mapping = load_mapping(_write(tmp_path, "mapping.yaml", mapping_text(max_fill=3)))
    assert mapping.gaps.max_fill_samples == 3
    assert mapping.pipeline_config().slip_ratio_min_speed_kph == 10
    runs = load_runs(_write(tmp_path, "runs.yaml", runs_text((7, 8))))
    assert [r.run_id for r in runs.runs] == [7, 8]


def test_literals_match_the_database_schema() -> None:
    assert get_args(Direction) == DIRECTIONS
    assert get_args(LapStatus) == LAP_STATUSES


def test_speed_unit_ms_is_refused_as_ambiguous_but_m_s_is_accepted(tmp_path: Path) -> None:
    text = mapping_text()
    assert "unit: m_s" in text
    load_mapping(_write(tmp_path, "mapping.yaml", text))
    assert "ms" in UNITS["t_lap_s"], "ms = millisecondes, pour le temps seulement"
    assert "ms" not in UNITS["speed_kph"]
    with pytest.raises(RealDataError, match="speed_kph : unité attendue parmi kph, m_s, mph"):
        load_mapping(_write(tmp_path, "mapping.yaml", text.replace("unit: m_s", "unit: ms")))


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("version: 1", "version: 2", "version"),
        ("    column: zq_vit\n", "", "channels.speed_kph.column : Field required"),
        ("      RR: zq_temp_RR\n", "", "channels.temp_c.columns.RR : Field required"),
        ("sample_rate_hz: 100", "sample_rate_hz: 95", "multiple entier"),
        ("max_fill_samples: 0", "max_fill_samples: -1", "gaps.max_fill_samples"),
        ("pipeline:", "supplement: 1\npipeline:", "<clé> : Extra inputs"),
    ],
)
def test_invalid_mapping_names_the_field_only(
    tmp_path: Path, old: str, new: str, expected: str
) -> None:
    text = mapping_text()
    assert old in text
    with pytest.raises(RealDataError, match=expected) as error:
        load_mapping(_write(tmp_path, "mapping.yaml", text.replace(old, new, 1)))
    assert MARKER not in str(error.value), "aucun nom de colonne source dans l'erreur"


def test_valid_range_is_optional_ordered_and_never_echoed(tmp_path: Path) -> None:
    ok = mapping_text(temp_valid="{min: 5, max: 200}")
    assert load_mapping(_write(tmp_path, "mapping.yaml", ok)).channels.temp_c.valid is not None
    only_max = mapping_text(temp_valid="{max: 200}")
    load_mapping(_write(tmp_path, "mapping.yaml", only_max))
    for bad, message in (("{min: 300, max: 200}", "min"), ("{}", "obligatoire")):
        with pytest.raises(RealDataError, match=message) as error:
            load_mapping(_write(tmp_path, "mapping.yaml", mapping_text(temp_valid=bad)))
        assert "300" not in str(error.value)


def test_yaml_syntax_error_cites_a_line_but_no_content(tmp_path: Path) -> None:
    path = _write(tmp_path, "mapping.yaml", "version: 1\nsecret_zq: [unclosed\n")
    with pytest.raises(RealDataError, match=r"mapping : YAML invalide \(ligne \d+\)") as error:
        load_mapping(path)
    assert "secret_zq" not in str(error.value)


def test_missing_file_error_names_neither_path_nor_system_message(tmp_path: Path) -> None:
    with pytest.raises(RealDataError, match="runs : fichier illisible ou absent") as error:
        load_runs(tmp_path / "dossier_zq" / "runs.yaml")
    assert MARKER not in str(error.value)


@pytest.mark.parametrize(
    ("edit", "expected"),
    [
        (lambda t: t.replace(f"circuit: {CIRCUIT_ALIAS}", "circuit: Autre-Zq"), "circuit inconnu"),
        (lambda t: t.replace("run_id: 8", "run_id: 7"), "run_id en double"),
        (lambda t: t.replace("fichier_zq_8", "fichier_zq_7"), "`file` en double"),
        (lambda t: t.replace("fichier_zq_8", "../hors_zq"), "chemin relatif"),
        (lambda t: t.replace("fichier_zq_8", "C:/hors_zq"), "chemin relatif"),
        (lambda t: t.replace("direction: clockwise", "direction: est"), "circuits.<clé>.direction"),
        (lambda t: t.replace("length_m: 1000", "length_m: -5"), "length_m"),
        (lambda t: t.replace("date: 2025-03-01", "date: pas-une-date-zq"), "date"),
    ],
)
def test_invalid_runs_are_refused_without_values_or_aliases(
    tmp_path: Path, edit: Callable[[str], str], expected: str
) -> None:
    text = runs_text((7, 8))
    edited = edit(text)
    assert edited != text
    with pytest.raises(RealDataError, match=expected) as error:
        load_runs(_write(tmp_path, "runs.yaml", edited))
    message = str(error.value).lower()
    assert MARKER not in message, "ni alias, ni nom de fichier, ni valeur dans l'erreur"
    assert "-5" not in message and "est" not in message.split(" : ", 1)[-1].split()


def test_orphan_circuit_key_and_car_in_two_teams_are_refused(tmp_path: Path) -> None:
    orphan = runs_text((7,)).replace(
        "runs:",
        "  Orphelin-Zq:\n    length_m: 900\n    direction: clockwise\n"
        "    sector1_end_m: 300\n    sector2_end_m: 600\nruns:",
    )
    with pytest.raises(RealDataError, match="clé orpheline") as error:
        load_runs(_write(tmp_path, "runs.yaml", orphan))
    assert "Orphelin" not in str(error.value)
    two_teams = runs_text((7, 8)).replace("Alias-Zq-Ecurie", "Alias-Zq-Autre", 1)
    with pytest.raises(RealDataError, match="deux écuries"):
        load_runs(_write(tmp_path, "runs.yaml", two_teams))


def test_ids_follow_the_alphabetical_rank_of_aliases_not_the_run_order(tmp_path: Path) -> None:
    text = (
        runs_text((7, 8))
        .replace("Alias-Zq-Pilote", "Pilote-B", 1)
        .replace("Alias-Zq-Pilote", "Pilote-A", 1)
    )
    ids = load_runs(_write(tmp_path, "runs.yaml", text)).ids()
    assert ids.driver == {"Pilote-A": 1, "Pilote-B": 2}
    assert ids.circuit == {CIRCUIT_ALIAS: 1}

import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from build_report import build_report, history_columns, load_history, load_journal, main

NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)


@pytest.fixture
def docs(tmp_path: Path) -> Path:
    (tmp_path / "journal").mkdir()
    (tmp_path / "metrics").mkdir()
    (tmp_path / "metrics" / "history.json").write_text("[]", encoding="utf-8")
    return tmp_path


def _write_entry(docs: Path, name: str, content: str) -> None:
    (docs / "journal" / name).write_text(content, encoding="utf-8")


def test_empty_docs_render_placeholders(docs: Path) -> None:
    output = build_report(docs, docs / "report" / "index.html", now=NOW)

    html = output.read_text(encoding="utf-8")
    assert html.startswith("<!doctype html>")
    assert "Aucune entrée de journal" in html
    assert "Aucune métrique" in html
    assert "2026-11-26 12:00 UTC" in html


def test_missing_sources_are_treated_as_empty(tmp_path: Path) -> None:
    assert load_journal(tmp_path / "journal") == []
    assert load_history(tmp_path / "metrics" / "history.json") == []


def test_journal_entries_are_parsed_and_sorted(docs: Path) -> None:
    _write_entry(docs, "2026-12-03-etape-02-donnees.md", "# Données synthétiques\n\nTexte.")
    _write_entry(docs, "2026-11-26-etape-01-squelette.md", "## Résumé\n\nSans titre H1.")

    entries = load_journal(docs / "journal")

    assert [e.step for e in entries] == [1, 2]
    assert entries[0].date == date(2026, 11, 26)
    assert entries[0].title == "Squelette"  # repli sur le slug
    assert entries[1].title == "Données synthétiques"
    assert "<h1>" not in entries[1].html  # H1 retiré du corps


def test_markdown_is_rendered_and_raw_html_escaped(docs: Path) -> None:
    _write_entry(
        docs,
        "2026-11-26-etape-01-squelette.md",
        "# Squelette\n\n- **gras**\n\n<script>alert(1)</script>\n",
    )

    html = build_report(docs, docs / "out.html", now=NOW).read_text(encoding="utf-8")

    assert "<strong>gras</strong>" in html
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html
    assert 'id="etape-1"' in html


def test_invalid_journal_filename_fails(docs: Path) -> None:
    _write_entry(docs, "notes-diverses.md", "# x")

    with pytest.raises(ValueError, match="AAAA-MM-JJ-etape-NN"):
        load_journal(docs / "journal")


def test_history_is_rendered_as_table(docs: Path) -> None:
    history = [
        {"date": "2026-11-26", "step": 1, "tests": 27, "coverage": 100.0},
        {"date": "2026-12-03", "step": 2, "tests": 40, "eval_score": 0.8},
    ]
    (docs / "metrics" / "history.json").write_text(json.dumps(history), encoding="utf-8")

    html = build_report(docs, docs / "out.html", now=NOW).read_text(encoding="utf-8")

    assert history_columns(history) == ["date", "step", "tests", "coverage", "eval_score"]
    assert '<th scope="col">eval_score</th>' in html
    assert "<td>27</td>" in html
    assert "<td>—</td>" in html  # valeur absente


@pytest.mark.parametrize("content", ['{"a": 1}', "[1, 2]"])
def test_invalid_history_fails(docs: Path, content: str) -> None:
    (docs / "metrics" / "history.json").write_text(content, encoding="utf-8")

    with pytest.raises(ValueError, match="liste d'objets"):
        load_history(docs / "metrics" / "history.json")


def test_cli_writes_default_output(docs: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--docs-dir", str(docs)]) == 0

    assert (docs / "report" / "index.html").is_file()
    assert "Rapport généré" in capsys.readouterr().out

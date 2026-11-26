"""Génère le rapport de suivi : un fichier HTML autonome (docs/report/index.html).

Sources :
- docs/journal/AAAA-MM-JJ-etape-NN-<slug>.md : une entrée de journal par étape ;
- docs/metrics/history.json : liste des métriques historisées par étape.

Usage : uv run python scripts/build_report.py [--docs-dir docs] [--output docs/report/index.html]
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape
from markdown_it import MarkdownIt
from markupsafe import Markup

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
TEMPLATE_NAME = "report.html.j2"

JOURNAL_FILENAME = re.compile(
    r"^(?P<date>\d{4}-\d{2}-\d{2})-etape-(?P<step>\d+)-(?P<slug>[a-z0-9-]+)\.md$"
)
H1 = re.compile(r"^#\s+(?P<title>.+?)\s*$", re.MULTILINE)

# html=False : tout HTML brut présent dans le Markdown est échappé.
_markdown = MarkdownIt("commonmark", {"html": False}).enable("table")


@dataclass(frozen=True)
class JournalEntry:
    date: date
    step: int
    slug: str
    title: str
    html: Markup
    source: str


def parse_journal_entry(path: Path) -> JournalEntry:
    """Lit une entrée de journal ; le nom de fichier porte la date et le numéro d'étape."""
    match = JOURNAL_FILENAME.match(path.name)
    if match is None:
        raise ValueError(
            f"Nom d'entrée de journal invalide : {path.name} "
            "(attendu : AAAA-MM-JJ-etape-NN-<slug>.md)"
        )
    text = path.read_text(encoding="utf-8")
    heading = H1.search(text)
    title = heading["title"] if heading else match["slug"].replace("-", " ").capitalize()
    # Le titre est affiché séparément : on retire le H1 du corps pour ne pas le dupliquer.
    body = H1.sub("", text, count=1) if heading else text
    return JournalEntry(
        date=date.fromisoformat(match["date"]),
        step=int(match["step"]),
        slug=match["slug"],
        title=title,
        html=Markup(_markdown.render(body)),  # sûr : HTML brut désactivé (html=False)
        source=path.name,
    )


def load_journal(journal_dir: Path) -> list[JournalEntry]:
    """Charge toutes les entrées, triées par étape puis par date."""
    if not journal_dir.is_dir():
        return []
    entries = [parse_journal_entry(p) for p in sorted(journal_dir.glob("*.md"))]
    return sorted(entries, key=lambda e: (e.step, e.date))


def load_history(history_path: Path) -> list[dict[str, Any]]:
    """Charge l'historique des métriques (liste d'objets JSON)."""
    if not history_path.is_file():
        return []
    data = json.loads(history_path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        raise ValueError(f"{history_path} doit contenir une liste d'objets JSON")
    return data


def history_columns(history: list[dict[str, Any]]) -> list[str]:
    """Colonnes du tableau de métriques, dans l'ordre de première apparition."""
    columns: dict[str, None] = {}
    for item in history:
        columns.update(dict.fromkeys(item))
    return list(columns)


def render_report(
    entries: list[JournalEntry],
    history: list[dict[str, Any]],
    generated_at: datetime,
) -> str:
    env = Environment(
        loader=FileSystemLoader(TEMPLATES_DIR),
        autoescape=select_autoescape(["html", "j2"]),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    template = env.get_template(TEMPLATE_NAME)
    return template.render(
        entries=entries,
        history=history,
        columns=history_columns(history),
        generated_at=generated_at,
    )


def build_report(docs_dir: Path, output: Path, now: datetime | None = None) -> Path:
    entries = load_journal(docs_dir / "journal")
    history = load_history(docs_dir / "metrics" / "history.json")
    html = render_report(entries, history, now or datetime.now(UTC))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(html, encoding="utf-8", newline="\n")
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--docs-dir", type=Path, default=REPO_ROOT / "docs")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)

    docs_dir: Path = args.docs_dir
    output: Path = args.output or docs_dir / "report" / "index.html"
    path = build_report(docs_dir, output)
    print(f"Rapport généré : {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# ADR 0001 — Workspace uv à la racine du dépôt

- **Statut** : accepté
- **Date** : 2026-11-26
- **Étape** : V0 · étape 1

## Contexte

Le dépôt contient plusieurs morceaux de code Python : le backend (API + agent), et à terme des
scripts transverses (rapport de suivi, évaluation de l'agent, génération de données synthétiques).
La commande `/close-step` lance `uv run ruff`, `uv run mypy` et `uv run pytest` depuis la racine.
Le cadrage impose uv exclusivement et un `uv.lock` commité.

## Décision

La racine est un **workspace uv** non packagé (`package = false`) dont le backend
(`backend/`, package `race-telemetry-agent`, module `race_telemetry_agent`, disposition `src/`)
est membre.
- Un seul `uv.lock`, à la racine.
- Les dépendances de développement (ruff, mypy, pytest, pre-commit, jinja2…) sont dans le groupe `dev` de la racine.
- La configuration ruff / mypy / pytest / coverage est centralisée dans le `pyproject.toml` racine.
- Le contexte de build Docker du backend est la racine ; l'image installe uniquement le membre backend (`uv sync --frozen --no-dev --package race-telemetry-agent`).

## Conséquences

- ✅ Les commandes qualité et les scripts tournent depuis la racine, sans `cd`.
- ✅ Versions cohérentes entre backend, scripts et outils (un seul lockfile).
- ✅ Ajouter un futur membre (ex. serveur MCP en V1) se fait sans réorganiser le dépôt.
- ⚠️ Le contexte Docker étant la racine, `.dockerignore` doit exclure soigneusement `data/`, `.env`, `docs/`, etc.
- ⚠️ Tout changement de dépendance d'un membre modifie le lockfile commun : `uv lock --check` est vérifié en pre-commit.

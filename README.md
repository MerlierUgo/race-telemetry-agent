# Race Telemetry Agent

Assistant conversationnel qui répond en langage naturel, chiffres et graphiques à l'appui,
aux questions d'ingénieurs sur des données de télémétrie pneumatique de course.
100 % local (LLM open source via Ollama, PostgreSQL, FastAPI, React), conteneurisé,
pensé pour être déployé plus tard sur Azure.

> **État** : V0, étape 1 — squelette (API `/health`, page d'état, infra Docker, outillage qualité).

## Prérequis

| Outil | Rôle | Version testée |
|---|---|---|
| [Docker Desktop](https://docs.docker.com/get-docker/) (avec Compose v2) | Lance Postgres, le backend et le frontend | 29.x |
| [uv](https://docs.astral.sh/uv/) | Dépendances et commandes Python (tests, lint, scripts) | 0.10+ |
| [Ollama](https://ollama.com/) | LLM local, **sur la machine hôte** (hors Docker) | — |

Le modèle attendu est défini par `OLLAMA_MODEL` (par défaut `qwen2.5:7b`) :

```bash
ollama pull qwen2.5:7b
```

Ollama est facultatif à cette étape : s'il est arrêté, l'application démarre et `/health`
le signale comme indisponible.

## Lancement

```bash
cp .env.example .env      # facultatif : des valeurs par défaut existent
docker compose up
```

| Service | URL |
|---|---|
| Frontend (page d'état) | http://localhost:5173 |
| API — état détaillé | http://localhost:8000/health |
| API — liveness | http://localhost:8000/health/live |
| API — documentation OpenAPI | http://localhost:8000/docs |
| PostgreSQL | `localhost:5432` |

Le code backend (`backend/src`) et frontend (`frontend/`) est monté dans les conteneurs :
toute modification est rechargée à chaud.

## Commandes utiles

```bash
# Installer l'environnement Python local (crée .venv à partir de uv.lock)
uv sync

# Qualité
uv run pytest --cov             # tests + couverture
uv run ruff check .             # lint
uv run ruff format .            # formatage
uv run mypy                     # typage strict
uv run pre-commit install       # active les hooks git (une fois)
uv run pre-commit run --all-files

# Dépendances Python (jamais pip)
uv add <paquet> --package race-telemetry-agent   # dépendance du backend
uv add --dev <paquet>                            # outil de développement

# Rapport de suivi (docs/report/index.html)
uv run python scripts/build_report.py

# Docker
docker compose up -d --build    # reconstruire après un changement de dépendances Python
docker compose up -d --build -V frontend  # après un changement de package.json (-V : node_modules neuf)
docker compose run --rm --no-deps frontend npm run build  # build de production du frontend
docker compose logs -f backend  # logs JSON du backend
docker compose exec frontend npm run typecheck
docker compose down             # arrêter (les données Postgres sont conservées)
docker compose down -v          # arrêter ET supprimer le volume Postgres
```

Pour lancer le backend hors Docker (Postgres restant dans Docker) :

```bash
docker compose up -d postgres
uv run uvicorn --factory race_telemetry_agent.main:create_app --reload
```

## Configuration

Toute la configuration passe par des variables d'environnement, documentées dans
[`.env.example`](.env.example) : `DATABASE_URL`, `OLLAMA_BASE_URL`, `OLLAMA_MODEL`, `LOG_LEVEL`, etc.

**Hot reload sous Windows** : les bind mounts Docker ne propagent pas les événements fichiers,
le polling est donc activé par défaut (`WATCHFILES_FORCE_POLLING=true` pour le backend,
`VITE_USE_POLLING=true` pour le frontend). Sous WSL2, Linux ou macOS, passez-les à `false`.

## Structure

```
backend/    API FastAPI (package race_telemetry_agent) et tests
frontend/   React + Vite + TypeScript
data/       real/ (vraies données, jamais commitées) · synthetic/ (générateur) — voir data/README.md
eval/       questions d'évaluation de l'agent
scripts/    outillage (génération du rapport de suivi)
docs/       journal/ · adr/ · metrics/ · report/
```

## Données

Les vraies données ne sont **jamais** commitées : `data/real/` est exclu par `.gitignore`
et un hook pre-commit refuse tout fichier qui s'y trouverait, même ajouté avec `git add -f`.
Convention complète : [`data/README.md`](data/README.md).

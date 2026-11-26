# Squelette du projet (V0)

## Résumé

Mise en place du squelette complet : un backend FastAPI qui expose son état et celui de ses
dépendances (Postgres, Ollama), une page d'état React, et une stack Docker qui démarre en une
seule commande (`docker compose up`) avec hot reload sous Windows. L'outillage qualité (ruff,
mypy strict, pytest avec seuil de couverture, pre-commit) et le rapport de suivi sont en place
avant toute fonctionnalité métier.

## Changements

**Repo et conventions**
- Arborescence : `backend/`, `frontend/`, `data/` (`real/`, `synthetic/`), `eval/`, `scripts/`, `docs/` (`journal/`, `adr/`, `metrics/`, `report/`).
- `.gitignore`, `.gitattributes` (LF forcé), `.editorconfig`, `.dockerignore`, `.env.example` documenté.
- `data/README.md` : convention de dossiers ; `data/real/` (et l'ancien nom `data/raw/`) bloqués par `.gitignore` **et** par un hook pre-commit.
- `CLAUDE.md` mis à jour : convention `data/real/` + `data/synthetic/`, et règle des accès Postgres séparés (propriétaire, `telemetry_reader`, `agent_state_writer`).

**Backend** (`backend/src/race_telemetry_agent/`)
- `config.py` : `Settings` (pydantic-settings) — `DATABASE_URL`, `OLLAMA_BASE_URL`, `OLLAMA_MODEL`, `LOG_LEVEL`, `HEALTH_CHECK_TIMEOUT_S` (2 s). Pas de valeur par défaut pour les URLs : une variable manquante fait échouer le démarrage.
- `logging_config.py` : logs JSON via structlog, y compris ceux d'uvicorn.
- `db.py` : moteur SQLAlchemy async (psycopg 3) unique, créé au démarrage, `dispose()` à l'arrêt.
- `services/health_checks.py` : `check_postgres` (`SELECT 1`) et `check_ollama` (`GET /api/tags` + présence du modèle). Ne lèvent jamais ; durée totale bornée par `asyncio.timeout`.
- `api/health.py` : `GET /health` (état détaillé, toujours 200, `ok` | `degraded`, vérifications en parallèle) et `GET /health/live` (liveness, sans dépendance).
- `main.py` : factory `create_app()` lancée par `uvicorn --factory`.
- `Dockerfile` : build en deux étapes (`ghcr.io/astral-sh/uv:python3.13-bookworm-slim`, puis `python:3.13-slim-bookworm`), `uv sync --frozen --no-dev`, utilisateur non root, healthcheck sur `/health/live`.

**Frontend** (`frontend/`)
- React 19.3.1 + Vite 8.3.8 + TypeScript 7.0.2, versions épinglées en exact.
- Page d'état : appelle `/api/health` toutes les 10 s et affiche une carte par service.
- Graphique Plotly factice (`react-plotly.js` 4.1.0 + `plotly.js-dist-min` 4.3.0), chargé à la demande, pour valider l'intégration avant les vrais graphiques.
- Proxy Vite `/api` → backend ; polling activable (`VITE_USE_POLLING`).
- `Dockerfile` de développement (`node:22-alpine`, `npm ci`, hot reload).

**Infra** (`docker-compose.yml`)
- `postgres:16-alpine` (volume `pgdata`, healthcheck `pg_isready`), `backend` (attend Postgres sain, `--reload`, `WATCHFILES_FORCE_POLLING`), `frontend` (attend le backend sain).
- Ollama sur l'hôte via `host.docker.internal` (`extra_hosts: host-gateway` pour Linux).
- Valeurs par défaut partout : la stack démarre même sans `.env`.

**Qualité**
- Workspace uv à la racine (voir ADR 0001), dépendances ajoutées avec `uv add`.
- ruff (lint + format), mypy strict (plugin pydantic), pytest + pytest-cov (`fail_under = 80`), tests async via le plugin anyio.
- pre-commit : hooks standards, ruff/mypy/`uv lock --check` en local via `uv run`, `forbid-real-data`. `CLAUDE.md` et `.claude/` sont exclus des hooks qui réécrivent les fichiers.

**Rapport de suivi**
- `scripts/build_report.py` + `scripts/templates/report.html.j2` : HTML autonome (CSS intégré) généré à partir de `docs/journal/*.md` (markdown-it-py, HTML brut échappé) et de `docs/metrics/history.json`.

## Décisions et alternatives écartées

| Décision | Alternative écartée | Raison |
|---|---|---|
| Workspace uv à la racine, backend membre | Projet uv autonome dans `backend/` | Un seul `uv.lock`, commandes qualité et scripts lancés depuis la racine (ADR 0001). |
| `/health` toujours 200 + `/health/live` séparé | 503 si une dépendance est en panne | La page d'état doit afficher la panne ; le healthcheck Docker ne doit pas redémarrer l'API parce qu'Ollama est éteint. |
| `asyncio.timeout` global en plus du timeout httpx | Timeout httpx seul | Le timeout httpx s'applique phase par phase : une réponse lente pourrait dépasser 2 s au total. |
| Moteur SQLAlchemy créé dans le lifespan | Moteur créé à chaque `/health` | Pool réutilisé. Le checkpointer et les outils de données auront des accès séparés (voir étape 2). |
| psycopg 3 | asyncpg | Même driver que le checkpointer Postgres de LangGraph. |
| structlog | python-json-logger | Contexte lié (`request_id` plus tard) et rendu JSON des logs uvicorn. |
| `plotly.js-dist-min` + factory, import paresseux | `plotly.js` compilé par Vite | Évite de reconstruire plotly depuis ses sources ; ne bloque pas le premier affichage. |
| Vite 8 / TS 7 (versions actuelles) | Vite 7 / TS 5 du plan initial | Validé a posteriori ; le build passe. Règle désormais : tout saut de majeure est proposé avant d'être appliqué. |
| Tests via `httpx.AsyncClient` + `ASGITransport` + anyio | `TestClient` Starlette, pytest-asyncio | Avertissement de dépréciation de `TestClient` ; anyio est déjà présent (FastAPI). |
| Seuil de couverture 80 % | Seuil plus élevé | Garde-fou réaliste quand l'agent arrivera, sans pousser vers des tests de remplissage. |
| `docs/report/index.html` commité | Fichier ignoré | Rapport visible directement sur GitHub (projet portfolio). |

## Tests ajoutés

39 tests, couverture 98,7 % (seuil 80 %).
- `backend/tests/test_config.py` (11) : chargement depuis l'environnement et `.env`, priorité de l'environnement sur `.env`, valeur par défaut de `LOG_LEVEL`, variables manquantes ou invalides, cache.
- `backend/tests/test_health.py` (19) :
  - `/health/live` sans dépendance ;
  - `/health` à l'état `ok` et `degraded` (toujours 200) ;
  - `/health` répond en ~1 × timeout quand Postgres **et** Ollama bloquent 30 s ;
  - timeout par défaut à 2 s ;
  - `dispose()` du moteur appelé à l'arrêt ;
  - `check_ollama` (modèle présent ou absent, tag `:latest`, erreur HTTP, injoignable, durée totale bornée) ;
  - `check_postgres` (ok, erreur, timeout).
- `scripts/tests/test_build_report.py` (9) : rapport vide, sources absentes, tri et titres du journal, rendu Markdown et échappement du HTML brut, nom de fichier invalide, tableau de métriques, historique invalide, CLI.

Vérifications manuelles : `docker compose up` depuis zéro (3 services, healthchecks verts), hot reload backend et frontend, `npm run build`, hook `forbid-real-data` déclenché par `git add -f`.

## Limites connues et prochaine étape

- **Ollama** n'est pas installé sur le poste de développement : `/health` renvoie `degraded`. Le chemin `ok` n'est testé qu'avec des doublures.
- **Plotly** : le chunk pèse 4,6 Mo (1,4 Mo en gzip), d'où un avertissement de taille au build. À réduire plus tard avec un bundle Plotly sur mesure (traces utilisées seulement).
- **Rendu visuel** de la page d'état non vérifié automatiquement (pas de test frontend ni de test E2E).
- **Typecheck du frontend** absent de pre-commit (Node local 20.11 trop ancien) ; il se lance dans le conteneur.
- **Base de données** : un seul utilisateur Postgres ; l'utilisateur en lecture seule viendra avec la base métier.
- **Dépendances front** : après un changement de `package.json`, il faut `docker compose up -d --build -V frontend` (volume anonyme `node_modules`).

**Prochaine étape (V0 · étape 2)** : jeu de données synthétique (générateur à graine fixe, même schéma que les données réelles), interface `DataSource`, schéma Postgres avec migrations Alembic et ingestion.

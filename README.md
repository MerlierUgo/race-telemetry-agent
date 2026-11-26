# Race Telemetry Agent

Assistant conversationnel qui répond en langage naturel, chiffres et graphiques à l'appui,
aux questions d'ingénieurs sur des données de télémétrie pneumatique de course.
Conteneurisé (PostgreSQL, FastAPI, React), LLM configurable (Mistral, Ollama ou Azure OpenAI),
pensé pour être déployé plus tard sur Azure.

> **État** : V0, étape 1 — squelette (API `/health`, page d'état, infra Docker, outillage qualité).

## Prérequis

| Outil | Rôle | Version testée |
|---|---|---|
| [Docker Desktop](https://docs.docker.com/get-docker/) (avec Compose v2) | Lance Postgres, le backend, le frontend (et Ollama en option) | 29.x |
| [uv](https://docs.astral.sh/uv/) | Dépendances et commandes Python (tests, lint, scripts) | 0.10+ |
| Clé API [Mistral](https://console.mistral.ai/) | LLM de développement (fournisseur par défaut) | plan « Experiment » |

## Fournisseur LLM

Le fournisseur est choisi par `LLM_PROVIDER` dans `.env` ; seules ses propres variables sont
obligatoires (voir [`.env.example`](.env.example)).

| `LLM_PROVIDER` | Usage | Variables obligatoires | Données réelles |
|---|---|---|---|
| `mistral` (défaut) | Développement | `MISTRAL_API_KEY`, `MISTRAL_MODEL` | ❌ interdites |
| `ollama` | Local, optionnel (profil Docker `llm`) | `OLLAMA_BASE_URL`, `OLLAMA_MODEL` | ✅ |
| `azure_openai` | Cible de déploiement | `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_DEPLOYMENT`, `AZURE_OPENAI_API_VERSION` | ✅ |

> ⚠️ Avec le plan gratuit Mistral, les données envoyées peuvent servir à l'entraînement :
> **données synthétiques uniquement**. `RealDataSource` refuse de démarrer si `LLM_PROVIDER`
> n'est ni `ollama` ni `azure_openai`.

Les clés API ne vivent que dans `.env` (jamais commité) ; elles ne sont ni loggées ni renvoyées
par l'API. Une variable obligatoire manquante fait échouer le démarrage du backend avec un
message qui nomme la variable (sans afficher les valeurs).

**Ollama en local (optionnel)** — il tourne dans Docker, aucune installation sur la machine :

```bash
# dans .env : LLM_PROVIDER=ollama
docker compose --profile llm up -d
docker compose exec ollama ollama pull qwen2.5:7b   # une fois ; modèles conservés dans un volume
```

## Lancement

```bash
cp .env.example .env      # puis renseigner MISTRAL_API_KEY
docker compose up
```

| Service | URL |
|---|---|
| Frontend (page d'état) | http://localhost:5173 |
| API — état détaillé | http://localhost:8000/health |
| API — liveness | http://localhost:8000/health/live |
| API — documentation OpenAPI | http://localhost:8000/docs |
| PostgreSQL | `localhost:5432` |

`/health` vérifie Postgres et le fournisseur LLM configuré (appel léger : liste des modèles,
sans génération). Le résultat LLM est mis en cache pour ne pas consommer le quota de l'API à
chaque rafraîchissement de la page d'état : 60 s pour un succès (`LLM_HEALTH_CACHE_TTL_S`),
10 s seulement pour un échec (`LLM_HEALTH_CACHE_FAILURE_TTL_S`), afin qu'une coupure brève
ne reste pas affichée.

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
# ⚠️ POSTGRES_USER / POSTGRES_PASSWORD ne sont appliqués qu'à la CRÉATION du volume :
# après les avoir changés dans .env, recréer le volume (down -v) ou modifier le rôle en SQL.
```

Pour lancer le backend hors Docker (Postgres restant dans Docker) :

```bash
docker compose up -d postgres
uv run uvicorn --factory race_telemetry_agent.main:create_app --reload
```

## Configuration

Toute la configuration passe par des variables d'environnement, documentées dans
[`.env.example`](.env.example) : `DATABASE_URL`, `LLM_PROVIDER` et les variables du fournisseur, `LOG_LEVEL`, etc.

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

# Race Telemetry Agent

Assistant BI conversationnel pour des ingénieurs pneumatiques et de performance : il répond en
langage naturel, chiffres vérifiés et graphiques à l'appui, à des questions sur la télémétrie de
course. Le LLM ne génère ni code ni SQL : il décrit la demande dans un manifeste structuré,
exécuté de façon déterministe.
Conteneurisé (PostgreSQL, FastAPI, React), LLM configurable (Mistral, Ollama ou Azure OpenAI),
pensé pour être déployé plus tard sur Azure.

> **État** : V0, étape 2 en cours — modèle par run (échantillons à 10 Hz), pipeline commun,
> données synthétiques, lecture des données réelles et ingestion par `COPY` en place. Clôture de
> l'étape à venir. L'agent n'est pas encore implémenté.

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
> **données synthétiques uniquement**. Les données réelles ne sont
> acceptées qu'avec `ollama` ou `azure_openai`, dans la [pile dédiée](#pile--données-réelles-).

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
cp .env.example .env      # puis renseigner MISTRAL_API_KEY et les 3 mots de passe des rôles
docker compose up
```

Au démarrage, le service ponctuel `db-init` prépare la base (voir [Base de données](#base-de-données)) :
amorçage, migrations, puis ingestion du jeu **synthétique** si la base est vide (`--if-empty` :
environ 30 s à 1 min la première fois, quelques secondes ensuite). Le backend démarre une fois
`db-init` terminé avec succès. Après une mise à jour du code qui change les dépendances
Python : `docker compose up -d --build`.

| Service | URL |
|---|---|
| Frontend (page d'état) | http://localhost:5173 |
| API — état détaillé | http://localhost:8000/health |
| API — liveness | http://localhost:8000/health/live |
| API — documentation OpenAPI | http://localhost:8000/docs |
| PostgreSQL | `127.0.0.1:5432` |

Les ports publiés sont liés à `127.0.0.1` : ces services ne sont accessibles que depuis la
machine hôte, jamais depuis le réseau. Pour s'y connecter depuis un programme, utiliser
`127.0.0.1` plutôt que `localhost` : sous Windows, `localhost` essaie d'abord `::1`, où rien
n'écoute (connexion PostgreSQL retardée jusqu'au délai d'expiration, environ 2 s en HTTP).

`/health` vérifie Postgres et le fournisseur LLM configuré (appel léger : liste des modèles,
sans génération). Le résultat LLM est mis en cache pour ne pas consommer le quota de l'API à
chaque rafraîchissement de la page d'état : 60 s pour un succès (`LLM_HEALTH_CACHE_TTL_S`),
10 s seulement pour un échec (`LLM_HEALTH_CACHE_FAILURE_TTL_S`), afin qu'une coupure brève
ne reste pas affichée.

Le code backend (`backend/src`) et frontend (`frontend/`) est monté dans les conteneurs :
toute modification est rechargée à chaud.

## Base de données

PostgreSQL 16, trois rôles applicatifs aux droits séparés (détails : [ADR 0003](docs/adr/0003-roles-et-schemas-postgres.md) ;
modèle de données : [ADR 0004](docs/adr/0004-modele-de-donnees-par-run.md)) :

| Rôle | Droits | Utilisé par |
|---|---|---|
| superutilisateur (`POSTGRES_USER`) | tout | `db-init` uniquement (amorçage) |
| `telemetry_owner` | propriétaire du schéma `telemetry` | migrations Alembic, ingestion |
| `telemetry_reader` | `SELECT` sur `telemetry`, rien d'autre | backend, requêtes de l'agent |
| `agent_state_writer` | propriétaire du schéma `agent_state` | checkpointer LangGraph (étape 3) |

À chaque `docker compose up`, `db-init` (idempotent) :
1. **amorce** la base en superutilisateur : crée les rôles s'ils manquent, réapplique leurs mots
   de passe (lus dans `.env`), crée les schémas, retire `CREATE` sur `public` ;
2. **migre** le schéma `telemetry` jusqu'à la dernière révision, en tant que `telemetry_owner` ;
3. **ingère** le jeu synthétique (`python -m race_telemetry_agent.ingest synthetic --if-empty`)
   si `dataset_info` est vide : `COPY`, une seule transaction (tout ou rien).

Les tables sont définies une seule fois, en SQLAlchemy Core, dans
[`db/schema.py`](backend/src/race_telemetry_agent/db/schema.py). Les migrations sont écrites
explicitement et un test vérifie qu'une base migrée correspond à ce module.

**Migrations** (Alembic configuré dans le code, sans `alembic.ini`) :

```bash
# Dans Docker (même configuration que db-init)
docker compose run --rm db-init python -m race_telemetry_agent.db.migrate current
docker compose run --rm db-init python -m race_telemetry_agent.db.migrate upgrade head
docker compose run --rm db-init python -m race_telemetry_agent.db.migrate downgrade base
docker compose run --rm db-init python -m race_telemetry_agent.db.migrate history

# Depuis l'hôte (MIGRATIONS_DATABASE_URL pointant sur 127.0.0.1, voir .env.example)
uv run python -m race_telemetry_agent.db.migrate upgrade head

# Nouvelle révision, après modification de db/schema.py : fichier
# backend/src/race_telemetry_agent/db/migrations/versions/0005_<message>.py, à relire
uv run python -m race_telemetry_agent.db.migrate revision -m "ajout colonne" --rev-id 0005 --autogenerate
uv run python -m race_telemetry_agent.db.migrate revision -m "migration manuelle" --rev-id 0006
```

`downgrade base` supprime les tables et les droits du lecteur, mais jamais les rôles ni les schémas.

> **Volume créé avant le modèle par run** (migration `0001`) : `db-init` échoue avec
> « Can't locate revision identified by '0001' ». Recréer la base de développement :
> `docker compose down -v` (efface tous les volumes, modèles Ollama compris), puis
> `docker compose up -d --build`. Voir l'[ADR 0004](docs/adr/0004-modele-de-donnees-par-run.md).
L'amorçage seul : `python -m race_telemetry_agent.db.bootstrap`.

**Ingestion** (rôle propriétaire, `MIGRATIONS_DATABASE_URL`) : `COPY` en une transaction,
idempotente (relancer remplace tout le contenu et redonne le même état), jamais de mélange
entre données synthétiques et réelles (`dataset_info`).

```bash
# Dans Docker : relancer l'ingestion synthétique (remplace le contenu)
docker compose run --rm db-init python -m race_telemetry_agent.ingest synthetic
# Sans effet si la base est déjà ingérée (c'est ce que fait db-init à chaque up)
docker compose run --rm db-init python -m race_telemetry_agent.ingest synthetic --if-empty
```

Le backend lit `dataset_info` au démarrage : avec un fournisseur LLM non autorisé (`mistral`),
il refuse de démarrer si la base contient des données réelles, ou si la nature des données
est illisible.

**Tests d'intégration** : ils démarrent leur propre PostgreSQL jetable (testcontainers) et
tournent **depuis l'hôte**, jamais dans le conteneur backend : aucun socket Docker n'est monté
dans un conteneur. Sans Docker, ils sont sautés.

```bash
uv run pytest -m integration        # droits des rôles, amorçage, migrations
uv run pytest -m "not integration"  # tests rapides, sans Docker
```

## Pile « données réelles »

Les données réelles ne passent **jamais** par la pile de développement : elles vivent dans un
projet compose distinct (`race-telemetry-agent-real`) avec son propre volume PostgreSQL, son
fichier d'environnement `.env.real` et des ports décalés (5433, 8001, 5174). Le backend de
cette pile exige `LLM_PROVIDER=ollama` ou `azure_openai` (`REQUIRE_REAL_DATA_ALLOWED=true`) ;
`db-init` n'y ingère rien. L'ingestion est une commande que **seul l'utilisateur** lance, à la main.

```bash
# 1. Préparer l'environnement (jamais commité) : mots de passe distincts de ceux de .env,
#    LLM_PROVIDER=ollama ou azure_openai
cp .env.real.example .env.real

# 2. Vérifier les fichiers hors ligne (ni base, ni LLM, rien n'est inséré)
uv run python -m race_telemetry_agent.real_data check

# 3. Démarrer la pile (base vide, migrée) ; ajouter --profile llm pour un Ollama dédié
docker compose -p race-telemetry-agent-real -f docker-compose.real.yml --env-file .env.real up -d

# 4. Ingérer les données réelles (data/real monté en lecture seule ; refuse tout fournisseur
#    non autorisé avant de lire un fichier ; une transaction : tout ou rien)
docker compose -p race-telemetry-agent-real -f docker-compose.real.yml --env-file .env.real   run --rm ingest

# Arrêter / supprimer cette pile (et son volume de données réelles)
docker compose -p race-telemetry-agent-real -f docker-compose.real.yml --env-file .env.real down
docker compose -p race-telemetry-agent-real -f docker-compose.real.yml --env-file .env.real down -v
```

La commande `python -m race_telemetry_agent.ingest real` refuse de s'exécuter hors de ce
service `ingest` (verrou de pile : `REQUIRE_REAL_DATA_ALLOWED=true` n'y est posé que par
`docker-compose.real.yml`) : lancée depuis l'hôte, elle lirait `.env`, donc la base de
développement. Relancer l'étape 4 remplace le contenu (même résultat). Une base ne change jamais de nature :
pour repartir de zéro, `down -v` de la pile concernée. Ollama : un volume de modèles propre à
cette pile (`--profile llm`), ou celui de la pile de développement en pointant
`OLLAMA_BASE_URL` sur `http://host.docker.internal:11434`. Conventions des fichiers :
[`data/README.md`](data/README.md).

## Commandes utiles

```bash
# Installer l'environnement Python local (crée .venv à partir de uv.lock)
uv sync

# Qualité
uv run pytest --cov             # tests + couverture (intégration comprise si Docker tourne)
uv run ruff check backend scripts    # lint
uv run ruff format backend scripts   # formatage
uv run mypy                          # typage strict (dossiers définis dans pyproject.toml)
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
# ⚠️ POSTGRES_USER / POSTGRES_PASSWORD (superutilisateur) ne sont appliqués qu'à la CRÉATION
# du volume : après les avoir changés, recréer le volume (down -v) ou modifier le rôle en SQL.
# Les mots de passe des 3 rôles applicatifs, eux, sont réappliqués à chaque `up` par db-init.
```

Pour lancer le backend hors Docker (Postgres restant dans Docker) :

```bash
docker compose up -d db-init      # démarre postgres, puis amorce et migre la base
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
data/       real/ (vraies données, jamais commitées) · synthetic/ (données générées) — voir data/README.md
eval/       questions d'évaluation de l'agent
scripts/    outillage (génération du rapport de suivi)
docs/       journal/ · adr/ · metrics/ · report/
```

## Données

Le développement utilise des données synthétiques, générées à graine fixe (46 runs, 310 tours,
3 circuits, 6 pilotes, 3 types de pneus, noms inventés). Elles passent par la même chaîne que les
vraies données (`prepare_run`). Vérifier ou mettre à jour l'empreinte de référence :

```bash
uv run python -m race_telemetry_agent.synthetic            # vérifie l'empreinte
uv run python -m race_telemetry_agent.synthetic --update   # l'accepte (à consigner au journal)
uv run python scripts/synthetic_figures.py                 # figures de contrôle (HTML)
```

Les vraies données ne sont **jamais** commitées : `data/real/` est exclu par `.gitignore`
et un hook pre-commit refuse tout fichier qui s'y trouverait, même ajouté avec `git add -f`.
Convention complète : [`data/README.md`](data/README.md).

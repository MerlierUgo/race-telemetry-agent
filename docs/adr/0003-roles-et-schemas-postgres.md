# ADR 0003 — Rôles et schémas PostgreSQL séparés, amorçage hors Alembic

- **Statut** : accepté
- **Date** : 2026-11-27
- **Étape** : V0, étape 2 (bloc A)

## Contexte

Trois usages de la base ont des besoins opposés :
- l'**agent** lit la télémétrie, et ne doit jamais pouvoir la modifier, même si le LLM produit
  une requête inattendue ;
- le **checkpointer LangGraph** écrit l'historique des conversations, et crée lui-même ses
  tables (`setup()`) ;
- les **migrations** et l'**ingestion** créent et remplissent les tables de télémétrie.

Un seul compte pour tout ferait de chaque bug de l'agent une écriture possible en base.
Par ailleurs, Alembic ne peut pas créer de rôles sans tourner en superutilisateur, et les mots
de passe ne doivent pas vivre dans des migrations versionnées.

## Décision

**Trois rôles, deux schémas :**

| Rôle | Propriétaire de | Droits | Utilisé par |
|---|---|---|---|
| `telemetry_owner` | schéma `telemetry` | DDL et écriture sur `telemetry` | migrations Alembic, ingestion |
| `telemetry_reader` | — | `USAGE` + `SELECT` sur `telemetry` (tables futures comprises via `DEFAULT PRIVILEGES`) | backend, outils de l'agent |
| `agent_state_writer` | schéma `agent_state` | tout sur `agent_state`, rien sur `telemetry` | checkpointer (étape 3) |

Aucun rôle n'a de droit d'administration (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION
NOBYPASSRLS`). `CREATE` est retiré à tous sur le schéma `public`.

**Répartition des responsabilités :**
- **Amorçage** (`db.bootstrap`, superutilisateur, service `db-init`, idempotent, une transaction) :
  - crée les rôles s'ils manquent (bloc `DO` sur `pg_roles`) ;
  - réapplique leurs attributs et leurs mots de passe à chaque exécution ;
  - crée les schémas avec leur propriétaire ;
  - règle les paramètres par rôle : `search_path`, ainsi que `default_transaction_read_only = on`
    et `statement_timeout` pour le lecteur.
- **Alembic** (`db.migrate`, en tant que `telemetry_owner`) : tables, `GRANT`, et
  `ALTER DEFAULT PRIVILEGES FOR ROLE telemetry_owner IN SCHEMA telemetry GRANT SELECT ON TABLES
  TO telemetry_reader`. `downgrade base` supprime les tables et ces droits, jamais les rôles ni
  les schémas.

> **Remplacé en partie par l'[ADR 0004](0004-modele-de-donnees-par-run.md)** : les deux
> paragraphes suivants citent l'ancien modèle (`session`, `stint`) et la migration 0001,
> retirés. `db/schema.py` reste la définition unique des tables ; les rôles et les droits
> décrits ici restent en vigueur.

**Une seule définition des tables** : `db/schema.py` (SQLAlchemy Core, conventions de nommage
des contraintes) est la source de vérité, réutilisée par les outils de l'agent à l'étape 3.
La migration 0001 reste explicite (une migration est figée), et le test
`test_migrated_database_matches_schema` vérifie avec `compare_metadata` qu'une base migrée
correspond exactement au module.

**Identifiants déterministes** (ni `SERIAL` ni `IDENTITY`), fournis par le générateur ou
l'adaptateur. `lap` porte `session_id` et `stint_id`, avec une clé étrangère composite
`(stint_id, session_id) → stint(stint_id, session_id)` (d'où `UNIQUE (stint_id, session_id)`
sur `stint`) et `UNIQUE (session_id, lap_number)` : un tour appartient à un relais de la même
session, et son numéro est unique dans la session.

## Conséquences

- ✅ L'agent ne peut pas écrire en télémétrie : c'est garanti par les droits, et prouvé par des
  tests d'intégration (testcontainers) pour chaque rôle et chaque type d'écriture.
- ✅ L'historique des conversations est isolé : ni le lecteur ni le propriétaire de la
  télémétrie ne peuvent le lire.
- ✅ Les mots de passe ne sont ni dans git ni dans les migrations ; les changer dans `.env`
  suffit (réappliqués au `up` suivant).
- ⚠️ **Seuls les droits sont une barrière.** `default_transaction_read_only` et
  `statement_timeout` sont des réglages de session que `telemetry_reader` peut désactiver
  lui-même (`SET ... = off / 0`) ; deux tests le montrent. Ce sont des protections d'appoint :
  la vraie limite de durée des requêtes sera aussi appliquée côté application (étape 3).
- ⚠️ `agent_state_writer` est propriétaire de son schéma : il peut supprimer ses propres tables.
  Risque accepté : il est limité à l'historique des conversations, reconstructible, et ce rôle
  n'est utilisé que par le checkpointer.
- ⚠️ `ALTER ROLE ... PASSWORD` n'accepte pas de paramètre lié : le mot de passe est échappé par
  psycopg (`sql.Literal`), mais il apparaîtrait dans les logs du serveur si
  `log_statement = all` était activé. Ce n'est pas le cas par défaut.
- ⚠️ `telemetry_owner` n'a pas de `search_path` sur `telemetry` : sinon la réflexion d'Alembic
  voit ces tables comme « sans schéma » et l'autogénération propose de tout recréer.
- ⚠️ Les mots de passe sont insérés tels quels dans les URL du compose : pas de caractère
  spécial d'URL (`@ : / ? # %`).

## Assistant de code et données réelles

Les vraies données (`data/real/`, `data/raw/`) et `.env` ne doivent jamais être lus par
l'assistant de code (Claude Code) : tout ce qu'il lit part vers une API tierce, ce que la règle
« Données réelles et LLM » interdit justement.

- **Règle** dans `CLAUDE.md` (« Données réelles et assistant de code ») : ni contenu, ni
  colonnes, ni schéma, ni aperçu, ni liste, même pour déboguer.
- **Garde-fou technique** : `permissions.deny` dans `.claude/settings.json` (commité) :
  - `Read(...)` et `Edit(...)` sur `data/real/**`, `data/raw/**` et `.env` (`Read` couvre aussi
    les recherches Grep et Glob) ;
  - toute commande Bash ou PowerShell dont le texte cite `data/real` ou `data/raw`.
  Les cinq cas (Read, Grep, Glob, Bash sur `data/real`, Read sur un `.env`) ont été vérifiés
  refusés sur des chemins inexistants.
- **Code des données réelles** (`RealDataSource`, correspondance des colonnes) : testé
  uniquement avec des fixtures aux noms inventés ; `data/real/mapping.yaml` est écrit à la main
  par l'utilisateur.

**Limites :**
- La règle shell compare le texte de la commande : un script qui construit le chemin lui-même
  (variable, parcours de `data/`) n'est pas bloqué. La règle CLAUDE.md reste la barrière principale.
- Un programme lancé par l'assistant peut lire `.env` lui-même (pydantic-settings via `uv run`,
  `docker compose`) : la valeur ne passe pas par l'assistant tant qu'elle n'est pas affichée.
  Les commandes shell citant `.env` ne sont pas bloquées, car cela bloquerait aussi `.env.example`.
- L'assistant ne peut plus lancer lui-même le test du hook `forbid-real-data` sur
  `data/real/test.csv` : c'est à l'utilisateur de le faire.

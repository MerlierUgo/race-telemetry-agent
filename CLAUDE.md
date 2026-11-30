# Telemetry Copilot — cadrage du projet

## Objectif
Assistant conversationnel (agent IA) qui permet à des ingénieurs de poser des questions en langage naturel
sur des données de télémétrie pneumatique de course et d'obtenir des réponses chiffrées et des graphiques.
Projet portfolio, pensé « prod-ready » : conteneurisé, exécutable en local (seul le LLM de développement
est une API externe, Mistral ; Ollama local en option), déployable plus tard sur Azure.

## Utilisateurs cibles (personas)
- **Ingénieur pneumatique** : comprendre l'échauffement des pneus selon les conditions.
- **Ingénieur de course** : comparer des relais, des voitures, des circuits.
- **Analyste performance** : repérer des anomalies et des tendances.

Exemples de questions (à compléter avec les vraies colonnes du jeu de données) :
- « Montre l'évolution de la température du pneu avant gauche sur le relais 3. »
- « Compare la température moyenne des pneus entre le circuit A et le circuit B. »
- « Quel est l'impact de la température de piste sur la température pneu ? »
- « Quels tours présentent une température anormale ? »
- Une question hors périmètre → l'agent doit refuser ou demander une clarification.

## Règles non négociables
- **Données** : les vraies données ne sont JAMAIS commitées : elles vivent dans `data/real/`,
  bloqué par `.gitignore` et par le hook pre-commit `forbid-real-data` (convention : `data/README.md`).
  Le développement se fait sur un jeu de données synthétique de même schéma : générateur dans le
  package backend (`race_telemetry_agent.synthetic`), paramètres et empreinte de référence dans
  `data/synthetic/` (la sortie, `data/synthetic/generated/`, n'est pas commitée).
  L'accès aux données passe par une interface `DataSource` interchangeable (synthétique / réel / FastF1),
  utilisée UNIQUEMENT pour l'ingestion vers Postgres. Les outils de l'agent n'utilisent jamais
  `DataSource` : ils interrogent Postgres via le rôle `telemetry_reader`.
- **LLM** : fournisseur choisi par configuration, `LLM_PROVIDER` = `mistral` | `ollama` | `azure_openai`,
  isolé derrière une seule couche (abstraction LangChain) : changer de fournisseur ne touche pas l'agent.
  - Développement : **Mistral** (API, plan gratuit « Experiment »). Les données envoyées peuvent servir
    à l'entraînement → **données synthétiques uniquement** avec ce fournisseur.
  - **Ollama** : service Docker optionnel (profil compose `llm`, image `ollama/ollama`, volume nommé).
  - **Azure OpenAI** : cible de déploiement.
  - Les clés API sont des `SecretStr` : jamais loggées, jamais renvoyées par l'API (dont `/health`),
    jamais commitées (`.env` uniquement).
- **Données réelles et LLM** : `RealDataSource` refuse de démarrer si `LLM_PROVIDER` n'est ni `ollama`
  ni `azure_openai` (fournisseurs qui n'entraînent pas leurs modèles sur les données reçues).
- **Sécurité** : l'agent accède à la base avec un utilisateur Postgres en lecture seule,
  uniquement via des outils typés et des requêtes paramétrées (pas de SQL libre en V0),
  avec une limite de lignes renvoyées.
- **Données réelles et assistant de code** : Claude ne lit JAMAIS `data/real/` (ni `data/raw/`) :
  ni contenu, ni colonnes, ni schéma, ni aperçu, ni liste détaillée, même pour déboguer
  (pas de cat/head/ls, pas de pandas/pyarrow sur ces chemins, pas de Read/Grep/Glob).
  Tout ce qu'il lit part vers une API tierce. Même interdiction pour `.env` (clés API).
  Garde-fou technique : `permissions.deny` dans `.claude/settings.json` (commité).
  Le code qui lit les données réelles (`RealDataSource`, mapping) est testé uniquement
  avec des fixtures aux noms inventés ; `data/real/mapping.yaml` est écrit à la main par l'utilisateur.
- **Accès Postgres séparés** : rôle propriétaire (migrations Alembic uniquement), rôle `telemetry_reader`
  en lecture seule sur le schéma `telemetry` (outils de l'agent, via SQLAlchemy), rôle `agent_state_writer`
  sur le schéma `agent_state` (checkpointer LangGraph, via un pool psycopg).
  Rôles et schémas sont créés par l'amorçage (`db.bootstrap`, superutilisateur, service `db-init`),
  tables et droits par Alembic (`db.migrate`, rôle `telemetry_owner`). Les tables sont définies une
  seule fois dans `db/schema.py` (voir ADR 0003).
- **Configuration** : tout passe par des variables d'environnement (`.env`, pydantic-settings). Rien en dur.
- **Qualité** : chaque fonctionnalité arrive avec ses tests pytest. Code typé, ruff + mypy propres.
- **Méthode** : travailler par petites étapes. Proposer un plan avant de coder chaque étape,
  attendre validation, puis implémenter. Expliquer les choix d'architecture.
- **Python** : uv exclusivement (pas de pip, poetry ou requirements.txt). Ajouter une dépendance avec `uv add`, lancer les commandes avec `uv run` (ex. `uv run pytest`). Le fichier uv.lock est commité. Dans le Dockerfile, installer avec `uv sync --frozen`.

## Stack
| Brique | Choix |
|---|---|
| Données | PostgreSQL 16 (Docker), SQLAlchemy, Alembic, script d'ingestion pandas |
| Agent | LangGraph (un seul agent outillé), checkpointer Postgres pour la mémoire de conversation |
| LLM | Configurable (`LLM_PROVIDER`), via abstraction LangChain : Mistral en développement (`mistral-small-latest`, tool calling) · Ollama optionnel en Docker (modèle 7–8B avec tool calling) · Azure OpenAI en cible |
| Entity resolution | Couche sémantique YAML (entités, métriques, synonymes, unités) + rapidfuzz |
| Graphiques | Plotly, via des fonctions de graphique prédéfinies (pas d'exécution de code généré) |
| Backend | FastAPI, Pydantic, streaming des réponses (SSE) |
| Frontend | React + Vite + TypeScript, react-plotly.js |
| Infra | Docker + docker-compose, uv pour les dépendances Python |
| Qualité | pytest, ruff, mypy, pre-commit |
| Évaluation | 30–50 questions écrites à la main (YAML) + script d'évaluation |
| Observabilité | Langfuse auto-hébergé (traces de l'agent), logs structurés JSON |

## Architecture de l'agent (graphe LangGraph)
1. **Compréhension** : intention de la question, besoin de clarification ?
2. **Entity resolution** : relier les termes de l'utilisateur aux entités et métriques canoniques (déterministe).
3. **Requête** : appel des outils de données typés.
4. **Visualisation** : appel d'une fonction de graphique prédéfinie si pertinent.
5. **Réponse** : synthèse chiffrée, vérifiée par rapport aux données renvoyées.

Multi-agent : non, sauf si un besoin réel apparaît. Vectorisation / RAG : non (données structurées).

## Évaluation
Fichier `eval/questions.yaml` : question, réponse ou valeur attendue, outil attendu, tolérance.
Métriques : exactitude des chiffres, bon outil appelé, refus correct hors périmètre, latence par question.

## Feuille de route
- **V0** : squelette du repo, docker-compose (postgres, backend, frontend), données synthétiques,
  agent avec 3 outils, interface React de chat avec graphiques, 15 questions d'évaluation.
- **V1** : entity resolution complète, serveur MCP exposant les outils, Langfuse, GitHub Actions.
- **V2** : text-to-SQL avec validation (sqlglot), questions de clarification avancées,
  section « Déploiement cible sur Azure » dans le README (Container Apps, PostgreSQL, Static Web Apps,
  Azure OpenAI, Key Vault, Entra ID).

## Rapport de suivi
- Chaque étape terminée produit une entrée de journal dans docs/journal/ (Markdown) : changements, raisons et alternatives écartées, tests ajoutés, limites connues.
- Les décisions d'architecture importantes sont consignées dans docs/adr/ (format ADR court).
- scripts/build_report.py (Jinja2) génère docs/report/index.html, un fichier HTML autonome : synthèse par étape, courbes d'évolution (tests, couverture, scores d'évaluation, latence), ADR, avancement de la feuille de route, problèmes connus.
- Les métriques de chaque étape sont historisées dans docs/metrics/history.json pour tracer les courbes.
- La commande /close-step enchaîne : tests → évaluation → journal → rapport → proposition de commit.
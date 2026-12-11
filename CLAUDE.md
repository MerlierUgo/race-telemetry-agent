# Telemetry Copilot — cadrage du projet

## Objectif
Assistant BI conversationnel (agent IA) pour des ingénieurs pneumatiques et de performance : il répond
en langage naturel à des questions sur la télémétrie de course, avec des chiffres vérifiés et des
graphiques. Il ne fait **pas** de détection d'anomalies.
Projet portfolio, pensé « prod-ready » : conteneurisé, exécutable en local (seul le LLM de développement
est une API externe, Mistral ; Ollama local en option), déployable plus tard sur Azure.

## Utilisateurs cibles (personas)
- **Ingénieur pneumatique** : suivre températures, pressions et glissements au fil d'un tour et d'un run.
- **Ingénieur de course** : comparer des tours, des runs, des pilotes, des circuits.
- **Analyste performance** : produire des chiffres et des graphiques sur les vitesses et les temps au tour.

Exemples de demandes visées :
- « Trace la vitesse du tour 4 du run 12 en fonction de la distance. »
- « Superpose les tours 3 et 5 du run 12. »
- « Trace la température des 4 pneus sur tout le run 7. »
- « Histogramme des vitesses du tour 6 du run 3. »
- « Compare le meilleur tour du Pilote A et du Pilote B sur le Circuit 2. » (comparaison entre pilotes : V1)
- « Quel est le meilleur tour hors incidents du run 9 ? »
- « Pression moyenne par roue et par tour sur le run 4. »
- Une question hors périmètre (dont « quels tours sont anormaux ? ») → l'agent refuse ou demande une
  clarification.

## Principe : un manifeste, pas de code généré
Le LLM ne génère **ni code ni SQL**. Il produit un manifeste structuré, `AnalysisSpec` (modèle Pydantic),
qui décrit la demande : forme de sortie (nombre, tableau ou graphique), type de graphique, canaux issus de
la couche sémantique, sélection (runs, tours, roues, exclusion des outlap / inlap / incident),
regroupement et agrégation. Conception détaillée à l'étape 3.

**Périmètre V0 du manifeste**, volontairement réduit :
- sortie : nombre, tableau ou graphique ;
- graphiques : courbe et histogramme ; x = distance ou temps ; y = vitesse, température de pneu, pression
  de pneu ; couleur par tour ou par roue ;
- le temps au tour est un canal possible pour une sortie nombre ou tableau ;
- une sortie nombre issue d'un minimum ou d'un maximum renvoie la valeur **et** l'élément concerné
  (par exemple le tour : « tour 6, 1:42.315 ») ;
- tableau : regroupement par tour et/ou par roue (ex. pression moyenne par roue et par tour) ;
- sélection d'un run, de tours, de roues ; agrégations maximum, minimum, moyenne.

**V1** (nouvelles valeurs du manifeste) : barres, nuages de points, comparaisons entre pilotes, évolution
tour par tour sous forme de graphique.

## Modèle de données
Un **run** = un circuit, une voiture, un pilote, un type de pneu identique sur les 4 roues, 3 à 10 tours.
Résumé (schéma `telemetry`) ; **`db/schema.py` fait foi**, choix expliqués dans l'ADR 0004.

| Table | Contenu |
|---|---|
| `team` | écuries |
| `driver` | pilotes (alias) |
| `car` | voitures, rattachées à une écurie |
| `circuit` | longueur, sens, bornes des secteurs en distance |
| `run` | circuit, voiture, pilote, type de pneu, date, températures de piste et d'air |
| `lap` | statut (`outlap`, `inlap`, `incident`, `normal`), temps au tour, vitesses moyenne et maximale |
| `sample` | échantillons à 10 Hz : temps, distance, vitesse |
| `tyre_sample` | échantillons à 10 Hz par roue : température, pression, slip angle, slip ratio |
| `lap_sector` | temps par secteur |
| `tyre_lap` | agrégats par tour et par roue |
| `dataset_info` | nature des données chargées (synthétiques ou réelles) |

## Règles non négociables
- **Données** : les vraies données ne sont JAMAIS commitées : elles vivent dans `data/real/`,
  bloqué par `.gitignore` et par le hook pre-commit `forbid-real-data` (convention : `data/README.md`).
  Le développement se fait sur un jeu de données synthétique de même schéma : générateur dans le
  package backend (`race_telemetry_agent.synthetic`), paramètres et empreinte de référence dans
  `data/synthetic/` (la sortie, `data/synthetic/generated/`, n'est pas commitée). Pilotes, écuries et
  circuits synthétiques portent des noms inventés.
  L'accès aux données passe par une interface `DataSource` interchangeable (synthétique / réel / FastF1),
  utilisée UNIQUEMENT pour l'ingestion vers Postgres. L'agent n'utilise jamais `DataSource` : il
  interroge Postgres via le rôle `telemetry_reader`.
- **Une seule fonction** transforme les échantillons source (100 Hz) en lignes canoniques
  (rééchantillonnage et agrégats par tour), partagée par les sources synthétique et réelle :
  temps au tour = durée des échantillons du tour ; vitesses moyenne et maximale recalculables exactement.
- **LLM** : fournisseur choisi par configuration, `LLM_PROVIDER` = `mistral` | `ollama` | `azure_openai`,
  isolé derrière une seule couche (abstraction LangChain) : changer de fournisseur ne touche pas l'agent.
  - Développement : **Mistral** (API, plan gratuit « Experiment »). Les données envoyées peuvent servir
    à l'entraînement → **données synthétiques uniquement** avec ce fournisseur.
  - **Ollama** : service Docker optionnel (profil compose `llm`, image `ollama/ollama`, volume nommé).
  - **Azure OpenAI** : cible de déploiement.
  - Les clés API sont des `SecretStr` : jamais loggées, jamais renvoyées par l'API (dont `/health`),
    jamais commitées (`.env` uniquement).
- **Données réelles et LLM** : seuls `ollama` et `azure_openai` (fournisseurs qui n'entraînent pas leurs
  modèles sur les données reçues) sont autorisés. Deux contrôles : `RealDataSource` refuse de se
  construire, et le backend refuse de démarrer si la base contient des données réelles
  (`dataset_info`), avec un autre fournisseur. La commande de vérification `python -m race_telemetry_agent.real_data
  check` ne transmet rien à un LLM : elle lit via `RealRunReader` (hors ligne, sans base ni
  client LLM, un test le vérifie) et n'est pas soumise à ce refus ; celui-ci s'applique à
  l'ingestion en base et au démarrage du backend.
- **Deux piles Docker séparées** : la pile de développement (`docker-compose.yml`, `.env`) ne
  reçoit que des données synthétiques, ingérées par `db-init` au premier `up` (`--if-empty`) ;
  la pile « données réelles » (`docker-compose.real.yml`, projet `race-telemetry-agent-real`,
  volume et `.env.real` propres) reçoit les données réelles par
  `python -m race_telemetry_agent.ingest real`, commande que SEUL l'utilisateur lance. Une base
  ne mélange jamais les deux natures (`dataset_info`) ; le backend de la pile réelle exige
  `LLM_PROVIDER=ollama` ou `azure_openai` (`REQUIRE_REAL_DATA_ALLOWED`). `.env.real` est
  couvert par les mêmes interdictions que `.env`.
- **Métadonnées inconnues** : date, températures du run et sens du circuit sont facultatifs
  (NULL = inconnu) ; une valeur inconnue n'est jamais remplacée par une valeur plausible, et
  l'agent répond « non renseigné ».
- **Données personnelles et commerciales** : pilote, écurie et voiture des données réelles sont
  pseudonymisés à l'ingestion (alias définis à la main dans `data/real/runs.yaml`) : seuls les alias
  entrent en base. Les erreurs de lecture ou de validation ne citent ni valeur, ni nom de colonne source,
  ni nom de fichier, ni nom réel.
- **Sécurité** : l'agent accède à la base avec un utilisateur Postgres en lecture seule, uniquement par
  des requêtes paramétrées construites à partir d'un manifeste validé (jamais de SQL écrit par le LLM),
  avec une limite de lignes renvoyées.
- **Données réelles et assistant de code** : Claude ne lit JAMAIS `data/real/` (ni `data/raw/`) :
  ni contenu, ni colonnes, ni schéma, ni aperçu, ni liste détaillée, même pour déboguer
  (pas de cat/head/ls, pas de pandas/pyarrow sur ces chemins, pas de Read/Grep/Glob).
  Tout ce qu'il lit part vers une API tierce. Même interdiction pour `.env` et `.env.real` (clés API).
  - Claude ne lance jamais de script qui parcourt `data/` en entier : uniquement `data/synthetic/`.
    mypy et ruff excluent `data/` ; les lancer avec `uv run mypy` (sans argument) et
    `uv run ruff check backend scripts` (grâce à ces exclusions, `.` reste sûr, comme dans `/close-step`).
  - Claude n'interroge jamais la base de développement (elle peut contenir des données réelles) :
    uniquement des bases de test jetables.
  - Aucun nom réel (canal, pilote, écurie, voiture) dans le code, les tests, les exemples ou la
    documentation. Le code qui lit les données réelles (`RealDataSource`, mapping) est testé uniquement
    avec des fixtures aux noms inventés ; `data/real/mapping.yaml` et `data/real/runs.yaml` sont écrits
    à la main par l'utilisateur.
  - Garde-fou technique : `permissions.deny` dans `.claude/settings.json` (commité).
- **Accès Postgres séparés** : rôle propriétaire (migrations Alembic et ingestion), rôle `telemetry_reader`
  en lecture seule sur le schéma `telemetry` (agent, via SQLAlchemy), rôle `agent_state_writer`
  sur le schéma `agent_state` (checkpointer LangGraph, via un pool psycopg).
  Rôles et schémas sont créés par l'amorçage (`db.bootstrap`, superutilisateur, service `db-init`),
  tables et droits par Alembic (`db.migrate`, rôle `telemetry_owner`). Les tables sont définies une
  seule fois dans `db/schema.py` (voir ADR 0003).
- **Configuration** : tout passe par des variables d'environnement (`.env`, pydantic-settings). Rien en dur.
- **Qualité** : chaque fonctionnalité arrive avec ses tests pytest. Code typé, ruff + mypy propres.
- **Méthode** : travailler par petites étapes. Proposer un plan avant de coder chaque étape,
  attendre validation, puis implémenter. Un commit par bloc, avec accord. Expliquer les choix
  d'architecture.
- **Python** : uv exclusivement (pas de pip, poetry ou requirements.txt). Ajouter une dépendance avec `uv add`, lancer les commandes avec `uv run` (ex. `uv run pytest`). Le fichier uv.lock est commité. Dans le Dockerfile, installer avec `uv sync --frozen`.

## Stack
| Brique | Choix |
|---|---|
| Données | PostgreSQL 16 (Docker), SQLAlchemy, Alembic, ingestion par `COPY`, pandas |
| Agent | LangGraph (un seul agent), checkpointer Postgres pour la mémoire de conversation |
| LLM | Configurable (`LLM_PROVIDER`), via abstraction LangChain : Mistral en développement (`mistral-small-latest`, tool calling) · Ollama optionnel en Docker (modèle 7–8B avec tool calling) · Azure OpenAI en cible |
| Manifeste | `AnalysisSpec` (Pydantic), rempli par le LLM, exécuté de façon déterministe |
| Entity resolution | Couche sémantique YAML (entités, métriques, synonymes, unités) + rapidfuzz |
| Graphiques | Plotly, construits à partir du manifeste (pas d'exécution de code généré) |
| Backend | FastAPI, Pydantic, streaming des réponses (SSE) |
| Frontend | React + Vite + TypeScript, react-plotly.js |
| Infra | Docker + docker-compose, uv pour les dépendances Python |
| Qualité | pytest, ruff, mypy, pre-commit |
| Évaluation | 30–50 questions écrites à la main (YAML) + script d'évaluation |
| Observabilité | Langfuse auto-hébergé (traces de l'agent), logs structurés JSON |

## Architecture de l'agent (graphe LangGraph)
1. **Compréhension** : le LLM remplit le manifeste avec les mentions de l'utilisateur.
2. **Entity resolution** (déterministe) : couche sémantique YAML + rapidfuzz ; question de clarification
   en cas d'ambiguïté.
3. **Validation** Pydantic du manifeste.
4. **Exécution** (déterministe) : requête SQL paramétrée, réductions et histogrammes calculés en base,
   puis figure Plotly.
5. **Réponse** rédigée par le LLM, sans recalculer de chiffre.

Multi-agent : non, sauf si un besoin réel apparaît. Vectorisation / RAG : non (données structurées).

## Évaluation
Fichier `eval/questions.yaml`. Pour une question chiffrée, la réponse attendue est calculée par une
requête SQL de référence sur le jeu de données (avec tolérance) ; pour une demande de graphique, le
manifeste produit est comparé au manifeste attendu (type, canaux, sélection, axe).
Métriques : exactitude des chiffres, conformité du manifeste, refus correct hors périmètre, latence par
question.

## Feuille de route
- **V0** : squelette du repo, docker-compose (postgres, backend, frontend), données synthétiques,
  agent à manifeste (périmètre V0), interface React de chat avec graphiques, 15 questions d'évaluation.
- **V1** : entity resolution complète, extensions du manifeste, serveur MCP exposant les capacités de
  l'agent, Langfuse, GitHub Actions.
- **V2** : questions de clarification avancées, section « Déploiement cible sur Azure » dans le README
  (Container Apps, PostgreSQL, Static Web Apps, Azure OpenAI, Key Vault, Entra ID).

## Rapport de suivi
- Chaque étape terminée produit une entrée de journal dans docs/journal/ (Markdown) : changements, raisons et alternatives écartées, tests ajoutés, limites connues.
- Les décisions d'architecture importantes sont consignées dans docs/adr/ (format ADR court).
- scripts/build_report.py (Jinja2) génère docs/report/index.html, un fichier HTML autonome : synthèse par étape, courbes d'évolution (tests, couverture, scores d'évaluation, latence), ADR, avancement de la feuille de route, problèmes connus.
- Les métriques de chaque étape sont historisées dans docs/metrics/history.json pour tracer les courbes.
- La commande /close-step enchaîne : tests → évaluation → journal → rapport → proposition de commit.

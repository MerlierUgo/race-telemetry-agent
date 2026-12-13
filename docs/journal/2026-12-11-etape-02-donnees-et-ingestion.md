# Données synthétiques, données réelles et ingestion (V0)

## Résumé

La base de télémétrie est en place de bout en bout : rôles PostgreSQL séparés, modèle par run
à 10 Hz (onze tables, migrations 0002 à 0004), une chaîne commune qui transforme toute source
à 100 Hz en lignes canoniques, un générateur synthétique à graine fixe, une lecture hors ligne
des données réelles, et une ingestion par `COPY` en une transaction. Deux piles Docker séparées
garantissent que les données réelles n'entrent jamais dans la base de développement, et le
backend refuse de démarrer sur des données réelles avec un fournisseur LLM non autorisé.

L'étape s'est faite en blocs : A (rôles et migrations), B (premier générateur, remplacé par la
suite), F (recadrage BI), G (modèle par run), H (chaîne commune), I (générateur), C (données
réelles), D (ingestion et deux piles), plus deux correctifs. Avant le bloc A : le fournisseur
LLM configurable (ADR 0002) et le verrouillage de `data/real` pour l'assistant de code.

## Changements

**Avant le bloc A : fournisseur LLM et verrouillage**
- `LLM_PROVIDER` = `mistral` | `ollama` | `azure_openai` : seules les variables du fournisseur
  actif sont exigées ; clés en `SecretStr`, `hide_input_in_errors` ; `real_data_allowed` vrai
  seulement pour `ollama` et `azure_openai` ; `/health` vérifie le fournisseur configuré
  (cache 60 s si succès, 10 s si échec). ADR 0002.
- `.claude/settings.json` : `permissions.deny` sur `data/real`, `data/raw` et `.env`.

**Base de données** (`db/`)
- Amorçage idempotent (`db.bootstrap`, superutilisateur, service `db-init`) : rôles
  `telemetry_owner`, `telemetry_reader`, `agent_state_writer`, mots de passe réappliqués à
  chaque `up`, schémas `telemetry` et `agent_state`, `CREATE` retiré sur `public` (ADR 0003).
- `db/schema.py`, source unique des onze tables (ADR 0004) : `team`, `driver`, `car`,
  `circuit`, `run`, `lap`, `sample`, `tyre_sample`, `lap_sector`, `tyre_lap`, `dataset_info`.
- `db/bounds.py` : bornes de validité définies une fois, d'où viennent les CHECK de la base
  et la validation du pipeline. `NaN` et l'infini sont refusés.
- Migrations : `0002` (nouvelle base, remplace la `0001` de l'ancien modèle session/relais),
  `0003` (six CHECK ajustés, valeurs figées), `0004` (métadonnées facultatives). `migrate.py`
  fonctionne sans `alembic.ini`.

**Chaîne commune** (`pipeline/`)
- `RawRun`, interface `DataSource`, lignes canoniques ; `prepare_run`, partagée par toutes les
  sources : découpage en tours, rééchantillonnage d'un échantillon sur 10 (plus le point final
  exact), agrégats par tour et par roue, secteurs.
- Temps au tour = dernier `t_lap_s` du tour, contrôlé contre la durée comptée en échantillons
  (`time_tolerance_s`) : un échantillon manquant rejette le run.
- Secteurs : bornes interpolées à pleine fréquence, temps cumulés arrondis puis différences,
  donc la somme vaut exactement le temps au tour ; un secteur non atteint est absent, un temps
  de secteur nul rejette le run.
- Valeurs manquantes en `None`, jamais `NaN` ; erreurs qui citent le run, le tour, la roue et
  `table.colonne`, jamais une valeur ni un nom source. Toutes les erreurs d'un run sont listées.
- `PipelineConfig` sans valeur par défaut : lue dans la configuration de chaque source.
- `lap_id = run_id × 1000 + numéro de tour` (moins de 1000 tours par run, vérifié).

**Générateur synthétique** (`synthetic/`)
- Profil de vitesse le long de la distance (limites en virage, accélération et freinage),
  converti en temps à 100 Hz ; température qui suit la sollicitation avec un retard et
  persiste d'un tour à l'autre ; pression par la loi des gaz ; glissements, trous de capteur,
  incidents, usure. 46 runs, 310 tours, 3 circuits, 6 pilotes, 3 types de pneus, noms inventés.
- Paramètres dans `data/synthetic/config.yaml` ; empreinte SHA-256 de référence
  (`fingerprint.txt`), identique sous Windows et sous Linux ; figures de contrôle
  (`scripts/synthetic_figures.py`).

**Données réelles** (`real_data/`)
- `RealRunReader` (Parquet + `mapping.yaml` + `runs.yaml` → `RawRun`, hors ligne) et
  `RealDataSource` (refuse de se construire si `real_data_allowed` est faux, avant tout accès
  disque).
- Commande `python -m race_telemetry_agent.real_data check` : comptes, trous et erreurs, sans
  valeur ni nom de colonne source, de fichier ou réel. Unités par canal, plage `valid`
  facultative, comblement des trous isolés (`gaps.max_fill_samples`, 0 par défaut : temps,
  distance et vitesse seulement, jamais en bord de tour ; les canaux de pneu restent NULL).
- Les clés choisies par l'utilisateur sont masquées dans les erreurs (`<clé>`), les erreurs
  pydantic réduites à l'emplacement et au message standard. `db/__init__.py` n'importe plus
  rien, pour que `check` ne charge ni moteur ni configuration. `pyarrow` 26.0.1 épinglé.

**Ingestion et deux piles** (`ingest/`, `services/dataset_guard.py`)
- `python -m race_telemetry_agent.ingest synthetic|real` : `COPY` binaire, une transaction,
  idempotente (TRUNCATE puis chargement, verrou consultatif, `ANALYZE`), refus de mélanger
  synthétique et réel, `--if-empty`.
- Garde `dataset_info` au démarrage du backend (échec fermé) ; `REQUIRE_REAL_DATA_ALLOWED`
  pour la pile réelle.
- `docker-compose.yml` : `db-init` amorce, migre puis ingère le jeu synthétique
  (`--if-empty`), et ne monte que `data/synthetic`. `docker-compose.real.yml` +
  `.env.real.example` : projet `race-telemetry-agent-real`, volume et ports propres, service
  `ingest` (profil) lancé à la main.

**Documentation** : CLAUDE.md (objectif BI, modèle de données, deux piles, métadonnées
inconnues), README (base, ingestion, pile données réelles), `data/README.md` (format de
`runs.yaml` et `mapping.yaml`, exemple aux noms inventés), ADR 0003, 0004 et 0005.

## Décisions et alternatives écartées

| Décision | Alternative écartée | Raison |
|---|---|---|
| Trois rôles, deux schémas ; amorçage hors Alembic (ADR 0003) | Un seul compte | Un bug de l'agent ne doit jamais pouvoir écrire ; Alembic ne crée pas de rôles sans superutilisateur. |
| Manifeste `AnalysisSpec` (bloc F, ADR 0004) | Text-to-SQL validé par sqlglot | Le LLM ne génère ni code ni SQL ; un manifeste se compare au manifeste attendu. |
| Assistant BI, sans détection d'anomalies (bloc F) | Anomalies injectées et vérité terrain (bloc B) | Hors du besoin des personas ; le premier générateur et son modèle session/relais ont été retirés. |
| Modèle par run, échantillons à 10 Hz (ADR 0004) | Agrégats seuls ; stockage à 100 Hz ; tableaux ou Parquet par tour | Courbes et histogrammes exigent des échantillons ; 10 Hz suffit aux graphiques ; requêtes et contraintes restent simples. |
| Nouvelle base `0002` à la place de la `0001` | Migration incrémentale | Rien en production ; l'identifiant change pour qu'un vieux volume échoue au lieu d'être jugé à jour. |
| Bornes dans `db/bounds.py`, contrôlées avant insertion | CHECK seuls | Une violation de CHECK renvoie un message PostgreSQL qui contient la ligne entière. |
| Révision `0003` à valeurs figées | Modifier la `0002` ; importer `bounds.py` | Une migration appliquée n'est jamais modifiée ; une migration ne doit pas changer quand le code change. |
| Moyennes et maxima calculés sur les valeurs arrondies stockées (`fsum`) | Calcul sur la pleine fréquence | Agrégats recalculables exactement depuis la base. |
| Slip ratio à NULL sous un seuil de vitesse | Valeur conservée | Pas de sens physique près de l'arrêt ; une valeur aberrante rejetterait le run. |
| Lecteur hors ligne distinct de la source gardée | Une seule classe gardée | `check` ne transmet rien à un LLM et ne doit pas exiger `ollama`. |
| Métadonnées inconnues = NULL (`0004`) | Valeurs par défaut plausibles | Fausserait les réponses de l'agent (« non renseigné »). |
| Deux projets compose, deux volumes (ADR 0005) | Une base avec un drapeau | Une erreur de configuration suffirait à mélanger les données. |
| Ingestion réelle lancée à la main | Ingestion réelle dans `db-init` | Elle partirait à chaque `up`, sans décision de l'utilisateur. |
| Remplacement complet, idempotent | Upsert incrémental | Plus simple à vérifier ; quelques dizaines de runs. |
| Verrou de pile (`REQUIRE_REAL_DATA_ALLOWED`) pour `ingest real` | Marqueur posé dans la base par l'amorçage | Lancée depuis l'hôte, la commande lisait `.env` (base de dev) ; la variable couvre ce risque avec moins de code. |
| Aucun index ajouté | Index sur `tyre_sample (lap_id, sample_index)` | Pas de besoin mesuré (voir les mesures). |

## Mesures

Jeu synthétique complet, PostgreSQL 16 dans Docker sous Windows :
- 46 runs, 310 tours ; `sample` 210 131 lignes, `tyre_sample` 840 524, `lap_sector` 930,
  `tyre_lap` 1 240 ; **124 Mo** index compris (`tyre_sample` 104 Mo, `sample` 25 Mo).
- Ingestion complète **32 à 58 s** selon la machine et sa charge, dont 27 à 47 s de `COPY` :
  l'envoi ligne à ligne depuis Python limite le débit. Relance avec `--if-empty` : < 8 s
  (démarrage du conteneur compris).
- `EXPLAIN ANALYZE`, lu par `telemetry_reader` :
  - vitesse d'un tour selon la distance : 0,2 à 0,4 ms (parcours d'index) ;
  - pression moyenne par roue et par tour : 4 à 8 ms ;
  - température des 4 pneus sur tout un run : **75 à 160 ms** (11 612 lignes, parcours
    séquentiel de `tyre_sample`, car la jointure n'utilise que le préfixe `lap_id` de la clé
    primaire). Acceptable en interactif.

## Tests ajoutés

436 tests (+397 depuis l'étape 1), couverture 98,33 % (seuil 80 %). Les tests d'intégration
démarrent un PostgreSQL jetable (testcontainers). Toutes les fixtures de données réelles ont
des noms inventés.
- **Base** : `test_bootstrap.py` (8), `test_privileges.py` (28 : droits de chaque rôle),
  `test_constraints.py` (83 : une violation par CHECK, `NaN` par colonne, clés),
  `test_migrations.py` (7 : `compare_metadata`, CHECK migrés comparés au schéma,
  aller-retour, refus du downgrade `0004` si un inconnu est en base), `test_db_tools.py` (17).
- **Pipeline** : `test_prepare.py` (54 : découpage, rééchantillonnage, agrégats exacts,
  secteurs, bornes, erreurs sans valeur, métadonnées inconnues ; le test
  `test_short_lived_slip_peak_between_kept_samples_is_lost` documente une limite).
- **Synthétique** : `test_generator.py` (31), `test_fingerprint.py` (17),
  `test_synthetic_insert.py` (3).
- **Données réelles** : `test_reader.py` (19), `test_config_files.py` (22), `test_units.py`
  (18), `test_gaps.py` (6), `test_source_contract.py` (7), `test_check.py` (10, dont : la
  commande n'importe ni client LLM, ni moteur, ni configuration).
- **Ingestion** : `test_ingest.py` (18 : égalité exacte des lignes relues, idempotence,
  `--if-empty`, refus de mélange, rollback, métadonnées NULL, CLI, refus réel avec Mistral et
  hors de la pile réelle, avant tout accès aux fichiers, erreurs inattendues décrites par leur
  seul type) ; `test_ingest_volumes.py` (4 : volumes, durées, plans des 3 requêtes types).
- **Backend** : `test_dataset_guard.py` (7), `test_config.py` (29), `test_health.py` (37).

**Évaluation** : sautée. `eval/questions.yaml` et le script d'évaluation n'existent pas
encore ; ils arrivent avec l'agent.

Vérifications manuelles : garde `dataset_info` dans un vrai conteneur (projet jetable : le
backend Mistral refuse de démarrer sur une base marquée `real`) ; empreinte identique dans un
conteneur Linux ; `docker compose config` valide pour les deux piles.

## Limites connues et prochaine étape

- **Pile réelle jamais exécutée par l'assistant** : l'ingestion des données réelles est une
  commande de l'utilisateur. Le premier `run --rm ingest` sert de test de bout en bout ; un
  refus « hors de la pile » signalerait que le compose ne transmet pas
  `REQUIRE_REAL_DATA_ALLOWED`.
- **Format Parquet réel non vérifié par l'assistant** (aucune lecture de `data/real/`) :
  l'hypothèse « une colonne par canal et par roue » est celle de l'utilisateur. La commande
  `check` passe (selon l'utilisateur : 3 runs, 27 tours, 0 erreur, aucun trou).
- **10 Hz** : les pics de slip angle et de slip ratio plus courts que 0,1 s sont perdus.
- **Générateur** : accélération et freinage constants (pas de traînée), pas de dérive
  d'adhérence au-delà de l'usure linéaire, incidents réduits à un virage plus lent. Le
  chronomètre arrondit à 10 ms : la distance du dernier échantillon peut manquer jusqu'à
  0,5 m de la longueur du circuit.
- **Données réelles** : un trou en bord de tour reste fatal ; les alias ne sont pas contrôlés
  contre des noms réels.
- **Ingestion** : elle remplace tout (pas d'ajout d'un run isolé) ; `COPY` mono-processus ;
  passer une pile d'une nature à l'autre exige de recréer son volume.
- **Requête sur tout un run** : parcours séquentiel de `tyre_sample` (75 à 160 ms).
- **Rôles** : `default_transaction_read_only` et `statement_timeout` sont contournables par
  `telemetry_reader` (`SET`) ; seuls les droits sont une barrière. La limite de durée sera
  aussi appliquée côté application (étape 3).
- **`python-dateutil`** maintenu sous la 4.0 par une contrainte uv : à réexaminer (saut de
  majeure, à proposer).
- **`.env*`** : aucun hook pre-commit dédié, seul `.gitignore` les protège.

**Prochaine étape (V0 · étape 3)** : l'agent à manifeste. `AnalysisSpec` (périmètre V0),
couche sémantique YAML et entity resolution (rapidfuzz), exécution déterministe (requêtes
paramétrées par `telemetry_reader`, limite de lignes, figures Plotly), graphe LangGraph avec
checkpointer Postgres (`agent_state_writer`), premières questions d'évaluation. Les
métadonnées inconnues donneront « non renseigné ».

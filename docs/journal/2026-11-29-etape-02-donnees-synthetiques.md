# Étape 02 — Données synthétiques, rôles Postgres et DataSource

> Brouillon : étape en cours. Le journal sera rédigé à la clôture (`/close-step`) ; seules les
> notes à ne pas perdre sont consignées ici.

## Limites connues

- `python-dateutil` (tiré par pandas) est maintenu sous la 3 par une contrainte uv dans le
  `pyproject.toml` racine, la majeure 4.0.0 (2026-11-01) étant jugée trop récente. **À
  réexaminer** : lever la contrainte, relancer les tests et vérifier l'empreinte des données.
- Stockage à 10 Hz (un échantillon source sur 10) : les pics de slip angle et de slip ratio plus
  courts que 0,1 s sont perdus. Piste V1 : une fréquence plus élevée pour ces canaux si le besoin
  apparaît.
- Le pic de slip perdu est couvert par un test qui documente la limite
  (`test_short_lived_slip_peak_between_kept_samples_is_lost`).

## Bloc H — chaîne commune `prepare_run`

- Le temps au tour est le dernier `t_lap_s` du tour ; il est contrôlé contre la durée comptée en
  échantillons (`time_tolerance_s`) : un échantillon manquant rejette le run.
- Moyennes et maxima sont calculés sur les valeurs **arrondies** stockées (`fsum`), donc
  recalculables ; la moyenne est bornée par min et max (écart d'un ulp possible sinon).
- Secteurs : bornes interpolées à pleine fréquence, temps cumulés arrondis puis différences :
  la somme vaut exactement le temps au tour. Un secteur dont la borne n'est pas atteinte est
  absent ; un temps de secteur nul rejette le run.
- Les paramètres `PipelineConfig` n'ont pas de valeur par défaut : ils seront lus par
  l'ingestion (bloc D).
- Les bornes physiques sont définies une fois (`db/bounds.py`), partagées par `schema.py` (CHECK)
  et la validation du pipeline, qui rejette une valeur hors bornes avant toute insertion : une
  violation de CHECK renverrait un message PostgreSQL contenant la ligne entière. Un test compare
  pipeline et base migrée.
- Bornes de validité (révision `0003`, 2026-12-02) : l'utilisateur a ajusté les bornes de
  `db/bounds.py` (longueur, températures de piste et d'air, temps au tour, pression : bornes
  basses exclusives, slip ratio : ±180). La `0002`, déjà appliquée, reste intacte ; la `0003`
  remplace six CHECK, avec
  des valeurs figées (sans import de `bounds.py`), et son `downgrade` remet ceux de la `0002`.
  Les bornes restent des bornes de VALIDITÉ ; les plages propres à une source se déclarent dans
  le mapping des données réelles (bloc C).
- Slip ratio : le pipeline le met à NULL quand la vitesse stockée est sous un seuil configurable
  (`PipelineConfig.slip_ratio_min_speed_kph`, 10 km/h pour le jeu synthétique) : il n'a pas de
  sens physique près de l'arrêt. La règle s'applique AVANT le contrôle des bornes, pour qu'une
  valeur aberrante à l'arrêt ne rejette pas le run.

## Bloc I — générateur synthétique

- Simple d'abord : profil de vitesse le long de la distance (limites en virage, passes
  d'accélération et de freinage vectorisées par `minimum.accumulate`), converti en temps à
  100 Hz ; pneus : température qui suit la sollicitation avec un retard et persiste d'un tour à
  l'autre, pression par la loi des gaz, glissements proportionnels aux accélérations.
- Les runs passent par `prepare_run`, comme les données réelles.
- Empreinte identique sous Windows et sous Linux (conteneur `uv`, Python 3.13).
- Limites : accélération et freinage constants (pas de traînée), pas de dérive d'adhérence
  au-delà de l'usure linéaire ; les incidents ne sont qu'un virage pris plus lentement. Vitesse
  et température sont continues d'un tour à l'autre (chaque tour part de la vitesse d'arrivée
  du précédent).
- Le chronomètre arrondit le temps au tour à 10 ms : la distance du dernier échantillon peut
  manquer jusqu'à 0,5 m de la longueur du circuit.

## Bloc C — données réelles (lecture et vérification)

- Package `race_telemetry_agent.real_data` : `RealRunReader` (Parquet + `mapping.yaml` +
  `runs.yaml` → `RawRun`, hors ligne), `RealDataSource` (interface `DataSource`, refuse de se
  construire si `real_data_allowed` est faux, avant tout accès disque) et la commande
  `python -m race_telemetry_agent.real_data check`.
- **Lecteur hors ligne distinct de la source gardée** : la commande de vérification ne transmet
  rien à un LLM et ne doit pas exiger `LLM_PROVIDER=ollama`. Le refus s'applique donc à
  `RealDataSource` (ingestion, bloc D) et au démarrage du backend ; un test vérifie que la
  commande n'importe ni client LLM, ni moteur, migrations, configuration ou API.
  `db/__init__.py` n'importe plus rien (charger `db.schema` ou `db.bounds` chargeait le moteur
  et la configuration) ; `main.py` importe `db.engine`.
- Format validé : unités par canal (`m_s` pour la vitesse, `ms` seulement pour le temps),
  `valid` facultatif en unité source vérifié avant la conversion, identifiants par rang
  alphabétique des alias, Parquet « large ». Les erreurs de lecture et de validation ne citent
  ni valeur, ni nom de colonne source, ni nom de fichier, ni alias : les clés choisies par
  l'utilisateur sont masquées (`<clé>`), les erreurs pydantic réduites à l'emplacement et au
  message standard.
- Tolérance sur les trous isolés (`gaps.max_fill_samples`, 0 par défaut, 3 recommandé) :
  interpolation linéaire de `t_lap_s`, `distance_m`, `speed_kph` seulement, jamais en bord de
  tour ni à travers une remise à zéro ; le nombre de valeurs comblées est affiché par la commande.
- `pyarrow` 26.0.1 (épinglé, validé).
- Limites : le format Parquet réel n'a pas pu être vérifié (aucune lecture de `data/real/`) :
  l'hypothèse « une colonne par canal et par roue » est celle de l'utilisateur. Un trou en bord
  de tour reste fatal. Les alias ne sont pas contrôlés contre des noms réels.


## Bloc D — ingestion et deux piles

- **Métadonnées inconnues** (migration `0004`, la `0003` n'est pas touchée) : `run.run_date`,
  `track_temp_c`, `air_temp_c` et `circuit.direction` deviennent nullables ; facultatifs dans
  `runs.yaml` ; le pipeline ne contrôle que les valeurs présentes. Le générateur les remplit
  toujours : l'empreinte est inchangée. Le retour arrière (`downgrade 0003`) échoue si un
  inconnu est en base (testé).
- **Ingestion** (`race_telemetry_agent.ingest`) : `COPY` binaire, une transaction, idempotente
  (TRUNCATE puis chargement, verrou consultatif, `ANALYZE` final), refus de mélanger
  synthétique et réel, `--if-empty`. Erreurs de base résumées sans valeur.
- **Garde `dataset_info`** au démarrage du backend (échec fermé si illisible) et
  `REQUIRE_REAL_DATA_ALLOWED` pour la pile réelle. Vérifiée dans un vrai conteneur (projet
  jetable) : le backend Mistral refuse de démarrer sur une base marquée `real`.
- **Deux piles** : `docker-compose.yml` (développement, ingestion synthétique par `db-init`) et
  `docker-compose.real.yml` + `.env.real.example` (projet, volume et ports propres,
  ingestion réelle lancée à la main). Voir l'ADR 0005.
- **Mesures** (jeu synthétique complet, PostgreSQL 16 dans Docker sous Windows) :
  46 runs, 310 tours ; `sample` 210 131 lignes, `tyre_sample` 840 524, `lap_sector` 930,
  `tyre_lap` 1 240 ; **124 Mo** index compris (`tyre_sample` 104 Mo, `sample` 25 Mo).
  Ingestion complète **32-58 s** selon la machine et sa charge (dont COPY 27-47 s ; le reste : génération,
  chaîne commune, `ANALYZE`), un peu au-dessus des 10-30 s estimées : le COPY est limité par
  l'envoi ligne à ligne depuis Python. Relance avec `--if-empty` : < 8 s (démarrage du
  conteneur compris).
- **EXPLAIN ANALYZE**, lu avec `telemetry_reader` : vitesse d'un tour selon la distance
  0,2-0,3 ms (parcours d'index) ; pression moyenne par roue et par tour 4-8 ms (parcours
  d'index) ; **température des 4 pneus sur tout un run 75-160 ms** (11 612 lignes) avec
  parcours séquentiel de `tyre_sample` : le planificateur le préfère car la jointure sur
  `(lap_id, sample_index)` n'utilise que le préfixe `lap_id` de la clé primaire. Acceptable
  (interactif) ; aucun index ajouté sans besoin mesuré.
- Tests : intégration (`test_ingest.py` : égalité exacte des lignes relues, idempotence,
  `--if-empty`, refus de mélange, rollback, erreurs sans valeur, métadonnées NULL, CLI,
  refus réel avec Mistral avant tout accès disque ; `test_ingest_volumes.py` : volumes et
  plans) ; unitaires (`test_dataset_guard.py`, `Settings`, pipeline et lecteur avec
  métadonnées inconnues) ; migrations 0004.
- **Relecture avant commit** (2026-12-11) :
  - **Verrou de pile** : `ingest real` exige `REQUIRE_REAL_DATA_ALLOWED=true`, posé seulement par
    `docker-compose.real.yml`. Sans lui, la commande lancée depuis l'hôte lisait `.env` : avec
    `LLM_PROVIDER=ollama` et une base de développement encore vide, les données réelles y
    seraient entrées (le refus de mélange ne protège qu'une base déjà ingérée). Alternative
    écartée : un marqueur posé dans la base par l'amorçage de la pile réelle (plus robuste,
    mais plus de code, pour un risque déjà couvert par la variable).
  - **Erreurs de la CLI** : seules les exceptions du projet (`IngestError`, `PipelineError`,
    `RealDataError`) affichent leur message ; toute autre erreur n'est décrite que par son type,
    comme dans la commande `check` (une erreur pandas ou pyarrow peut citer une valeur ou une
    colonne).
  - `.claude/settings.json` : `.env.real` interdit à tous les niveaux, comme `.env`.
- Limites : une ingestion remplace tout (pas d'ajout d'un run isolé) ; l'ingestion réelle et
  la pile réelle n'ont pas été exécutées (données réelles : commande de l'utilisateur) ;
  le COPY est mono-processus.

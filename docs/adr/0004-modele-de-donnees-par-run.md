# ADR 0004 — Modèle de données par run, échantillons à 10 Hz

- **Statut** : accepté
- **Date** : 2026-12-01
- **Étape** : V0, étape 2 (bloc G)
- **Remplace** : le modèle `session` / `stint` décrit dans l'ADR 0003 (les rôles et les droits
  de l'ADR 0003 restent en vigueur)

## Contexte

L'agent est un assistant BI : tracer un canal le long d'un tour, superposer des tours, donner un
meilleur tour ou une pression moyenne par roue. Ces demandes portent sur les échantillons, pas
seulement sur des valeurs par tour. Les données réelles sont un fichier par run, à 100 Hz.
L'ancien modèle ne stockait que des agrégats par tour, organisés en sessions et relais.

## Décision

**Onze tables** (`db/schema.py` fait foi) :
- référentiels : `team`, `driver`, `car` (rattachée à une écurie), `circuit` ;
- roulage : `run` (circuit, voiture, pilote, type de pneu, date, températures), `lap` ;
- échantillons à 10 Hz : `sample` (temps, distance, vitesse), `tyre_sample` (format long, une
  ligne par roue) ;
- agrégats par tour : `lap_sector`, `tyre_lap` ;
- `dataset_info` : une seule ligne, nature des données (`synthetic` ou `real`).

**Choix notables :**
- `lap_id = run_id × 1000 + numéro de tour` (`pipeline.prepare.lap_id_for`) : identifiant
  déterministe, qui suppose moins de 1000 tours par run (le pipeline rejette un run au-delà).
- L'**instant** est un entier `sample_index` par tour, jamais un temps flottant en clé.
- `tyre_sample` référence `sample` : tracer une température en fonction de la distance joint les
  deux tables, l'alignement doit être garanti.
- Les clés primaires `sample (lap_id, sample_index)` et
  `tyre_sample (lap_id, position, sample_index)` servent les lectures visées, déjà triées. Pas
  d'autre index sur ces tables sans mesure.
- L'écurie d'un run est celle de sa voiture : pas de lien direct pilote-écurie.
- `tyre_type` est un texte libre : une liste fermée rejetterait les vrais types de pneus.
- Pas de contrainte `distance ≤ longueur du circuit` : des données réelles peuvent la dépasser.
- Les mesures de pneu sont nullables (trous de capteur). `NaN` et l'infini sont refusés par des
  contraintes : PostgreSQL considère `NaN` plus grand que tout, `x > 0` ne suffit pas.
- `dataset_info` permet au backend de refuser de démarrer sur des données réelles avec un
  fournisseur LLM non autorisé (mise en œuvre avec l'ingestion).

**Migration : une nouvelle base, `0002`, remplace la `0001`.** Rien n'est en production. Une
migration incrémentale supprimerait toutes les anciennes tables pour en créer d'autres.
L'identifiant change volontairement : sur un volume resté en `0001`, Alembic échoue
(« Can't locate revision identified by '0001' ») au lieu de juger la base à jour. La base de
développement est à recréer une fois (`docker compose down -v`).

## Alternatives écartées

- **Text-to-SQL** (prévu en V2, avec validation par sqlglot) : retiré. Le LLM ne génère ni code
  ni SQL ; il remplit un manifeste (`AnalysisSpec`) validé puis exécuté de façon déterministe,
  vérifiable en le comparant au manifeste attendu. Avec lui disparaît la vue dénormalisée
  `v_lap_detail`, envisagée pour aider la génération de SQL.
- **Agrégats seuls**, sans échantillons : ne permet ni courbe ni histogramme.
- **Stockage à 100 Hz** : dix fois plus de lignes pour des graphiques qui n'en ont pas besoin.
- **Tableaux PostgreSQL ou fichiers Parquet par tour** : plus compacts, mais requêtes et
  contraintes nettement plus complexes.
- **`real` (4 octets) au lieu de `double precision`** : gain modeste, au prix de l'égalité
  exacte entre les agrégats stockés et leur recalcul.

## Conséquences

- ✅ Les demandes visées s'expriment en requêtes paramétrées simples.
- ✅ L'intégrité des échantillons est garantie par la base.
- ⚠️ `tyre_sample` est la grosse table (environ un million de lignes pour 300 tours) :
  l'ingestion utilisera `COPY`, et des requêtes types seront mesurées.
- ⚠️ `compare_metadata` ne compare pas les contraintes CHECK : un test compare les conditions
  de la base migrée à celles d'une base créée depuis `db/schema.py`, et chaque contrainte a un
  cas de violation. L'autogénération d'Alembic ne les détectera pas pour autant : une révision
  qui les modifie s'écrit à la main.
- ⚠️ Dans une migration, un nom de contrainte complet se passe par `op.f()` : sinon Alembic le
  préfixe une seconde fois (`ck_lap_ck_lap_…`, défaut présent dans l'ancienne 0001).
- ✅ Les bornes physiques sont définies une fois (`db/bounds.py`) : `schema.py` en tire les CHECK,
  et le pipeline rejette toute valeur hors bornes AVANT l'insertion, avec une erreur qui ne
  cite ni la valeur ni la ligne (un message PostgreSQL contient la ligne entière). Les CHECK
  restent en base comme dernière barrière ; un test les compare aux bornes du pipeline. Ce sont
  des bornes de validité (exclure l'impossible), pas des plages de fonctionnement ; elles
  évoluent par une révision qui fige les nouvelles valeurs (la `0003` pour la première).
  Le slip ratio, sans sens près de l'arrêt, est mis à NULL sous un seuil de vitesse configurable.
- ⚠️ pandas représente une valeur absente par `NaN`, que la base refuse : le pipeline et
  l'ingestion doivent la convertir en `NULL` avant `COPY` (les données réelles ont environ
  1 % de trous sur les canaux pneus).
- ⚠️ La distance n'est stockée que dans le tour : une courbe sur tout un run a le temps en
  abscisse.

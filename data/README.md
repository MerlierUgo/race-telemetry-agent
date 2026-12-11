# Données — convention de dossiers

```
data/
├── README.md        ce fichier (commité)
├── real/            VRAIES données de télémétrie — créé localement, JAMAIS versionné
└── synthetic/       données synthétiques (même schéma que les vraies)
```

## `real/` — données réelles

- Le dossier n'existe pas dans le dépôt : le créer à la main sur son poste
  (`mkdir data/real`), puis y déposer :
  - un fichier Parquet par run (échantillons à 100 Hz) ;
  - `runs.yaml`, écrit à la main : circuits, métadonnées de chaque run et alias de
    pseudonymisation (pilote, écurie, voiture) ;
  - `mapping.yaml`, écrit à la main : correspondance entre les canaux du fichier et les noms
    canoniques, avec leurs unités.
- Format des deux fichiers : voir [Format de `runs.yaml` et `mapping.yaml`](#format-de-runsyaml-et-mappingyaml)
  (exemple aux noms inventés). Un Parquet « large » : une colonne par canal et par roue,
  une ligne par échantillon.
- **Vérifier ses fichiers** (hors ligne : ni base, ni LLM, rien n'est inséré ; l'assistant de
  code ne la lance jamais) :

  ```bash
  uv run python -m race_telemetry_agent.real_data check            # data/real par défaut
  uv run python -m race_telemetry_agent.real_data check --dir autre/dossier
  ```

  Elle passe `RealRunReader` puis `prepare_run` sur chaque run et n'affiche que : nombre de
  runs, de tours et d'échantillons, trous par champ canonique, valeurs comblées, et les erreurs
  (`run N, tour K, roue P : table.colonne hors bornes`, jamais une valeur, un nom de colonne
  source, un nom de fichier ni un nom réel). Code de sortie 1 si un run est inexploitable.
- Le refus lié au fournisseur LLM (`real_data_allowed`) s'applique à l'**ingestion** en base
  (`RealDataSource`) et au démarrage du backend (`dataset_info`), pas à cette commande.
- **Ingestion en base** : uniquement dans la pile « données réelles » (projet compose et volume
  distincts de la pile de développement), par une commande que l'utilisateur lance lui-même :
  voir le README, section « Pile données réelles ». Les données réelles n'entrent jamais dans
  la base de développement ; l'assistant de code ne lance jamais cette ingestion. La commande
  refuse de s'exécuter hors du service `ingest` de cette pile (`REQUIRE_REAL_DATA_ALLOWED`).
- Règle sans exception : **rien** sous `data/real/` n'entre dans git, pas même un `.gitkeep`.
- Double protection :
  1. `.gitignore` ignore le dossier `data/real/` entier (et l'ancien nom `data/raw/`) ;
  2. le hook pre-commit `forbid-real-data` refuse tout fichier de `data/real/` ou `data/raw/`,
     même ajouté de force (`git add -f`).
- Le dossier `data/` est aussi exclu des images Docker (`.dockerignore`), et des outils de
  qualité (mypy, ruff).

## `synthetic/` — données synthétiques

- Jeu de données de développement, généré par script avec le même schéma que les données réelles,
  et des noms de pilotes, d'écuries et de circuits inventés.
- `synthetic/config.yaml` : tous les paramètres (graine, circuits en segments, pilotes, voitures,
  types de pneus, bruit). `synthetic/fingerprint.txt` : empreinte SHA-256 des lignes canoniques,
  identique sous Windows et sous Linux ; elle change si une donnée ou un paramètre change.
- `synthetic/generated/` (ignoré par git) : figures de contrôle, `scripts/synthetic_figures.py`.
- Générateur : `race_telemetry_agent.synthetic` ; commande `python -m race_telemetry_agent.synthetic`.

L'application n'accède jamais à ces fichiers directement : elle passe par l'interface
`DataSource` (synthétique / réel / FastF1), qui ingère les données dans PostgreSQL.

## Format de `runs.yaml` et `mapping.yaml`

Exemple aux noms inventés. Tout ce qui est ci-dessous est écrit à la main dans `data/real/`.

`runs.yaml` — pilote, écurie et voiture y sont déjà des **alias** ; les identifiants entiers
viennent du rang alphabétique de l'alias.

```yaml
version: 1
circuits:
  Circuit Alpha:                  # clé orpheline (aucun run) = erreur
    length_m: 4200
    direction: clockwise          # facultatif : clockwise | counterclockwise ; absent = inconnu
    sector1_end_m: 1400
    sector2_end_m: 2900
runs:
  - run_id: 12
    file: run_12.parquet          # relatif à data/real/, sans « .. »
    circuit: Circuit Alpha
    team: Ecurie Alpha
    car: Voiture A1               # une voiture = une écurie
    driver: Pilote Alpha
    tyre_type: medium
    date: 2026-03-14              # date et températures : facultatives (absent = inconnu, NULL)
    track_temp_c: 31.5
    air_temp_c: 22.0
    incident_laps: [4]            # facultatif
    status_overrides: {6: normal} # facultatif : outlap | inlap | incident | normal
```

**Métadonnées inconnues.** `date`, `track_temp_c`, `air_temp_c` (run) et `direction` (circuit)
sont facultatives : absentes, elles valent NULL en base et ne sont **jamais remplacées par une
valeur plausible** ; l'agent répondra « non renseigné ». Une valeur présente reste contrôlée
(bornes, sens valide). Le jeu synthétique les renseigne toujours.

`mapping.yaml` — colonnes source → canaux canoniques, avec unités et plage de validité
facultative.

```yaml
version: 1
sample_rate_hz: 100
channels:
  t_lap_s:    {column: canal_a, unit: s}                      # s | ms ; repart à zéro à chaque tour
  distance_m: {column: canal_b, unit: m, valid: {min: 0, max: 8000}}   # m | km ; dans le tour
  speed_kph:  {column: canal_c, unit: kph}                    # kph | m_s | mph (« ms » refusé : ambigu)
  temp_c:                                                     # c | k | f
    unit: c
    valid: {min: 5, max: 200}      # facultatif, min et/ou max, dans l'unité SOURCE
    columns: {FL: canal_d1, FR: canal_d2, RL: canal_d3, RR: canal_d4}
  pressure_bar:   {unit: bar, columns: {FL: ..., FR: ..., RL: ..., RR: ...}}   # bar | kpa | psi
  slip_angle_deg: {unit: deg, columns: {...}}                                  # deg | rad
  slip_ratio:     {unit: ratio, columns: {...}}                                # ratio | percent
gaps:
  max_fill_samples: 0              # 0 = désactivé ; 3 recommandé (voir ci-dessous)
pipeline:
  target_rate_hz: 10
  time_tolerance_s: 0.005
  slip_ratio_min_speed_kph: 10     # slip ratio à NULL sous cette vitesse
```

- **`valid`** : vérifiée sur les valeurs présentes, avant la conversion d'unité. Une violation
  donne `run 12, canal temp_c, roue FL : hors plage de validité (mapping), 3 échantillons`.
  Les bornes de `db/bounds.py` restent des bornes de validité larges et génériques.
- **`gaps.max_fill_samples`** : un trou de `t_lap_s`, `distance_m` ou `speed_kph` d'au plus
  cette longueur est comblé par interpolation linéaire, à condition d'être entouré de valeurs du
  même tour (pas en bord de tour, pas à travers une remise à zéro). Les canaux de pneu ne sont
  jamais interpolés : ils restent NULL.

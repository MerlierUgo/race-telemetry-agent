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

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

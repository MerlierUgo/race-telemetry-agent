# Étape 02 — Données synthétiques, rôles Postgres et DataSource

> Brouillon : étape en cours. Le journal sera rédigé à la clôture (`/close-step`) ; seules les
> notes à ne pas perdre sont consignées ici.

## Limites connues

- `python-dateutil` (tiré par pandas) est maintenu sous la 3 par une contrainte uv dans le
  `pyproject.toml` racine, la majeure 4.0.0 (2026-11-01) étant jugée trop récente. **À
  réexaminer** : lever la contrainte, relancer les tests et vérifier l'empreinte des données.
- Données synthétiques : les anomalies ne concernent que les essais et la course.

## Notes pour la suite

- V2 : une vue dénormalisée `v_lap_detail` aidera le text-to-SQL (non créée en V0).

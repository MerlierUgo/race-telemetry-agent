"""Bornes de validité : remplace les CHECK de six colonnes décimales.

Révision : 0003
Précédente : 0002
Créée le : 2026-12-02

Les bornes sont des bornes de VALIDITÉ (exclure l'impossible), pas des plages de
fonctionnement. Les plages plus fines, propres à une source, se déclarent dans le mapping des
données réelles. Chaque borne reprend `db/bounds.py` à la date de cette révision ; la
migration est figée : elle n'importe ni `db/bounds.py` ni `db/schema.py`. Le test
`test_migrated_check_conditions_match_schema` vérifie que la base migrée correspond au schéma
actuel.

| contrainte                   | 0002                         | 0003                          |
|------------------------------|------------------------------|-------------------------------|
| circuit.length_valid         | > 0                          | > 0 et <= 50000               |
| run.track_temp_range         | entre -40 et 80              | entre 0 et 100                |
| run.air_temp_range           | entre -40 et 80              | entre 0 et 100                |
| lap.lap_time_valid           | > 0                          | > 0 et <= 2000                |
| tyre_sample.pressure_valid   | > 0                          | > 0 et <= 5                   |
| tyre_sample.slip_ratio_valid | fini                         | entre -180 et 180             |

Ajouter une contrainte valide les lignes existantes : si une valeur déjà en base sort des
nouvelles bornes, la migration échoue (et ne change rien : DDL transactionnel). Elle ne cite
jamais la ligne fautive dans ses propres messages, mais PostgreSQL, lui, le fait : sur une base
contenant des données réelles, ne pas copier ce message dans un ticket ou un log partagé.

Exécutée en tant que telemetry_owner.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "telemetry"

# (table, nom court, condition avant (0002), condition après (0003))
CHECKS: tuple[tuple[str, str, str, str], ...] = (
    (
        "circuit",
        "length_valid",
        "length_m > 0 AND length_m < 'Infinity'",
        "length_m > 0 AND length_m <= 50000",
    ),
    (
        "run",
        "track_temp_range",
        "track_temp_c BETWEEN -40 AND 80",
        "track_temp_c BETWEEN 0 AND 100",
    ),
    (
        "run",
        "air_temp_range",
        "air_temp_c BETWEEN -40 AND 80",
        "air_temp_c BETWEEN 0 AND 100",
    ),
    (
        "lap",
        "lap_time_valid",
        "lap_time_s > 0 AND lap_time_s < 'Infinity'",
        "lap_time_s > 0 AND lap_time_s <= 2000",
    ),
    (
        "tyre_sample",
        "pressure_valid",
        "pressure_bar > 0 AND pressure_bar < 'Infinity'",
        "pressure_bar > 0 AND pressure_bar <= 5",
    ),
    (
        "tyre_sample",
        "slip_ratio_valid",
        "slip_ratio > '-Infinity' AND slip_ratio < 'Infinity'",
        "slip_ratio BETWEEN -180 AND 180",
    ),
)


def _replace(table: str, name: str, condition: str) -> None:
    # op.f : nom définitif, sans second préfixe par la convention de nommage.
    constraint = op.f(f"ck_{table}_{name}")
    op.drop_constraint(constraint, table, schema=SCHEMA, type_="check")
    op.create_check_constraint(constraint, table, condition, schema=SCHEMA)


def upgrade() -> None:
    for table, name, _before, after in CHECKS:
        _replace(table, name, after)


def downgrade() -> None:
    for table, name, before, _after in CHECKS:
        _replace(table, name, before)

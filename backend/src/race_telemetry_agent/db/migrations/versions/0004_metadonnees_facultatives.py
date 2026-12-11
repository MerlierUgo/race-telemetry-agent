"""Métadonnées inconnues : date, températures du run et sens du circuit deviennent facultatifs.

Révision : 0004
Précédente : 0003
Créée le : 2026-12-03

`NULL` signifie « inconnu » : une valeur absente de la source n'est jamais remplacée par une
valeur plausible, et l'agent répondra « non renseigné ». Les CHECK existants (bornes, sens
valide) ne changent pas : une condition évaluée à `NULL` est acceptée par PostgreSQL.

| colonne                | 0003     | 0004      |
|------------------------|----------|-----------|
| run.run_date           | NOT NULL | nullable  |
| run.track_temp_c       | NOT NULL | nullable  |
| run.air_temp_c         | NOT NULL | nullable  |
| circuit.direction      | NOT NULL | nullable  |

`downgrade` remet NOT NULL : il échoue (sans rien changer) si une valeur inconnue est déjà
en base, ce qui est voulu : on ne remplace pas un inconnu par une valeur inventée.

Exécutée en tant que telemetry_owner.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "telemetry"
COLUMNS: tuple[tuple[str, str], ...] = (
    ("run", "run_date"),
    ("run", "track_temp_c"),
    ("run", "air_temp_c"),
    ("circuit", "direction"),
)


def upgrade() -> None:
    for table, column in COLUMNS:
        op.execute(f"ALTER TABLE {SCHEMA}.{table} ALTER COLUMN {column} DROP NOT NULL")


def downgrade() -> None:
    for table, column in COLUMNS:
        op.execute(f"ALTER TABLE {SCHEMA}.{table} ALTER COLUMN {column} SET NOT NULL")

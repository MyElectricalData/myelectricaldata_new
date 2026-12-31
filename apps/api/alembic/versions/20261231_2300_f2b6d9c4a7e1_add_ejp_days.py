"""Add ejp_days table (calendrier EJP d'EDF, MED-322)

Revision ID: f2b6d9c4a7e1
Revises: d7a3f1c8e5b2
Create Date: 2026-12-31 23:00:00

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision: str = "f2b6d9c4a7e1"
down_revision: Union[str, None] = "d7a3f1c8e5b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def table_exists(table_name: str) -> bool:
    """Vérifie si une table existe déjà dans la base de données."""
    return table_name in inspect(op.get_bind()).get_table_names()


def upgrade() -> None:
    # init_db peut avoir créé la table (create_all) avant le passage d'Alembic
    if not table_exists("ejp_days"):
        op.create_table(
            "ejp_days",
            sa.Column("id", sa.String(), nullable=False),
            sa.Column("date", sa.Date(), nullable=False),
            sa.Column("is_peak", sa.Boolean(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_ejp_days_date", "ejp_days", ["date"], unique=True)


def downgrade() -> None:
    if table_exists("ejp_days"):
        op.drop_index("ix_ejp_days_date", table_name="ejp_days")
        op.drop_table("ejp_days")

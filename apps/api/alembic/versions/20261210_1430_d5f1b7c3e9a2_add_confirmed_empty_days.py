"""Add confirmed_empty_days (jours anciens confirmés sans mesure, mode client, MED-191)

Revision ID: d5f1b7c3e9a2
Revises: c3e7a9f1d2b4
Create Date: 2026-12-10 14:30:00

Le client mémorise les trous Enedis (succès sans point de la passerelle, issue #253) pour ne plus les
redemander à chaque synchro. Table neuve sans clé étrangère, inoffensive sur la base de la passerelle,
qui joue aussi cette migration. `granularity` en VARCHAR : aucun type enum PostgreSQL créé.
Idempotente : une base SQLite neuve est amorcée par create_all puis stamp.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision: str = "d5f1b7c3e9a2"
down_revision: Union[str, None] = "c3e7a9f1d2b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "confirmed_empty_days"


def _has_table() -> bool:
    if op.get_context().as_sql:
        return False  # SQL hors ligne (--sql) : aucune connexion à inspecter
    return inspect(op.get_bind()).has_table(TABLE)


def upgrade() -> None:
    if _has_table():
        return
    op.create_table(
        TABLE,
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("usage_point_id", sa.String(length=14), nullable=False),
        sa.Column("data_type", sa.String(length=20), nullable=False),
        sa.Column("granularity", sa.String(length=10), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("usage_point_id", "data_type", "granularity", "day", name="uq_confirmed_empty_days"),
    )


def downgrade() -> None:
    if op.get_context().as_sql or inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)

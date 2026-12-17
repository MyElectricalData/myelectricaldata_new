"""Add client_version_daily (historique quotidien des versions de clients, MED-249)

Revision ID: a8c4e2f6b3d1
Revises: f7b3d9e1a5c2
Create Date: 2026-12-17 01:00:00

Une ligne par (jour UTC, famille d'outil, version) : nombre de comptes vus ce jour-là, agrégé depuis
la table des versions de clients par la tâche du leader. Aucune donnée par compte, aucune clé
étrangère. Table neuve et additive, aucune donnée existante touchée. Inoffensive sur la base SQLite du
client, qui joue aussi cette migration sans y écrire. Idempotente : une base SQLite neuve est amorcée
par create_all puis stamp.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision: str = "a8c4e2f6b3d1"
down_revision: Union[str, None] = "f7b3d9e1a5c2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "client_version_daily"


def _has_table() -> bool:
    if op.get_context().as_sql:
        return False  # SQL hors ligne (--sql) : aucune connexion à inspecter
    return inspect(op.get_bind()).has_table(TABLE)


def upgrade() -> None:
    if _has_table():
        return
    op.create_table(
        TABLE,
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("family", sa.String(length=64), nullable=False),
        sa.Column("version", sa.String(length=32), nullable=False),
        sa.Column("users", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("day", "family", "version", name="uq_client_version_daily"),
    )
    op.create_index("ix_client_version_daily_day", TABLE, ["day"])


def downgrade() -> None:
    if op.get_context().as_sql or inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)

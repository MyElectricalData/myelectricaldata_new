"""Add user_client_versions (versions des clients vues par la passerelle, MED-249)

Revision ID: f7b3d9e1a5c2
Revises: e6a2c8f4b1d7
Create Date: 2026-12-16 02:00:00

Une ligne par (utilisateur, famille d'outil) : famille et version tirées du premier jeton du
User-Agent des appels authentifiés par client_secret, pour l'administration. Table neuve et
additive : clé étrangère vers users (ON DELETE CASCADE), aucune donnée existante touchée.
Inoffensive sur la base SQLite du client, qui joue aussi cette migration sans y écrire.
Idempotente : une base SQLite neuve est amorcée par create_all puis stamp.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision: str = "f7b3d9e1a5c2"
down_revision: Union[str, None] = "e6a2c8f4b1d7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "user_client_versions"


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
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("family", sa.String(length=64), nullable=False),
        sa.Column("version", sa.String(length=32), nullable=False),
        sa.Column("user_agent", sa.String(length=256), nullable=False),
        sa.Column("first_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "family", name="uq_user_client_versions"),
    )
    op.create_index("ix_user_client_versions_user_id", TABLE, ["user_id"])


def downgrade() -> None:
    if op.get_context().as_sql or inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)

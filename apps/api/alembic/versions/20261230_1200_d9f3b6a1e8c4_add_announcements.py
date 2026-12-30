"""Add announcements (messages d'information affichés en bandeau, MED-317)

Revision ID: d9f3b6a1e8c4
Revises: c5e8a2d7f1b4
Create Date: 2026-12-30 12:00:00

Table neuve et additive : aucune donnée existante touchée. Inoffensive sur la base du client, qui joue
aussi cette migration sans y écrire (il lit les messages à la passerelle).
Idempotente : une base SQLite neuve est amorcée par create_all puis stamp.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision: str = "d9f3b6a1e8c4"
down_revision: Union[str, None] = "c5e8a2d7f1b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "announcements"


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
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("severity", sa.String(length=32), nullable=False),
        sa.Column("link", sa.String(length=500), nullable=True),
        sa.Column("before_version", sa.String(length=32), nullable=True),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sqlite_autoincrement=True,  # un identifiant supprimé n'est jamais redonné
    )


def downgrade() -> None:
    if op.get_context().as_sql or inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)

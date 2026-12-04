"""Add analysis_period to users (période d'analyse du client local, MED-38)

Revision ID: c3e7a9f1d2b4
Revises: b8d1f3a5c7e9
Create Date: 2026-12-05 10:00:00

Colonne JSON nullable : NULL = aucune préférence enregistrée, les exports Home Assistant et MQTT gardent
l'année civile. Inoffensive sur la base de la passerelle, qui joue aussi cette migration. Idempotente : une
base SQLite neuve est amorcée par create_all puis stamp.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision: str = "c3e7a9f1d2b4"
down_revision: Union[str, None] = "b8d1f3a5c7e9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COLUMN = "analysis_period"


def _columns() -> set[str]:
    return {c["name"] for c in inspect(op.get_bind()).get_columns("users")}


def upgrade() -> None:
    if COLUMN not in _columns():
        op.add_column("users", sa.Column(COLUMN, sa.JSON(), nullable=True))


def downgrade() -> None:
    if COLUMN in _columns():
        # batch : SQLite recrée la table au besoin pour retirer une colonne
        with op.batch_alter_table("users") as batch:
            batch.drop_column(COLUMN)

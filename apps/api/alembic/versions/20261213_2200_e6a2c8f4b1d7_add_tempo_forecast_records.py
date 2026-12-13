"""Add tempo_forecast_records (historique des prévisions Tempo émises, MED-238)

Revision ID: e6a2c8f4b1d7
Revises: d5f1b7c3e9a2
Create Date: 2026-12-13 22:00:00

La passerelle garde chaque prévision Tempo qu'elle calcule (jour du calcul, jour visé, version du
modèle) pour mesurer sa vraie justesse contre les couleurs publiées par RTE. Table neuve sans clé
étrangère : inoffensive sur la base SQLite du client, qui joue aussi cette migration sans y écrire.
Idempotente : une base SQLite neuve est amorcée par create_all puis stamp.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision: str = "e6a2c8f4b1d7"
down_revision: Union[str, None] = "d5f1b7c3e9a2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE = "tempo_forecast_records"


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
        sa.Column("reference_date", sa.Date(), nullable=False),
        sa.Column("target_date", sa.Date(), nullable=False),
        sa.Column("horizon", sa.Integer(), nullable=False),
        sa.Column("model_version", sa.String(length=32), nullable=False),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("probability_blue", sa.Float(), nullable=False),
        sa.Column("probability_white", sa.Float(), nullable=False),
        sa.Column("probability_red", sa.Float(), nullable=False),
        sa.Column("most_likely", sa.String(length=10), nullable=False),
        sa.Column("forecast_type", sa.String(length=20), nullable=False),
        sa.Column("consumption_mw", sa.Float(), nullable=True),
        sa.Column("solar_mw", sa.Float(), nullable=True),
        sa.Column("wind_mw", sa.Float(), nullable=True),
        sa.Column("normalized_consumption", sa.Float(), nullable=True),
        sa.Column("threshold_white_red", sa.Float(), nullable=True),
        sa.Column("threshold_red", sa.Float(), nullable=True),
        sa.Column("blue_remaining", sa.Integer(), nullable=False),
        sa.Column("white_remaining", sa.Integer(), nullable=False),
        sa.Column("red_remaining", sa.Integer(), nullable=False),
        sa.Column("has_generation", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("reference_date", "target_date", "model_version", name="uq_tempo_forecast_records"),
    )
    op.create_index("ix_tempo_forecast_records_reference_date", TABLE, ["reference_date"])
    op.create_index("ix_tempo_forecast_records_target_date", TABLE, ["target_date"])


def downgrade() -> None:
    if op.get_context().as_sql or inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)

"""Historique quotidien agrégé des versions de clients (MED-249).

Une ligne par (jour UTC, famille, version) : nombre de comptes vus ce jour-là avec cette version. Aucune
donnée par compte. Écrite par la tâche du leader (services/client_version_history.py) ; le mode client
n'y écrit rien.
"""

from datetime import date

from sqlalchemy import Date, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class ClientVersionDaily(Base):
    __tablename__ = "client_version_daily"
    __table_args__ = (UniqueConstraint("day", "family", "version", name="uq_client_version_daily"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    day: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    family: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    users: Mapped[int] = mapped_column(Integer, nullable=False)

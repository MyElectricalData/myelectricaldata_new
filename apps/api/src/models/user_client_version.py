"""Dernière version vue de chaque famille d'outil d'un utilisateur (MED-249)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class UserClientVersion(Base):
    """Une ligne par (utilisateur, famille) : un même client_secret peut servir plusieurs outils.

    DateTime(timezone=True) et non TZDateTime : SQLite (client local) relit des dates naïves, que
    l'administration sérialise en UTC ; la table n'y est de toute façon jamais écrite (mode client).
    Pas de relation côté User : la suppression d'un compte passe par ON DELETE CASCADE.
    """

    __tablename__ = "user_client_versions"
    __table_args__ = (UniqueConstraint("user_id", "family", name="uq_user_client_versions"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    family: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    user_agent: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

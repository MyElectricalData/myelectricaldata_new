"""Message d'information affiché en bandeau dans les clients et sur le site de la passerelle (MED-317)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, TimestampMixin, TZDateTime


class Announcement(Base, TimestampMixin):
    """Texte rédigé par un administrateur. Rien n'est envoyé : clients et site viennent le lire.

    `severity` est une chaîne libre en base : une gravité ajoutée plus tard ne demande pas de migration.
    `revision` augmente quand le contenu affiché change, pour réafficher un message déjà fermé.
    """

    __tablename__ = "announcements"
    # SQLite redonnerait l'identifiant du dernier message supprimé : fermé dans un navigateur, le suivant n'y paraîtrait pas
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(String(32), nullable=False)
    link: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # « Avant X » : versions du client visées ; NULL = tout le monde
    before_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Début inclus, fin exclue
    starts_at: Mapped[datetime | None] = mapped_column(TZDateTime(), nullable=True)
    ends_at: Mapped[datetime | None] = mapped_column(TZDateTime(), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")

from datetime import UTC, datetime

from sqlalchemy import Boolean, Column, Date, String

from .base import Base, TZDateTime


class EjpDay(Base):
    """Calendrier EJP d'EDF (issue #299) : un jour du 1er novembre au 31 mars, en pointe mobile ou non

    Un jour d'hiver absent est inconnu. D'avril à octobre, il n'y a pas de jour EJP : rien n'est enregistré.
    """

    __tablename__ = "ejp_days"

    id = Column(String, primary_key=True)  # Format : YYYY-MM-DD
    # Jour civil (heure de Paris) : une date, pas un instant, pour éviter les décalages UTC
    date = Column(Date, nullable=False, unique=True, index=True)
    is_peak = Column(Boolean, nullable=False)
    updated_at: Column[datetime] = Column(TZDateTime(), default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC))

    def __repr__(self) -> str:
        return f"<EjpDay(date={self.id}, is_peak={self.is_peak})>"

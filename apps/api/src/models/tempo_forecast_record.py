"""Historique des prévisions Tempo émises par la passerelle (MED-238).

Une ligne par (jour du calcul, jour visé, version du modèle) : le dernier calcul du jour l'emporte.
Les jours déjà publiés par RTE (sortis à 100 %) n'y sont jamais écrits : ils fausseraient la
justesse mesurée. Table neuve, sans clé étrangère ; le mode client n'y écrit rien.
"""

from datetime import date, datetime

from sqlalchemy import Boolean, Date, Float, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, TZDateTime


class TempoForecastRecord(Base):
    __tablename__ = "tempo_forecast_records"
    __table_args__ = (
        UniqueConstraint("reference_date", "target_date", "model_version", name="uq_tempo_forecast_records"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    reference_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    target_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    horizon: Mapped[int] = mapped_column(Integer, nullable=False)
    model_version: Mapped[str] = mapped_column(String(32), nullable=False)
    computed_at: Mapped[datetime] = mapped_column(TZDateTime(), nullable=False)

    probability_blue: Mapped[float] = mapped_column(Float, nullable=False)
    probability_white: Mapped[float] = mapped_column(Float, nullable=False)
    probability_red: Mapped[float] = mapped_column(Float, nullable=False)
    most_likely: Mapped[str] = mapped_column(String(10), nullable=False)
    forecast_type: Mapped[str] = mapped_column(String(20), nullable=False)

    # Entrées du calcul (None : donnée RTE absente pour ce jour)
    consumption_mw: Mapped[float | None] = mapped_column(Float, nullable=True)
    solar_mw: Mapped[float | None] = mapped_column(Float, nullable=True)
    wind_mw: Mapped[float | None] = mapped_column(Float, nullable=True)
    normalized_consumption: Mapped[float | None] = mapped_column(Float, nullable=True)
    threshold_white_red: Mapped[float | None] = mapped_column(Float, nullable=True)
    threshold_red: Mapped[float | None] = mapped_column(Float, nullable=True)
    blue_remaining: Mapped[int] = mapped_column(Integer, nullable=False)
    white_remaining: Mapped[int] = mapped_column(Integer, nullable=False)
    red_remaining: Mapped[int] = mapped_column(Integer, nullable=False)
    has_generation: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    def __repr__(self) -> str:
        return (
            f"<TempoForecastRecord({self.reference_date} -> {self.target_date}, "
            f"v{self.model_version}, {self.most_likely})>"
        )

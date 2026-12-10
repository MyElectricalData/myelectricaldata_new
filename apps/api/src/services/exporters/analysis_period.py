"""Période d'analyse du client local (MED-38) : préférence persistée et fenêtres annuelles des exports.

La préférence est choisie dans l'interface (« Période d'analyse » : année Tempo, glissante, calendaire ou date
personnalisée) et enregistrée sur l'utilisateur local (`users.analysis_period`). Les exports Home Assistant,
MQTT (MED-38) et VictoriaMetrics (MED-177, `period="this_year"`) en tirent leur fenêtre « année en cours ».
NULL = rien d'enregistré : année civile, comportement d'avant, pour ne pas changer le sens de `current_year`,
`this_year_*` des installations existantes.

La saison Tempo réglementaire (1er septembre au 31 août, jours rouges et blancs restants) n'en dépend pas.
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

Preset = Literal["rolling", "calendar", "tempo", "custom"]


def max_day_of_month(month: int) -> int:
    """Dernier jour proposé pour un mois : un jour qui existe CHAQUE année (février plafonne à 28)."""
    return calendar.monthrange(2001, month)[1]


class CustomDate(BaseModel):
    day: int = Field(ge=1, le=31)
    month: int = Field(ge=1, le=12)


class AnalysisPeriod(BaseModel):
    """Préférence validée et normalisée : jour ramené au mois (31/09 → 30/09), date ignorée hors `custom`."""

    preset: Preset
    custom_date: CustomDate | None = None

    @model_validator(mode="after")
    def _normalize(self) -> "AnalysisPeriod":
        if self.preset != "custom":
            self.custom_date = None
        elif self.custom_date is None:
            raise ValueError("custom_date est obligatoire pour une date personnalisée")
        else:
            self.custom_date.day = min(self.custom_date.day, max_day_of_month(self.custom_date.month))
        return self


def _shift_years(day: date, years: int) -> date:
    """Même jour `years` ans plus tôt ou plus tard, ramené au dernier jour du mois (29/02 → 28/02)."""
    year = day.year + years
    return day.replace(year=year, day=min(day.day, calendar.monthrange(year, day.month)[1]))


def _reference(period: dict[str, Any] | None) -> tuple[int, int] | None:
    """(jour, mois) de début des périodes ; None = année glissante. NULL = année civile (compatibilité)."""
    if not period:
        return (1, 1)
    preset = period.get("preset")
    if preset == "calendar":
        return (1, 1)
    if preset == "tempo":
        return (1, 9)
    custom = period.get("custom_date") if preset == "custom" else None
    if custom:
        month = int(custom["month"])
        return (min(int(custom["day"]), max_day_of_month(month)), month)
    return None  # rolling, ou custom sans date : année glissante, comme le front


def analysis_year_window(period: dict[str, Any] | None, today: date) -> tuple[date, date]:
    """Fenêtre « année en cours » des exports : du dernier jour de référence <= aujourd'hui jusqu'à hier inclus.

    Le jour de référence lui-même donne une fenêtre vide (début = aujourd'hui, fin = hier), comme l'année civile
    au 1er janvier. Année glissante : d'aujourd'hui moins un an jusqu'à hier.
    """
    end = today - timedelta(days=1)
    ref = _reference(period)
    if ref is None:
        return _shift_years(today, -1), end
    day, month = ref
    start = date(today.year, month, day)
    if start > today:
        start = date(today.year - 1, month, day)
    return start, end


def analysis_previous_window(start: date, end: date) -> tuple[date, date]:
    """Même plage un an avant (comparaison N-1 à durée égale)."""
    return _shift_years(start, -1), _shift_years(end, -1)


async def load_analysis_period(db: AsyncSession, usage_point_id: str) -> dict[str, Any] | None:
    """Préférence du propriétaire du PDL, None si rien n'est enregistré (ou PDL inconnu)."""
    from ...models import User
    from ...models.pdl import PDL

    result = await db.execute(
        select(User.analysis_period).join(PDL, PDL.user_id == User.id).where(PDL.usage_point_id == usage_point_id).limit(1)
    )
    return result.scalar_one_or_none()

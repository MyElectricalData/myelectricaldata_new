"""Jours Tempo restants de la saison : une seule règle pour Home Assistant, MQTT et VictoriaMetrics (issue #298)

Un jour annoncé n'est plus disponible : restants = quota - jours passés - jours déjà annoncés (aujourd'hui,
demain), au moins 0. Même règle que la page Tempo.
"""

from datetime import date
from typing import TypedDict

from sqlalchemy import String, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models.tempo_day import TempoColor, TempoDay

WHITE_QUOTA = 43
RED_QUOTA = 22


class TempoBalance(TypedDict):
    """Décompte d'une couleur dans la saison"""

    used: int  # jours passés, aujourd'hui non compris
    remaining: int
    reserved_known_days: int  # aujourd'hui et demain, s'ils sont connus
    quota: int


def tempo_season(day: date) -> tuple[date, date]:
    """Premier et dernier jour de la saison Tempo de `day` : du 1er septembre au 31 août"""
    start_year = day.year if day.month >= 9 else day.year - 1
    return date(start_year, 9, 1), date(start_year + 1, 8, 31)


def tempo_quotas(day: date) -> dict[TempoColor, int]:
    """Jours de chaque couleur dans la saison de `day` : 300 bleus, 301 quand elle contient un 29 février"""
    start, end = tempo_season(day)
    blue = (end - start).days + 1 - WHITE_QUOTA - RED_QUOTA
    return {TempoColor.BLUE: blue, TempoColor.WHITE: WHITE_QUOTA, TempoColor.RED: RED_QUOTA}


async def tempo_season_balance(db: AsyncSession, today: date) -> dict[TempoColor, TempoBalance]:
    """Jours passés, annoncés et restants de chaque couleur dans la saison de `today`"""
    start, end = tempo_season(today)
    quotas = tempo_quotas(today)
    balance: dict[TempoColor, TempoBalance] = {}

    for color in TempoColor:
        count = select(func.count(TempoDay.id)).where(cast(TempoDay.color, String) == color.value)
        # TempoDay.id est la date au format YYYY-MM-DD
        past = count.where(TempoDay.id >= start.isoformat(), TempoDay.id < today.isoformat())
        known = count.where(TempoDay.id >= today.isoformat(), TempoDay.id <= end.isoformat())
        used = (await db.execute(past)).scalar() or 0
        reserved = (await db.execute(known)).scalar() or 0
        balance[color] = {
            "used": used,
            "remaining": max(quotas[color] - used - reserved, 0),
            "reserved_known_days": reserved,
            "quota": quotas[color],
        }

    return balance

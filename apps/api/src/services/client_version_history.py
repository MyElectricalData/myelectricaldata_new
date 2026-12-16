"""Historique quotidien agrégé des versions de clients (MED-249).

La table des versions de clients ne garde que la DERNIÈRE version vue par (compte, famille). Pour suivre
l'adoption d'une release, la tâche du leader en tire, pour le jour UTC en cours, le nombre de comptes vus ce
jour-là par (famille, version) et l'écrit dans `client_version_daily`. Seul le jour courant est réécrit :
`last_seen` avance avec le temps, un jour passé recalculé perdrait les comptes revus depuis. La dernière
écriture avant minuit fige donc le jour (au plus un intervalle de la tâche de retard).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Optional

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.client_version_daily import ClientVersionDaily
from ..models.user_client_version import UserClientVersion
from .client_versions import version_sort_key

# Jours gardés : un an et un peu plus, pour comparer d'une année sur l'autre ; au-delà, purgés à chaque passage
RETENTION_DAYS = 400


async def snapshot_day(db: AsyncSession, now: Optional[datetime] = None) -> int:
    """Réécrit les lignes du jour UTC courant (une transaction) ; rend le nombre de lignes écrites."""
    now = now or datetime.now(UTC)
    day = now.astimezone(UTC).date()
    start = datetime.combine(day, time.min, tzinfo=UTC)
    rows = (
        await db.execute(
            select(UserClientVersion.family, UserClientVersion.version, func.count())
            .where(UserClientVersion.last_seen >= start, UserClientVersion.last_seen < start + timedelta(days=1))
            .group_by(UserClientVersion.family, UserClientVersion.version)
        )
    ).all()
    await db.execute(delete(ClientVersionDaily).where(ClientVersionDaily.day == day))
    await db.execute(delete(ClientVersionDaily).where(ClientVersionDaily.day < day - timedelta(days=RETENTION_DAYS)))
    db.add_all(ClientVersionDaily(day=day, family=family, version=version, users=count) for family, version, count in rows)
    await db.commit()
    return len(rows)


async def history(db: AsyncSession, family: str, days: int, today: Optional[date] = None) -> dict[str, Any]:
    """Points par jour (du plus ancien au plus récent) d'une famille, sur les `days` derniers jours."""
    today = today or datetime.now(UTC).date()
    rows = (
        await db.execute(
            select(ClientVersionDaily.day, ClientVersionDaily.version, ClientVersionDaily.users)
            .where(ClientVersionDaily.family == family, ClientVersionDaily.day > today - timedelta(days=days))
            .order_by(ClientVersionDaily.day)
        )
    ).all()
    points: dict[date, dict[str, int]] = {}
    for day, version, users in rows:
        points.setdefault(day, {})[version] = users
    versions = sorted({v for _, v, _ in rows}, key=version_sort_key, reverse=True)
    return {
        "family": family,
        "days": days,
        "versions": versions,
        "points": [{"day": day.isoformat(), "versions": counts} for day, counts in points.items()],
    }

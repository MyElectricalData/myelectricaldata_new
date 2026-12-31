"""Messages d'information : lecture en cache partagé et ciblage par version du client (MED-317).

C'est la passerelle qui décide qui voit quoi : la logique d'un client installé ne se corrige plus.
Le cache garde TOUS les messages actifs, avec leur fenêtre et leur version visée ; dates et ciblage se
jugent à chaque lecture. Mettre en cache une liste déjà filtrée montrerait à tous le message destiné au
premier lecteur, ou garderait un message après sa fin.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Announcement, User, UserClientVersion
from .cache import cache_service
from .client_versions import AMBIGUOUS_MED_VERSION, MED_CLIENT_FAMILY, parse_client_ua

logger = logging.getLogger(__name__)

# À changer avec le format des entrées : deux versions de la passerelle se côtoient pendant un déploiement
CACHE_KEY = "announcements:active:v1"
# Court : borne aussi la durée d'une liste relue juste avant une écriture et mise en cache juste après
CACHE_TTL_SECONDS = 60
# Au-delà, le compte n'est plus considéré comme utilisant un client
RECENT_CLIENT = timedelta(days=30)

PUBLIC_FIELDS = ("id", "title", "body", "severity", "link", "revision")
_SEVERITY_ORDER = {"end_of_support": 0, "warning": 1}

_VERSION_PREFIX = re.compile(r"[0-9]+(?:\.[0-9]+)*")


def _version_parts(version: str) -> Optional[tuple[int, ...]]:
    """Numéro sans son suffixe (2.70.0rc1 vaut 2.70.0) ni ses zéros finaux (2.70 vaut 2.70.0)."""
    match = _VERSION_PREFIX.match(version)
    if match is None:
        return None
    parts = [int(part) for part in match[0].split(".")]
    while parts and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def is_version_targeted(version: Optional[str], before_version: Optional[str]) -> bool:
    """Vrai si un message « avant `before_version` » concerne ce client ; sans version visée, toujours.

    `1.0` est codé en dur dans les clients 1.9.0 à 2.0.0 : toujours ancien. Une version illisible n'est
    jamais visée : mieux vaut se taire que demander une mise à jour à un client à jour.
    """
    if not before_version:
        return True
    if not version:
        return False
    if version == AMBIGUOUS_MED_VERSION:
        return True
    mine, limit = _version_parts(version), _version_parts(before_version)
    return mine is not None and limit is not None and mine < limit


def client_version_from_ua(user_agent: Optional[str]) -> Optional[str]:
    """Version annoncée par un client MyElectricalData, None pour tout autre outil."""
    info = parse_client_ua(user_agent)
    return info.version if info is not None and info.family == MED_CLIENT_FAMILY else None


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value is not None else None


def _cache_entry(row: Announcement) -> dict[str, Any]:
    return {
        **{field: getattr(row, field) for field in PUBLIC_FIELDS},
        "before_version": row.before_version,
        "starts_at": _iso(row.starts_at),
        "ends_at": _iso(row.ends_at),
    }


async def _active_entries(db: AsyncSession) -> list[dict[str, Any]]:
    cached = await cache_service.get_raw(CACHE_KEY)
    if cached is not None:
        try:
            entries: list[dict[str, Any]] = json.loads(cached)
            return entries
        except ValueError:
            logger.warning("[ANNOUNCEMENTS] Cache illisible, relecture en base")
    rows = (await db.scalars(select(Announcement).where(Announcement.active.is_(True)))).all()
    entries = [_cache_entry(row) for row in rows]
    # Liste vide comprise : c'est le cas courant
    await cache_service.set_raw(CACHE_KEY, json.dumps(entries), ttl=CACHE_TTL_SECONDS)
    return entries


async def invalidate_cache() -> None:
    """À appeler APRÈS le commit, sinon une lecture concurrente remettrait l'ancienne liste en cache."""
    await cache_service.delete(CACHE_KEY)


def _in_window(entry: dict[str, Any], now: datetime) -> bool:
    starts_at, ends_at = entry["starts_at"], entry["ends_at"]
    if starts_at and now < datetime.fromisoformat(starts_at):
        return False
    return not (ends_at and now >= datetime.fromisoformat(ends_at))


async def visible_announcements(db: AsyncSession, client_version: Optional[str]) -> list[dict[str, Any]]:
    """Messages à afficher maintenant à un client de cette version, le plus grave puis le plus récent d'abord."""
    now = datetime.now(UTC)
    visible = [
        entry
        for entry in await _active_entries(db)
        if _in_window(entry, now) and is_version_targeted(client_version, entry["before_version"])
    ]
    visible.sort(key=lambda entry: (_SEVERITY_ORDER.get(entry["severity"], 2), -entry["id"]))
    return [{field: entry[field] for field in PUBLIC_FIELDS} for entry in visible]


async def recent_client_version(db: AsyncSession, user_id: str) -> Optional[str]:
    """Version du client MyElectricalData du compte, None s'il n'en a pas vu depuis RECENT_CLIENT."""
    version: Optional[str] = await db.scalar(
        select(UserClientVersion.version).where(
            UserClientVersion.user_id == user_id,
            UserClientVersion.family == MED_CLIENT_FAMILY,
            UserClientVersion.last_seen > datetime.now(UTC) - RECENT_CLIENT,
        )
    )
    return version


async def count_targeted_accounts(db: AsyncSession, before_version: Optional[str]) -> int:
    """Comptes actifs qui verraient le message ; la comparaison des versions se fait en Python."""
    if not before_version:
        return await db.scalar(select(func.count()).select_from(User).where(User.is_active.is_(True))) or 0
    rows = await db.execute(
        select(UserClientVersion.version, func.count())
        .join(User, User.id == UserClientVersion.user_id)
        .where(
            User.is_active.is_(True),
            UserClientVersion.family == MED_CLIENT_FAMILY,
            UserClientVersion.last_seen > datetime.now(UTC) - RECENT_CLIENT,
        )
        .group_by(UserClientVersion.version)
    )
    return sum(count for version, count in rows.all() if is_version_targeted(version, before_version))

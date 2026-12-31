"""Calendrier EJP d'EDF : jours de pointe mobile (issue #299, MED-322)

Source : API EDF non documentée `calendrier-jours-effacement` (celle du site d'EDF), qui rend le statut de chaque jour
d'une plage : EJP, NON_EJP ou HORS_PERIODE_EJP. Mesuré le 31/12/2026 :
- historique depuis la saison 2019-2020 ; avant, HORS_PERIODE_EJP même en hiver ;
- une saison par requête : une plage de 14 mois est refusée (500) ;
- un jour futur pas encore annoncé est rendu NON_EJP : rien n'est enregistré au-delà d'aujourd'hui ;
- 22 jours par saison est un maximum (15 en 2019-2020) : le compte n'est jamais complété.
"""

import logging
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any, cast

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.ejp_day import EjpDay
from .edf_zen_flex import USER_AGENT, paris_today
from .exporters.ejp_rule import EJP_CALENDAR_START

logger = logging.getLogger(__name__)

CALENDAR_URL = "https://api-commerce.edf.fr/commerce/activet/v1/calendrier-jours-effacement"
# Sans ces deux en-têtes, EDF répond 400
HEADERS = {
    "Accept": "application/json",
    "User-Agent": USER_AGENT,
    "application-origine-controlee": "site_RC",
    "situation-usage": "Jours Effacement",
}
# HORS_PERIODE_EJP et toute valeur nouvelle : jour laissé inconnu
STATUSES = {"EJP": True, "NON_EJP": False}


class EDFEjpError(Exception):
    """Réponse EDF inexploitable (erreur HTTP, page HTML du pare-feu, JSON inattendu)"""


def ejp_seasons(today: date) -> Iterator[tuple[date, date]]:
    """Saisons EJP commencées, de la plus récente à la première connue d'EDF : (1er novembre, 31 mars)"""
    for year in range(today.year, EJP_CALENDAR_START.year - 1, -1):
        if date(year, 11, 1) <= today:
            yield date(year, 11, 1), date(year + 1, 3, 31)


def missing_ejp_days(known: set[date], today: date) -> set[date]:
    """Jours de saison sans statut jusqu'à aujourd'hui ; vide : calendrier complet

    Demain n'y est jamais : son statut n'est pas enregistré (cf. l'en-tête du module).
    """
    return {
        start + timedelta(days=n)
        for start, end in ejp_seasons(today)
        for n in range((min(end, today) - start).days + 1)
    } - known


async def load_ejp_calendar(db: AsyncSession) -> dict[date, bool]:
    """Tout le calendrier connu : jour -> jour EJP ou non"""
    return {date.fromisoformat(day): is_peak for day, is_peak in (await db.execute(select(EjpDay.id, EjpDay.is_peak))).all()}


class EDFEjpService:
    """Lecture du calendrier EJP chez EDF et cache en base (table ejp_days)"""

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport  # injecté par les tests
        self._failing = False

    async def _fetch(self, start: date, end: date) -> dict[date, bool]:
        """Statuts connus d'EDF entre `start` et `end` inclus"""
        params = {
            "option": "EJP",
            "dateApplicationBorneInf": start.isoformat(),
            "dateApplicationBorneSup": end.isoformat(),
            "identifiantConsommateur": "src",
        }
        try:
            async with httpx.AsyncClient(transport=self._transport, timeout=20.0) as client:
                response = await client.get(CALENDAR_URL, params=params, headers=HEADERS)
        except httpx.HTTPError as e:
            raise EDFEjpError(f"EDF injoignable pour la saison du {start} : {type(e).__name__} {e}") from e

        content_type = response.headers.get("content-type", "")
        if response.status_code != 200 or "application/json" not in content_type:
            raise EDFEjpError(f"Réponse EDF refusée pour la saison du {start} : HTTP {response.status_code} ({content_type})")
        try:
            return {
                date.fromisoformat(day["dateApplication"]): STATUSES[day["statut"]]
                for option in response.json()["content"]["options"]
                if option.get("option", "EJP") == "EJP"
                for day in option["calendrier"]
                if day["statut"] in STATUSES
            }
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise EDFEjpError(f"Réponse EDF inattendue pour la saison du {start} : {type(e).__name__} {e}") from e

    async def update_ejp_cache(self, db: AsyncSession, today: date | None = None) -> dict[str, Any]:
        """Lit la saison en cours et les saisons passées incomplètes, une requête chacune

        Une erreur arrête la passe (pas d'insistance face au pare-feu), les saisons déjà lues sont gardées et la passe
        suivante reprend. Un seul avertissement tant que l'échec dure.
        """
        today = today or paris_today()
        result: dict[str, Any] = {"created": 0, "updated": 0, "errors": []}
        rows = {cast(date, row.date): row for row in (await db.execute(select(EjpDay))).scalars()}
        missing = missing_ejp_days(set(rows), today)

        for start, end in ejp_seasons(today):
            if today > end and not any(start <= day <= end for day in missing):
                continue
            try:
                statuses = await self._fetch(start, end)
            except EDFEjpError as e:
                result["errors"].append(str(e))
                break
            for day, is_peak in statuses.items():
                if not start <= day <= min(end, today):
                    continue
                row = rows.get(day)
                if row is None:
                    db.add(EjpDay(id=day.isoformat(), date=day, is_peak=is_peak))
                    result["created"] += 1
                elif row.is_peak != is_peak:
                    row.is_peak = is_peak  # type: ignore[assignment]
                    result["updated"] += 1
            try:
                await db.commit()
            except IntegrityError as e:
                await db.rollback()
                result["errors"].append(f"Conflit avec une autre mise à jour du calendrier : {e.orig}")
                break

        if result["errors"]:
            log = logger.info if self._failing else logger.warning
            log(f"[EJP] Calendrier non mis à jour, nouvel essai à la prochaine passe : {result['errors'][0]}")
        self._failing = bool(result["errors"])
        return result

    async def get_days(self, db: AsyncSession, start: date, end: date) -> list[EjpDay]:
        """Jours connus entre `start` et `end` inclus, triés par date"""
        query = select(EjpDay).where(EjpDay.date >= start, EjpDay.date <= end).order_by(EjpDay.date)
        return list((await db.execute(query)).scalars().all())


edf_ejp_service = EDFEjpService()

"""Calendrier EJP d'EDF : jours de pointe mobile (issue #299, MED-322)"""

from datetime import date

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response

from ..config import settings
from ..models.database import async_session_maker
from ..models.ejp_day import EjpDay
from ..schemas import APIResponse, ErrorDetail
from ..services import calendar_demand
from ..services.edf_ejp import edf_ejp_service
from ..services.edf_zen_flex import paris_today
from ..services.exporters.ejp_rule import EJP_CALENDAR_START
from ..services.response_cache import SharedResponseCache

days_cache = SharedResponseCache("ejp:days:response", ttl=300, label="EJP")

router = APIRouter(prefix="/ejp", tags=["EJP Calendar"])


def _serialize(day: EjpDay) -> dict:
    return {
        "date": day.id,
        "is_peak": day.is_peak,
        "updated_at": day.updated_at.isoformat() if day.updated_at else None,
    }


@router.get("/days", response_model=APIResponse)
async def get_ejp_days(
    request: Request,
    start: str | None = Query(None, description="Date de début incluse (YYYY-MM-DD), défaut : 1er novembre 2019"),
    end: str | None = Query(None, description="Date de fin incluse (YYYY-MM-DD), défaut : aujourd'hui"),
) -> APIResponse | Response:
    """
    Calendrier EJP (public, utilisé par la synchro du mode client)

    Du 1er novembre au 31 mars, un jour absent est inconnu, jamais normal par défaut. D'avril à octobre, il n'y a pas
    de jour EJP : aucun jour n'est rendu. `is_peak` : pointe mobile de 7 h ce jour-là à 1 h le lendemain.
    """
    try:
        start_day = date.fromisoformat(start) if start else EJP_CALENDAR_START
        end_day = date.fromisoformat(end) if end else paris_today()
    except ValueError as e:
        return APIResponse(success=False, error=ErrorDetail(code="INVALID_DATE", message=f"Format de date invalide : {e}"))

    if settings.CLIENT_MODE:
        # La page rattrape le calendrier si aucun job planifié ne le fait (au plus 1 appel par heure, attente bornée)
        await calendar_demand.refresh_for_read("ejp", days_cache.ainvalidate)

    async def compute() -> str:
        # Session propre au calcul : il peut survivre à la requête qui l'a lancé (shield)
        async with async_session_maker() as db:
            days = await edf_ejp_service.get_days(db, start_day, end_day)
        return APIResponse(success=True, data=[_serialize(day) for day in days]).model_dump_json()

    return await days_cache.respond(request, days_cache.key(start_day.isoformat(), end_day.isoformat()), compute)

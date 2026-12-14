"""Tempo Calendar endpoints"""

import logging
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..middleware import require_action
from ..models import User
from ..models.database import async_session_maker, get_db
from ..schemas import APIResponse, ErrorDetail
from ..services import calendar_demand
from ..services.response_cache import SharedResponseCache
from ..services.rte import rte_service

logger = logging.getLogger(__name__)

# MED-164 : tous les clients auto-hébergés appellent /tempo/days sans dates à l'heure pile (~530 Ko)
days_cache = SharedResponseCache("tempo:days:response", ttl=300, label="TEMPO")

router = APIRouter(prefix="/tempo", tags=["Tempo Calendar"])


@router.get("", response_model=APIResponse)
@router.get("/", response_model=APIResponse, include_in_schema=False)
async def get_tempo_calendar(
    start: str | None = Query(
        None,
        description="Start date (YYYY-MM-DD)",
        openapi_examples={
            "season_start": {"summary": "Start of season", "value": "2024-09-01"},
        },
    ),
    end: str | None = Query(
        None,
        description="End date (YYYY-MM-DD)",
        openapi_examples={
            "season_end": {"summary": "End of season", "value": "2025-08-31"},
        },
    ),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """
    Get Tempo Calendar (public endpoint for client mode sync)

    Returns all Tempo days, optionally filtered by date range.
    Used by client mode to sync tempo data from the server.
    """
    try:
        # Parse dates if provided
        start_dt = None
        end_dt = None

        if start:
            start_dt = datetime.fromisoformat(start).replace(tzinfo=UTC)
        if end:
            end_dt = datetime.fromisoformat(end).replace(tzinfo=UTC)

        # Get data from cache
        tempo_days = await rte_service.get_tempo_days(db, start_dt, end_dt)

        return APIResponse(
            success=True,
            data=[
                {
                    "date": day.id,
                    "color": day.color.value,
                    "updated_at": day.updated_at.isoformat() if day.updated_at else None,
                }
                for day in tempo_days
            ],
        )

    except ValueError as e:
        return APIResponse(success=False, error=ErrorDetail(code="INVALID_DATE", message=f"Invalid date format: {e}"))
    except Exception as e:
        logger.error(f"[TEMPO ERROR] {str(e)}")
        return APIResponse(success=False, error=ErrorDetail(code="SERVER_ERROR", message=str(e)))


@router.get("/days", response_model=APIResponse)
async def get_tempo_days(
    request: Request,
    start_date: str | None = Query(
        None,
        description="Start date (YYYY-MM-DD)",
        openapi_examples={
            "current_year": {"summary": "Start of 2024", "value": "2024-01-01"},
            "current_month": {"summary": "Start of October", "value": "2024-10-01"},
        },
    ),
    end_date: str | None = Query(
        None,
        description="End date (YYYY-MM-DD)",
        openapi_examples={
            "current_year": {"summary": "End of 2024", "value": "2024-12-31"},
            "current_month": {"summary": "End of October", "value": "2024-10-31"},
        },
    ),
) -> APIResponse | Response:
    """
    Get Tempo Calendar days from cache (public endpoint)

    Args:
        start_date: Optional start date (YYYY-MM-DD)
        end_date: Optional end date (YYYY-MM-DD)
    """
    try:
        start_dt = datetime.fromisoformat(start_date).replace(tzinfo=UTC) if start_date else None
        end_dt = datetime.fromisoformat(end_date).replace(tzinfo=UTC) if end_date else None
    except ValueError as e:
        return APIResponse(success=False, error=ErrorDetail(code="INVALID_DATE", message=f"Invalid date format: {e}"))

    if settings.CLIENT_MODE:
        # Issue #272 : la page rattrape le calendrier si aucun job planifié ne le fait (au plus 1 appel
        # par heure, attente bornée : le Simulateur calcule une seule fois sur cette réponse)
        await calendar_demand.refresh_for_read("tempo", days_cache.ainvalidate)

    async def compute() -> str:
        # Session propre au calcul : il peut survivre à la requête qui l'a lancé (shield)
        async with async_session_maker() as db:
            tempo_days = await rte_service.get_tempo_days(db, start_dt, end_dt)
        return APIResponse(
            success=True,
            data=[
                {
                    "date": day.id,  # Use id (YYYY-MM-DD format) instead of date timestamp
                    "color": day.color.value,
                    "updated_at": day.updated_at.isoformat() if day.updated_at else None,
                    "rte_updated_date": day.rte_updated_date.isoformat() if day.rte_updated_date else None,
                }
                for day in tempo_days
            ],
        ).model_dump_json()

    try:
        key = days_cache.key(
            start_dt.isoformat() if start_dt else None, end_dt.isoformat() if end_dt else None
        )
        return await days_cache.respond(request, key, compute)
    except Exception as e:
        logger.error(f"[TEMPO ERROR] {str(e)}")
        return APIResponse(success=False, error=ErrorDetail(code="SERVER_ERROR", message=str(e)))


@router.get("/today", response_model=APIResponse)
async def get_today_tempo(db: AsyncSession = Depends(get_db, scope="function")) -> APIResponse:
    """Get today's TEMPO color (public endpoint)"""
    try:
        today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        tempo_day = await rte_service.get_tempo_day(db, today)

        if not tempo_day:
            return APIResponse(
                success=False, error=ErrorDetail(code="NOT_FOUND", message="TEMPO data not available for today")
            )

        return APIResponse(
            success=True,
            data={
                "date": tempo_day.id,  # Use id (YYYY-MM-DD format) instead of date timestamp
                "color": tempo_day.color.value,
                "updated_at": tempo_day.updated_at.isoformat() if tempo_day.updated_at else None,
                "rte_updated_date": tempo_day.rte_updated_date.isoformat() if tempo_day.rte_updated_date else None,
            },
        )

    except Exception as e:
        logger.error(f"[TEMPO ERROR] {str(e)}")
        return APIResponse(success=False, error=ErrorDetail(code="SERVER_ERROR", message=str(e)))


@router.get("/week", response_model=APIResponse)
async def get_week_tempo(db: AsyncSession = Depends(get_db, scope="function")) -> APIResponse:
    """Get last 7 days + tomorrow TEMPO colors from cache (public endpoint)"""
    try:
        # Get last 7 days + tomorrow (including today and historical data)
        today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        start_date = today - timedelta(days=6)  # 6 days ago + today = 7 days
        end_date = today + timedelta(days=1)  # Include tomorrow if available

        tempo_days = await rte_service.get_tempo_days(db, start_date, end_date)

        return APIResponse(
            success=True,
            data=[
                {
                    "date": day.id,  # Use id (YYYY-MM-DD format) instead of date timestamp
                    "color": day.color.value,
                    "updated_at": day.updated_at.isoformat() if day.updated_at else None,
                    "rte_updated_date": day.rte_updated_date.isoformat() if day.rte_updated_date else None,
                }
                for day in tempo_days
            ],
        )

    except Exception as e:
        logger.error(f"[TEMPO ERROR] {str(e)}")
        return APIResponse(success=False, error=ErrorDetail(code="SERVER_ERROR", message=str(e)))


@router.post("/refresh", response_model=APIResponse)
async def refresh_tempo_cache(
    current_user: User = Depends(require_action("tempo", "refresh")), db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """
    Manually refresh TEMPO cache

    In server mode: fetches from RTE API
    In client mode: fetches from MyElectricalData gateway

    Required permission: admin.tempo.refresh
    """
    try:
        logger.info(f"[TEMPO] Refreshing cache (user: {current_user.email}, mode: {'CLIENT' if settings.CLIENT_MODE else 'SERVER'})")

        if settings.CLIENT_MODE:
            # Client mode: sync from gateway
            from ..services.sync import SyncService
            sync_service = SyncService(db)
            result = await sync_service.sync_tempo()
            updated_count = int(result.get("created", 0)) + int(result.get("updated", 0))
        else:
            # Server mode: fetch from RTE API
            updated_count = await rte_service.update_tempo_cache(db)

        # MED-164 : les réponses en cache ne doivent pas survivre à une actualisation manuelle
        await days_cache.ainvalidate()

        return APIResponse(
            success=True,
            data={"message": f"Successfully refreshed {updated_count} TEMPO days", "updated_count": updated_count},
        )

    except Exception as e:
        error_msg = str(e)
        logger.error(f"[TEMPO REFRESH ERROR] {error_msg}")
        import traceback

        traceback.print_exc()

        # Provide user-friendly error message for RTE API errors (server mode only)
        if not settings.CLIENT_MODE:
            if "400 Bad Request" in error_msg and "end_date" in error_msg:
                error_msg = "Les données TEMPO ne sont pas disponibles pour ces dates. L'API RTE ne fournit que des données historiques et quelques jours futurs."
            elif "400 Bad Request" in error_msg:
                error_msg = "Erreur lors de la récupération des données RTE. Veuillez réessayer plus tard."

        return APIResponse(success=False, error=ErrorDetail(code="RTE_API_ERROR", message=error_msg))


@router.delete("/clear-all", response_model=APIResponse)
async def clear_all_tempo_data(
    current_user: User = Depends(require_action("tempo", "clear")),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """
    Clear ALL TEMPO data from cache

    Required permission: admin.tempo.clear
    This will delete all TEMPO records and force a full refresh from RTE
    """
    try:
        logger.info(f"[TEMPO] Clearing ALL cache data (admin: {current_user.email})")

        # Import here to avoid circular dependency
        from sqlalchemy import delete
        from ..models import TempoDay

        result = await db.execute(delete(TempoDay))
        deleted_count = result.rowcount
        await db.commit()

        return APIResponse(
            success=True,
            data={"message": f"Successfully deleted all {deleted_count} TEMPO records", "count": deleted_count},
        )

    except Exception as e:
        logger.error(f"[TEMPO CLEAR ALL ERROR] {str(e)}")
        await db.rollback()
        return APIResponse(success=False, error=ErrorDetail(code="SERVER_ERROR", message=str(e)))


@router.get("/forecast", response_model=APIResponse)
async def get_tempo_forecast(
    days: int = Query(
        6,
        ge=1,
        le=6,
        description="Number of days to forecast (1-6)",
        openapi_examples={
            "default": {"summary": "6 days forecast", "value": 6},
            "short": {"summary": "3 days forecast", "value": 3},
        },
    ),
    force_refresh: bool = Query(
        False,
        description="Force refresh from RTE API (ignore cache)",
    ),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """
    Get Tempo forecast for the next N days (public endpoint)

    Returns probability estimates for each color based on:
    - RTE algorithm with calibrated thresholds
    - Historical season data (quotas used/remaining)
    - Consumption forecasts from RTE API (when available)

    The forecast uses the official RTE algorithm:
    - Seuil_Blanc+Rouge = 4 - 0.015 × JourTempo - 0.026 × StockRestant(Blanc+Rouge)
    - Seuil_Rouge = 3.15 - 0.01 × JourTempo - 0.031 × StockRestant(Rouge)

    Note: Results are cached for 4 hours to minimize RTE API calls.

    In client mode, forecasts are fetched from the MyElectricalData gateway
    which has access to RTE APIs.

    Args:
        days: Number of days to forecast (1-6, default: 6)
        force_refresh: If True, bypass cache and fetch fresh data from RTE
    """
    from datetime import date

    try:
        import json

        from ..services.cache import cache_service
        from ..services.tempo_forecast import (
            FORECAST_CACHE_TTL_SECONDS,
            PUBLISHED_AT_FETCH_KEY,
            apply_published_colors,
            build_forecast_payload,
            forecast_cache_key,
            load_season_days,
            matches_published,
        )

        current_date = date.today()
        cache_key = forecast_cache_key(current_date, days)

        # MED-235 (#278) : couleurs déjà publiées par RTE (J+1 vers 11 h), lues à CHAQUE
        # requête (base locale, peu coûteux) pour ne jamais servir une prévision périmée.
        try:
            counts, published = await load_season_days(db, current_date, days)
        except Exception as e:
            if not settings.CLIENT_MODE:
                raise
            logger.warning(f"[TEMPO FORECAST] Calendrier local illisible, prévisions brutes : {e}")
            counts, published = {"BLUE": 0, "WHITE": 0, "RED": 0}, {}

        # Vérifier le cache local (sauf si force_refresh)
        stale_gateway_payload: dict | None = None
        if not force_refresh:
            cached_data = await cache_service.get_raw(cache_key)
            if cached_data:
                payload = json.loads(cached_data)
                if settings.CLIENT_MODE:
                    # La réponse de la passerelle garde les publications connues à sa lecture :
                    # une publication arrivée depuis change le stock des jours suivants, donc on
                    # relit la passerelle (une fois, même si elle ne marque pas les publiés).
                    seen = payload.pop(PUBLISHED_AT_FETCH_KEY, None)
                    if seen == published or matches_published(payload, published):
                        return APIResponse(success=True, data=apply_published_colors(payload, published))
                    logger.info("[TEMPO FORECAST] Couleur RTE publiée depuis la lecture de la passerelle : relecture")
                    stale_gateway_payload = payload
                elif matches_published(payload, published):
                    logger.info(f"[TEMPO FORECAST] Returning cached data for {days} days")
                    return APIResponse(success=True, data=payload)
                else:
                    logger.info("[TEMPO FORECAST] Couleur RTE publiée depuis la mise en cache : recalcul")

        # ══════════════════════════════════════════════════════════════════════
        # MODE CLIENT : Récupérer les prévisions depuis la passerelle
        # La passerelle a accès aux APIs RTE et calcule les prévisions ; le calendrier
        # synchronisé localement recouvre les jours déjà publiés.
        # ══════════════════════════════════════════════════════════════════════
        if settings.CLIENT_MODE:
            logger.info(f"[TEMPO FORECAST] Client mode - fetching from gateway (force={force_refresh})")

            from ..adapters.myelectricaldata import get_med_adapter
            adapter = get_med_adapter()

            try:
                response = await adapter.get_tempo_forecast(days=days, force_refresh=force_refresh)

                # La passerelle retourne directement les données au format APIResponse
                if response.get("success") and response.get("data"):
                    response_data = response["data"]

                    # Mettre en cache local pour éviter des appels répétés à la passerelle
                    await cache_service.set_raw(
                        cache_key,
                        json.dumps({**response_data, PUBLISHED_AT_FETCH_KEY: published}),
                        ttl=FORECAST_CACHE_TTL_SECONDS,
                    )
                    logger.info(f"[TEMPO FORECAST] Cached gateway forecast for {days} days")

                    return APIResponse(success=True, data=apply_published_colors(response_data, published))
                elif stale_gateway_payload is not None:
                    # Relecture ratée : l'ancienne réponse, recouverte des publications, vaut mieux qu'une erreur
                    return APIResponse(success=True, data=apply_published_colors(stale_gateway_payload, published))
                else:
                    error_msg = response.get("error", {}).get("message", "Erreur inconnue de la passerelle")
                    return APIResponse(
                        success=False,
                        error=ErrorDetail(code="GATEWAY_ERROR", message=error_msg)
                    )

            except Exception as e:
                logger.error(f"[TEMPO FORECAST] Gateway error: {e}")
                if stale_gateway_payload is not None:
                    return APIResponse(success=True, data=apply_published_colors(stale_gateway_payload, published))
                return APIResponse(
                    success=False,
                    error=ErrorDetail(
                        code="GATEWAY_UNAVAILABLE",
                        message=f"Impossible de récupérer les prévisions depuis la passerelle : {e}"
                    )
                )

        # ══════════════════════════════════════════════════════════════════════
        # MODE SERVEUR : Calculer les prévisions localement avec les APIs RTE
        # ══════════════════════════════════════════════════════════════════════
        logger.info(
            f"[TEMPO FORECAST] Server mode - fetching from RTE API (force={force_refresh}) - "
            f"season Blue: {counts['BLUE']}/300, White: {counts['WHITE']}/43, Red: {counts['RED']}/22, "
            f"published: {sorted(published)}"
        )

        response_data = await build_forecast_payload(counts, published, current_date, days)

        # MED-238 : historique des prévisions émises (justesse réelle mesurée ensuite) ;
        # un échec d'écriture ne doit jamais priver l'utilisateur de sa prévision.
        try:
            from ..services import tempo_forecast_history

            await tempo_forecast_history.record_forecasts(db, response_data, current_date)
        except Exception as e:
            logger.warning(f"[TEMPO FORECAST] Historique non enregistré : {e}")

        # Sauvegarder dans le cache
        await cache_service.set_raw(cache_key, json.dumps(response_data), ttl=FORECAST_CACHE_TTL_SECONDS)
        logger.info(
            f"[TEMPO FORECAST] Cached forecast for {days} days (TTL: {FORECAST_CACHE_TTL_SECONDS // 3600}h)"
        )

        return APIResponse(success=True, data=response_data)

    except Exception as e:
        logger.error(f"[TEMPO FORECAST ERROR] {str(e)}")
        import traceback
        traceback.print_exc()
        return APIResponse(success=False, error=ErrorDetail(code="FORECAST_ERROR", message=str(e)))


@router.get("/forecast/accuracy", response_model=APIResponse)
async def get_tempo_forecast_accuracy(db: AsyncSession = Depends(get_db, scope="function")) -> APIResponse:
    """Justesse mesurée des prévisions Tempo émises (public, MED-238).

    Par version du modèle et par horizon (J+1 à J+6) : nombre de prévisions comparées à la couleur
    publiée par RTE (``n``), part de couleurs justes (``accuracy``) et score de Brier (``brier``,
    somme sur les trois couleurs, 0 = parfait). ``reliable`` passe à vrai à partir de
    ``min_samples`` prévisions. ``winter_rows`` : mêmes mesures, novembre à mars seulement.

    En mode client, la mesure vient de la passerelle (seule à enregistrer ses prévisions).
    """
    try:
        if settings.CLIENT_MODE:
            from ..adapters.myelectricaldata import get_med_adapter

            response = await get_med_adapter().get_tempo_forecast_accuracy()
            if response.get("success") and response.get("data") is not None:
                return APIResponse(success=True, data=response["data"])
            error_msg = (response.get("error") or {}).get("message", "Erreur inconnue de la passerelle")
            return APIResponse(success=False, error=ErrorDetail(code="GATEWAY_ERROR", message=error_msg))

        from ..services import tempo_forecast_history

        return APIResponse(success=True, data=await tempo_forecast_history.accuracy_report(db))
    except Exception as e:
        logger.error(f"[TEMPO FORECAST ACCURACY ERROR] {e}")
        return APIResponse(success=False, error=ErrorDetail(code="ACCURACY_ERROR", message=str(e)))


@router.get("/forecast/history", response_model=APIResponse)
async def get_tempo_forecast_history(
    model_version: str | None = Query(None, max_length=32, description="Version du modèle (toutes si absent)"),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Prévisions Tempo émises dont la couleur réelle est publiée (public, MED-238).

    Une ligne par prévision (jour du calcul, jour visé, horizon, probabilités, entrées du calcul,
    couleur réelle), au format de ``scripts/tempo_backtest.py`` : sert au recalibrage
    (``scripts/tempo_fit.py --url``). Données publiques seulement (RTE), aucune donnée de compte.
    Mode serveur seulement : le client n'enregistre aucune prévision.
    """
    if settings.CLIENT_MODE:
        return APIResponse(
            success=False,
            error=ErrorDetail(code="SERVER_ONLY", message="Historique disponible sur la passerelle seulement"),
        )
    try:
        from ..services import tempo_forecast_history

        rows = await tempo_forecast_history.history_rows(db, model_version)
        return APIResponse(success=True, data={"rows": rows})
    except Exception as e:
        logger.error(f"[TEMPO FORECAST HISTORY ERROR] {e}")
        return APIResponse(success=False, error=ErrorDetail(code="HISTORY_ERROR", message=str(e)))


@router.delete("/clear-old", response_model=APIResponse)
async def clear_old_tempo_data(
    days_to_keep: int = Query(
        30,
        ge=7,
        description="Number of days to keep (minimum 7)",
        openapi_examples={
            "default": {"summary": "Keep 30 days", "value": 30},
            "minimum": {"summary": "Keep 7 days (minimum)", "value": 7},
            "extended": {"summary": "Keep 90 days", "value": 90},
        },
    ),
    current_user: User = Depends(require_action("tempo", "clear")),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """
    Clear old TEMPO data from cache

    Required permission: admin.tempo.clear
    Args:
        days_to_keep: Keep data from last N days (default: 30, min: 7)
    """

    # Minimum 7 days
    days_to_keep = max(days_to_keep, 7)

    try:
        logger.info(f"[TEMPO] Clearing data older than {days_to_keep} days (admin: {current_user.email})")
        deleted_count = await rte_service.clear_old_data(db, days_to_keep)

        return APIResponse(
            success=True,
            data={"message": f"Successfully deleted {deleted_count} old TEMPO records", "count": deleted_count},
        )

    except Exception as e:
        logger.error(f"[TEMPO CLEAR ERROR] {str(e)}")
        return APIResponse(success=False, error=ErrorDetail(code="SERVER_ERROR", message=str(e)))

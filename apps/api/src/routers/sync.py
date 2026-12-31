"""Sync Router for Client Mode

Endpoints to trigger and monitor data synchronization.
Only available when CLIENT_MODE is enabled.
"""

import logging
from typing import Any

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import PDL
from ..models.database import get_db, async_session_maker
from ..adapters.myelectricaldata import RateLimitExceededError, UsagePointsUnreadableError
from ..services.sync import (
    GATEWAY_AUTH_REFUSED_MESSAGE,
    SharedPdlAlreadyOwnedError,
    SharedPdlNotFoundError,
    SyncService,
    _is_gateway_auth_refused,
    _is_gateway_unavailable,
)

from ..services.client_auth import get_or_create_local_user

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/sync", tags=["sync"])


@router.post("/pdl-list")
async def sync_pdl_list(
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, Any]:
    """Sync PDL list from remote MyElectricalData gateway

    This endpoint fetches the list of PDLs from the remote gateway
    and creates/updates them in the local database.

    Returns:
        Dict with list of synced PDLs
    """
    logger.info("[API] PDL list sync triggered")

    # Get local user
    local_user = await get_or_create_local_user(db)

    # Sync PDL list
    sync_service = SyncService(db)
    try:
        synced_pdls = await sync_service.sync_pdl_list(local_user.id)
    except UsagePointsUnreadableError as e:
        # Réponse 200 sans liste (MED-215) : incident de la passerelle, pas un bug du client ; rien n'a été écrit
        raise HTTPException(
            status_code=502, detail="Liste des PDL illisible chez la passerelle, réessayer plus tard"
        ) from e
    except RateLimitExceededError as e:
        raise HTTPException(status_code=429, detail="Quota de la passerelle atteint, réessayer plus tard") from e
    except Exception as e:
        if _is_gateway_auth_refused(e):
            # Identifiants refusés (MED-200) : le même message que le planificateur, au lieu d'un 500 générique.
            # 502 et non 401 : l'écran lirait un 401 de cette route comme une session locale expirée
            raise HTTPException(status_code=502, detail=GATEWAY_AUTH_REFUSED_MESSAGE) from e
        if _is_gateway_unavailable(e):
            # 5xx, réseau ou délai (MED-254, issue #281) : le message de l'adaptateur (code, message, Retry-After
            # de l'enveloppe JSON) ou le statut seul (page HTML du proxy), au lieu d'un INTERNAL_ERROR 500
            cause = f"HTTP {e.response.status_code}" if isinstance(e, httpx.HTTPStatusError) else str(e)
            raise HTTPException(
                status_code=502, detail=f"Passerelle indisponible, réessayer plus tard : {cause}"
            ) from e
        raise

    return {
        "success": True,
        "data": synced_pdls,
        "message": f"Synced {len(synced_pdls)} PDLs from remote gateway",
    }


# =========================================================================
# PDL partagés avec l'admin (MED-112)
# =========================================================================


def _gateway_error(e: Exception) -> HTTPException:
    """Erreur lisible pour l'écran de choix (403 = compte non admin à la passerelle)."""
    if isinstance(e, httpx.HTTPStatusError) and e.response.status_code in (401, 403):
        return HTTPException(status_code=403, detail="Le compte de la passerelle n'est pas administrateur")
    if isinstance(e, RateLimitExceededError):
        return HTTPException(status_code=429, detail="Quota de la passerelle atteint")
    return HTTPException(status_code=502, detail=f"Passerelle injoignable : {e}")


def _check_usage_point_id(usage_point_id: str) -> None:
    if len(usage_point_id) != 14 or not usage_point_id.isdigit():
        raise HTTPException(status_code=400, detail="Invalid usage_point_id. Must be 14 digits.")


@router.get("/shared-pdls")
async def list_shared_pdls(db: AsyncSession = Depends(get_db, scope="function")) -> dict[str, Any]:
    """PDL partagés avec l'admin à la passerelle, avec leur état de choix dans ce client."""
    try:
        choices = await SyncService(db).list_shared_choices()
    except Exception as e:
        if isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 403:
            # Cas normal d'un compte ordinaire : la passerelle ne partage des PDL qu'avec ses admins
            logger.info("[API] PDL partagés : compte de la passerelle non administrateur, aucun PDL partagé à proposer")
        else:
            logger.warning(f"[API] Liste des PDL partagés illisible : {e}")
        raise _gateway_error(e) from e
    return {"success": True, "data": choices}


@router.post("/shared-pdls/{usage_point_id}")
async def select_shared_pdl(
    usage_point_id: str,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, Any]:
    """Ajoute un PDL partagé à la synchro du client, puis lance sa synchro en arrière-plan.

    Chaque appel de ce PDL à la passerelle se fait au nom de son propriétaire, mais compte sur le
    quota de l'admin.
    """
    _check_usage_point_id(usage_point_id)
    local_user = await get_or_create_local_user(db)
    try:
        await SyncService(db).select_shared_pdl(usage_point_id, local_user.id)
    except SharedPdlNotFoundError:
        raise HTTPException(status_code=404, detail="Ce PDL n'est pas partagé avec ce compte")
    except SharedPdlAlreadyOwnedError:
        raise HTTPException(status_code=409, detail="Ce PDL appartient déjà au compte")
    except Exception as e:
        raise _gateway_error(e) from e

    async def run_sync() -> None:
        async with async_session_maker() as background_db:
            sync_service = SyncService(background_db)
            sync_service.expected_shared = frozenset({usage_point_id})
            await sync_service.sync_pdl(usage_point_id)

    background_tasks.add_task(run_sync)
    logger.info(f"[API] PDL partagé {usage_point_id} ajouté à la synchro")
    return {"success": True, "data": {"usage_point_id": usage_point_id, "selected": True}}


@router.delete("/shared-pdls/{usage_point_id}")
async def unselect_shared_pdl(usage_point_id: str, db: AsyncSession = Depends(get_db, scope="function")) -> dict[str, Any]:
    """Retire un PDL partagé de la synchro : sa ligne et ses mesures locales sont supprimées."""
    _check_usage_point_id(usage_point_id)
    if not await SyncService(db).unselect_shared_pdl(usage_point_id):
        raise HTTPException(status_code=404, detail="Ce PDL n'est pas un PDL partagé synchronisé")
    logger.info(f"[API] PDL partagé {usage_point_id} retiré de la synchro, données locales purgées")
    return {"success": True, "data": {"usage_point_id": usage_point_id, "selected": False}}


@router.post("/trigger")
async def trigger_sync(
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, Any]:
    """Trigger a full sync of all PDLs

    This endpoint starts a background sync job that fetches data from
    MyElectricalData API and stores it in the local PostgreSQL database.

    Returns:
        Dict with sync job status
    """
    from ..scheduler import scheduler

    # Même verrou que le planificateur (MED-153) : jamais deux synchros complètes en parallèle
    if scheduler._sync_lock.locked():
        logger.info("[API] Sync trigger ignored: a sync is already running")
        return {
            "status": "already_running",
            "message": "A sync is already running. Check /sync/status for progress.",
        }

    logger.info("[API] Sync triggered manually")

    async def run_sync() -> None:
        lock = scheduler._sync_lock
        if lock.locked():
            # Un passage planifié a pris le verrou entre la réponse et cette tâche : il fait le travail
            logger.info("[API] Manual sync skipped: a scheduled sync started meanwhile")
            return
        async with lock:
            # Create a NEW database session for background task
            # The request's session is closed when the HTTP response is sent
            async with async_session_maker() as background_db:
                sync_service = SyncService(background_db)
                await sync_service.sync_all()

    background_tasks.add_task(run_sync)

    return {
        "status": "started",
        "message": "Sync job started in background. Check /sync/status for progress.",
    }


@router.post("/trigger/{usage_point_id}")
async def trigger_sync_pdl(
    usage_point_id: str,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, Any]:
    """Trigger sync for a specific PDL

    Args:
        usage_point_id: 14-digit PDL number

    Returns:
        Dict with sync job status
    """
    if len(usage_point_id) != 14 or not usage_point_id.isdigit():
        raise HTTPException(
            status_code=400,
            detail="Invalid usage_point_id. Must be 14 digits.",
        )

    logger.info(f"[API] Sync triggered for PDL {usage_point_id}")
    # Un PDL partagé retiré avant la tâche de fond ne doit pas être synchronisé (MED-330)
    shared = await db.scalar(
        select(PDL.id).where(PDL.usage_point_id == usage_point_id, PDL.shared_owner_id.is_not(None))
    )

    async def run_sync() -> None:
        # Create a NEW database session for background task
        # The request's session is closed when the HTTP response is sent
        async with async_session_maker() as background_db:
            sync_service = SyncService(background_db)
            if shared is not None:
                sync_service.expected_shared = frozenset({usage_point_id})
            await sync_service.sync_pdl(usage_point_id)

    background_tasks.add_task(run_sync)

    return {
        "status": "started",
        "usage_point_id": usage_point_id,
        "message": f"Sync job started for PDL {usage_point_id}. Check /sync/status for progress.",
    }


@router.get("/status")
async def get_sync_status(
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, Any]:
    """Get sync status for all PDLs

    Returns:
        Dict with sync status for each PDL and data type
    """
    sync_service = SyncService(db)
    statuses = await sync_service.get_sync_status_all()

    from ..scheduler import scheduler

    return {
        "pdls": statuses,
        "count": len(statuses),
        # Planificateur (MED-153) : prochain passage réel et bilan du dernier, erreur comprise
        "next_scheduled_sync_at": sync_service._next_planned_sync_at().isoformat(),
        "last_scheduled_sync": scheduler.last_sync_run,
    }


@router.get("/status/{usage_point_id}")
async def get_sync_status_pdl(
    usage_point_id: str,
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, Any]:
    """Get sync status for a specific PDL

    Args:
        usage_point_id: 14-digit PDL number

    Returns:
        Dict with sync status for the PDL
    """
    sync_service = SyncService(db)
    statuses = await sync_service.get_sync_status_all()

    for status in statuses:
        if status["usage_point_id"] == usage_point_id:
            return status

    raise HTTPException(
        status_code=404,
        detail=f"No sync status found for PDL {usage_point_id}",
    )


# =========================================================================
# Energy Providers & Offers Sync
# =========================================================================


@router.post("/energy-offers")
async def sync_energy_offers(
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, Any]:
    """Sync energy providers and offers from remote MyElectricalData gateway

    This endpoint starts a background sync job that fetches providers and offers
    from the central MyElectricalData server and stores them locally.

    Returns:
        Dict with sync job status
    """
    logger.info("[API] Energy offers sync triggered")

    async def run_sync() -> None:
        async with async_session_maker() as background_db:
            sync_service = SyncService(background_db)
            await sync_service.sync_all_energy_data()

    background_tasks.add_task(run_sync)

    return {
        "status": "started",
        "message": "Energy offers sync job started in background.",
    }


@router.post("/energy-offers/now")
async def sync_energy_offers_now(
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, Any]:
    """Sync energy providers and offers immediately (blocking)

    This endpoint performs a synchronous sync and returns the results.
    Use this for initial setup or when you need immediate feedback.

    Returns:
        Dict with sync results
    """
    logger.info("[API] Energy offers sync triggered (immediate)")

    sync_service = SyncService(db)
    result = await sync_service.sync_all_energy_data()

    return {
        "success": result.get("success", False),
        "data": result,
        "message": "Energy offers sync completed.",
    }


# =========================================================================
# EcoWatt Sync
# =========================================================================


@router.post("/ecowatt")
async def sync_ecowatt(
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, Any]:
    """Sync EcoWatt data from remote MyElectricalData gateway

    This endpoint starts a background sync job that fetches EcoWatt signals
    from the central MyElectricalData server and stores them locally.

    Returns:
        Dict with sync job status
    """
    logger.info("[API] EcoWatt sync triggered")

    async def run_sync() -> None:
        async with async_session_maker() as background_db:
            sync_service = SyncService(background_db)
            await sync_service.sync_ecowatt()

    background_tasks.add_task(run_sync)

    return {
        "status": "started",
        "message": "EcoWatt sync job started in background.",
    }


@router.post("/ecowatt/now")
async def sync_ecowatt_now(
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, Any]:
    """Sync EcoWatt data immediately (blocking)

    This endpoint performs a synchronous sync and returns the results.
    Use this for initial setup or when you need immediate feedback.

    Returns:
        Dict with sync results
    """
    logger.info("[API] EcoWatt sync triggered (immediate)")

    sync_service = SyncService(db)
    result = await sync_service.sync_ecowatt()

    success = len(result.get("errors", [])) == 0

    return {
        "success": success,
        "data": result,
        "message": f"EcoWatt sync completed: {result.get('created', 0)} created, {result.get('updated', 0)} updated.",
    }


# =========================================================================
# Tempo Sync
# =========================================================================


@router.post("/tempo")
async def sync_tempo(
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, Any]:
    """Sync Tempo calendar data from remote MyElectricalData gateway

    This endpoint starts a background sync job that fetches Tempo calendar
    from the central MyElectricalData server and stores it locally.

    Returns:
        Dict with sync job status
    """
    logger.info("[API] Tempo sync triggered")

    async def run_sync() -> None:
        async with async_session_maker() as background_db:
            sync_service = SyncService(background_db)
            await sync_service.sync_tempo()

    background_tasks.add_task(run_sync)

    return {
        "status": "started",
        "message": "Tempo sync job started in background.",
    }


@router.post("/tempo/now")
async def sync_tempo_now(
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, Any]:
    """Sync Tempo calendar data immediately (blocking)

    This endpoint performs a synchronous sync and returns the results.
    Use this for initial setup or when you need immediate feedback.

    Returns:
        Dict with sync results
    """
    logger.info("[API] Tempo sync triggered (immediate)")

    sync_service = SyncService(db)
    result = await sync_service.sync_tempo()

    success = len(result.get("errors", [])) == 0

    return {
        "success": success,
        "data": result,
        "message": f"Tempo sync completed: {result.get('created', 0)} created, {result.get('updated', 0)} updated.",
    }


@router.get("/tempo/status")
async def get_tempo_sync_status(
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, Any]:
    """Get Tempo sync status (last sync time with gateway)

    Returns:
        Dict with last sync timestamp and record count
    """
    from sqlalchemy import select, func
    from ..models.tempo_day import TempoDay

    sync_service = SyncService(db)

    # Get the last sync time with gateway (not RTE update time)
    last_sync = await sync_service.get_sync_tracker("tempo_client")

    # Get record count
    count_result = await db.execute(
        select(func.count(TempoDay.id))
    )
    count = count_result.scalar() or 0

    return {
        "success": True,
        "data": {
            "last_sync_at": last_sync.isoformat() if last_sync else None,
            "record_count": count,
        },
    }


# =========================================================================
# Zen Flex Sync (calendrier EDF Zen Week-End Option Flex)
# =========================================================================


@router.post("/zen-flex/now")
async def sync_zen_flex_now(
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, Any]:
    """Synchronise le calendrier Zen Flex depuis la passerelle (bloquant)"""
    logger.info("[API] Zen Flex sync triggered (immediate)")

    result = await SyncService(db).sync_zen_flex()

    return {
        "success": not result.get("errors"),
        "data": result,
        "message": f"Zen Flex sync completed: {result.get('created', 0)} created, {result.get('updated', 0)} updated.",
    }


@router.get("/zen-flex/status")
async def get_zen_flex_sync_status(
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, Any]:
    """Dernière synchro Zen Flex avec la passerelle et nombre de jours connus"""
    from sqlalchemy import func, select

    from ..models.zen_flex_day import ZenFlexDay

    last_sync = await SyncService(db).get_sync_tracker("zen_flex_client")
    count = (await db.execute(select(func.count(ZenFlexDay.id)))).scalar() or 0

    return {
        "success": True,
        "data": {
            "last_sync_at": last_sync.isoformat() if last_sync else None,
            "record_count": count,
        },
    }


@router.get("/ecowatt/status")
async def get_ecowatt_sync_status(
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, Any]:
    """Get EcoWatt sync status (last sync time with gateway)

    Returns:
        Dict with last sync timestamp and record count
    """
    from sqlalchemy import select, func
    from ..models.ecowatt import EcoWatt

    sync_service = SyncService(db)

    # Get the last sync time with gateway (not RTE update time)
    last_sync = await sync_service.get_sync_tracker("ecowatt_client")

    # Get record count
    count_result = await db.execute(
        select(func.count(EcoWatt.id))
    )
    count = count_result.scalar() or 0

    return {
        "success": True,
        "data": {
            "last_sync_at": last_sync.isoformat() if last_sync else None,
            "record_count": count,
        },
    }


# =========================================================================
# Consumption France Sync
# =========================================================================


@router.post("/consumption-france")
async def sync_consumption_france(
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, Any]:
    """Sync French national consumption data from remote MyElectricalData gateway

    This endpoint starts a background sync job that fetches French national
    consumption data from the central MyElectricalData server and stores it locally.

    Returns:
        Dict with sync job status
    """
    logger.info("[API] Consumption France sync triggered")

    async def run_sync() -> None:
        async with async_session_maker() as background_db:
            sync_service = SyncService(background_db)
            await sync_service.sync_consumption_france()

    background_tasks.add_task(run_sync)

    return {
        "status": "started",
        "message": "Consumption France sync job started in background.",
    }


@router.post("/consumption-france/now")
async def sync_consumption_france_now(
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, Any]:
    """Sync French national consumption data immediately (blocking)

    This endpoint performs a synchronous sync and returns the results.
    Use this for initial setup or when you need immediate feedback.

    Returns:
        Dict with sync results
    """
    logger.info("[API] Consumption France sync triggered (immediate)")

    sync_service = SyncService(db)
    result = await sync_service.sync_consumption_france()

    success = len(result.get("errors", [])) == 0

    return {
        "success": success,
        "data": result,
        "message": f"Consumption France sync completed: {result.get('created', 0)} created, {result.get('updated', 0)} updated.",
    }


@router.get("/consumption-france/status")
async def get_consumption_france_sync_status(
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, Any]:
    """Get Consumption France sync status (last sync time with gateway)

    Returns:
        Dict with last sync timestamp and record count
    """
    from sqlalchemy import select, func
    from ..models.consumption_france import ConsumptionFrance

    sync_service = SyncService(db)

    # Get the last sync time with gateway
    last_sync = await sync_service.get_sync_tracker("consumption_france_client")

    # Get record count
    count_result = await db.execute(
        select(func.count(ConsumptionFrance.id))
    )
    count = count_result.scalar() or 0

    return {
        "success": True,
        "data": {
            "last_sync_at": last_sync.isoformat() if last_sync else None,
            "record_count": count,
        },
    }


# =========================================================================
# Generation Forecast Sync
# =========================================================================


@router.post("/generation-forecast")
async def sync_generation_forecast(
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, Any]:
    """Sync renewable generation forecast data from remote MyElectricalData gateway

    This endpoint starts a background sync job that fetches solar and wind
    generation forecasts from the central MyElectricalData server and stores them locally.

    Returns:
        Dict with sync job status
    """
    logger.info("[API] Generation Forecast sync triggered")

    async def run_sync() -> None:
        async with async_session_maker() as background_db:
            sync_service = SyncService(background_db)
            await sync_service.sync_generation_forecast()

    background_tasks.add_task(run_sync)

    return {
        "status": "started",
        "message": "Generation Forecast sync job started in background.",
    }


@router.post("/generation-forecast/now")
async def sync_generation_forecast_now(
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, Any]:
    """Sync renewable generation forecast data immediately (blocking)

    This endpoint performs a synchronous sync and returns the results.
    Use this for initial setup or when you need immediate feedback.

    Returns:
        Dict with sync results
    """
    logger.info("[API] Generation Forecast sync triggered (immediate)")

    sync_service = SyncService(db)
    result = await sync_service.sync_generation_forecast()

    success = len(result.get("errors", [])) == 0

    return {
        "success": success,
        "data": result,
        "message": f"Generation Forecast sync completed: {result.get('created', 0)} created, {result.get('updated', 0)} updated.",
    }


@router.get("/generation-forecast/status")
async def get_generation_forecast_sync_status(
    db: AsyncSession = Depends(get_db, scope="function"),
) -> dict[str, Any]:
    """Get Generation Forecast sync status (last sync time with gateway)

    Returns:
        Dict with last sync timestamp and record count
    """
    from sqlalchemy import select, func
    from ..models.generation_forecast import GenerationForecast

    sync_service = SyncService(db)

    # Get the last sync time with gateway
    last_sync = await sync_service.get_sync_tracker("generation_forecast_client")

    # Get record count
    count_result = await db.execute(
        select(func.count(GenerationForecast.id))
    )
    count = count_result.scalar() or 0

    return {
        "success": True,
        "data": {
            "last_sync_at": last_sync.isoformat() if last_sync else None,
            "record_count": count,
        },
    }

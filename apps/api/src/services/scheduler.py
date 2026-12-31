"""Background scheduler for periodic tasks"""
import asyncio
import logging
from datetime import datetime, UTC, timedelta
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from ..models.database import async_session_maker
from ..models.refresh_tracker import RefreshTracker
from .client_version_history import snapshot_day
from .edf_ejp import edf_ejp_service
from .edf_zen_flex import edf_zen_flex_service
from .ecowatt_forecast_cache import invalidate_forecast_cache
from .rte import rte_service

logger = logging.getLogger(__name__)


async def should_refresh(db: AsyncSession, cache_type: str, min_interval_minutes: int) -> bool:
    """Check if cache should be refreshed based on last refresh time"""
    result = await db.execute(
        select(RefreshTracker).where(RefreshTracker.cache_type == cache_type)
    )
    tracker = result.scalar_one_or_none()

    if not tracker:
        return True  # Never refreshed

    time_since_refresh = datetime.now(UTC) - tracker.last_refresh
    return bool(time_since_refresh > timedelta(minutes=min_interval_minutes))


async def update_refresh_time(db: AsyncSession, cache_type: str) -> None:
    """Update the last refresh time for a cache type"""
    result = await db.execute(
        select(RefreshTracker).where(RefreshTracker.cache_type == cache_type)
    )
    tracker = result.scalar_one_or_none()

    if tracker:
        tracker.last_refresh = datetime.now(UTC)  # type: ignore[assignment]
    else:
        new_tracker = RefreshTracker(cache_type=cache_type, last_refresh=datetime.now(UTC))
        db.add(new_tracker)

    await db.commit()


async def refresh_tempo_cache_task() -> None:
    """Refresh TEMPO cache from RTE API (runs every 10 minutes)"""
    while True:
        try:
            async with async_session_maker() as db:
                # Check if we should refresh (minimum 10 minutes between refreshes)
                if await should_refresh(db, 'tempo', 10):
                    logger.info(f"[SCHEDULER] {datetime.now(UTC).isoformat()} - Starting TEMPO cache refresh...")

                    # RTE API limitation: only today + tomorrow (after 6am)
                    updated_count = await rte_service.update_tempo_cache(db)
                    logger.info(f"[SCHEDULER] Successfully refreshed {updated_count} TEMPO days")

                    # Update last refresh time
                    await update_refresh_time(db, 'tempo')
                else:
                    logger.warning("[SCHEDULER] Skipping TEMPO refresh - last refresh too recent")

        except Exception as e:
            logger.error(f"[SCHEDULER ERROR] Failed to refresh TEMPO cache: {e}")
            import traceback
            traceback.print_exc()

        # Wait 10 minutes before next check
        await asyncio.sleep(600)


async def refresh_ecowatt_cache_task() -> None:
    """Refresh EcoWatt cache from RTE API (runs every hour)"""
    while True:
        try:
            async with async_session_maker() as db:
                # Check if we should refresh (minimum 60 minutes between refreshes)
                if await should_refresh(db, 'ecowatt', 60):
                    logger.info(f"[SCHEDULER] {datetime.now(UTC).isoformat()} - Starting EcoWatt cache refresh...")

                    updated_count = await rte_service.update_ecowatt_cache(db)
                    await invalidate_forecast_cache()
                    logger.info(f"[SCHEDULER] Successfully refreshed {updated_count} EcoWatt signals")

                    # Update last refresh time
                    await update_refresh_time(db, 'ecowatt')
                else:
                    logger.debug("[SCHEDULER] Skipping EcoWatt refresh - last refresh too recent")

        except Exception as e:
            logger.error(f"[SCHEDULER ERROR] Failed to refresh EcoWatt cache: {e}")
            import traceback
            traceback.print_exc()

        # Wait 1 hour before next check
        await asyncio.sleep(3600)


async def refresh_tempo_forecast_cache_task() -> None:
    """Refresh TEMPO forecast cache from RTE API (runs every 4 hours)

    Les prévisions Tempo utilisent les API RTE Consumption et Generation Forecast.
    On rafraîchit le cache toutes les 4 heures (RTE met à jour les prévisions vers 11h et 19h30).
    """
    import json
    from datetime import date

    from .cache import cache_service
    from .tempo_forecast import (
        FORECAST_CACHE_TTL_SECONDS,
        FORECAST_MAX_DAYS,
        build_forecast_payload,
        forecast_cache_key,
        load_season_days,
    )

    while True:
        try:
            async with async_session_maker() as db:
                # Check if we should refresh (minimum 4 hours between refreshes)
                if await should_refresh(db, 'tempo_forecast', 240):
                    logger.info(f"[SCHEDULER] {datetime.now(UTC).isoformat()} - Starting TEMPO forecast refresh...")

                    # MED-235 : même calcul que la route /tempo/forecast (stock jusqu'à
                    # aujourd'hui, jours publiés à 100 %), sous la clé que la route lit
                    # (6 jours : l'ancienne clé « :8 » n'était jamais lue).
                    current_date = date.today()
                    counts, published = await load_season_days(db, current_date, FORECAST_MAX_DAYS)
                    response_data = await build_forecast_payload(
                        counts, published, current_date, FORECAST_MAX_DAYS
                    )
                    # MED-238 : historique des prévisions émises (erreur avalée et journalisée)
                    from . import tempo_forecast_history

                    await tempo_forecast_history.record_forecasts(db, response_data, current_date)

                    cache_key = forecast_cache_key(current_date, FORECAST_MAX_DAYS)
                    await cache_service.set_raw(
                        cache_key, json.dumps(response_data), ttl=FORECAST_CACHE_TTL_SECONDS
                    )

                    logger.info(
                        f"[SCHEDULER] Successfully refreshed TEMPO forecast cache "
                        f"({len(response_data['forecasts'])} days)"
                    )

                    # Update last refresh time
                    await update_refresh_time(db, 'tempo_forecast')
                else:
                    logger.debug("[SCHEDULER] Skipping TEMPO forecast refresh - last refresh too recent")

        except Exception as e:
            logger.error(f"[SCHEDULER ERROR] Failed to refresh TEMPO forecast cache: {e}")
            import traceback
            traceback.print_exc()

        # Wait 4 hours before next check
        await asyncio.sleep(4 * 3600)


async def refresh_consumption_france_cache_task() -> None:
    """Refresh Consumption France cache from RTE API (runs every 15 minutes)

    Les données de consommation nationale sont mises à jour toutes les 15 minutes.
    """
    while True:
        try:
            async with async_session_maker() as db:
                # Check if we should refresh (minimum 15 minutes between refreshes)
                if await should_refresh(db, 'consumption_france', 15):
                    logger.info(f"[SCHEDULER] {datetime.now(UTC).isoformat()} - Starting Consumption France cache refresh...")

                    updated_count = await rte_service.update_consumption_france_cache(db)
                    logger.info(f"[SCHEDULER] Successfully refreshed {updated_count} Consumption France records")

                    # Update last refresh time
                    await update_refresh_time(db, 'consumption_france')
                else:
                    logger.debug("[SCHEDULER] Skipping Consumption France refresh - last refresh too recent")

        except Exception as e:
            logger.error(f"[SCHEDULER ERROR] Failed to refresh Consumption France cache: {e}")
            import traceback
            traceback.print_exc()

        # Wait 15 minutes before next check
        await asyncio.sleep(900)


async def refresh_generation_forecast_cache_task() -> None:
    """Refresh Generation Forecast cache from RTE API (runs every 30 minutes)

    Les prévisions de production renouvelable sont mises à jour régulièrement.
    """
    while True:
        try:
            async with async_session_maker() as db:
                # Check if we should refresh (minimum 30 minutes between refreshes)
                if await should_refresh(db, 'generation_forecast', 30):
                    logger.info(f"[SCHEDULER] {datetime.now(UTC).isoformat()} - Starting Generation Forecast cache refresh...")

                    updated_count = await rte_service.update_generation_forecast_cache(db)
                    logger.info(f"[SCHEDULER] Successfully refreshed {updated_count} Generation Forecast records")

                    # Update last refresh time
                    await update_refresh_time(db, 'generation_forecast')
                else:
                    logger.debug("[SCHEDULER] Skipping Generation Forecast refresh - last refresh too recent")

        except Exception as e:
            logger.error(f"[SCHEDULER ERROR] Failed to refresh Generation Forecast cache: {e}")
            import traceback
            traceback.print_exc()

        # Wait 30 minutes before next check
        await asyncio.sleep(1800)


async def refresh_zen_flex_cache_task() -> None:
    """Rafraîchit le calendrier EDF Zen Flex (toutes les 10 minutes, rattrapage de l'historique par lots)"""
    while True:
        try:
            async with async_session_maker() as db:
                if await should_refresh(db, 'zen_flex', 10):
                    result = await edf_zen_flex_service.update_zen_flex_cache(db)
                    logger.info(
                        f"[SCHEDULER] Zen Flex : {result['updated']} jours mis à jour, {result['backfilled']} rattrapés"
                    )
                    if result["errors"]:
                        logger.warning(f"[SCHEDULER] Zen Flex : {len(result['errors'])} erreurs : {result['errors'][:3]}")
                    await update_refresh_time(db, 'zen_flex')
        except Exception as e:
            logger.error(f"[SCHEDULER ERROR] Failed to refresh Zen Flex cache: {e}", exc_info=True)

        await asyncio.sleep(600)


async def refresh_ejp_cache_task() -> None:
    """Rafraîchit le calendrier EJP d'EDF, au plus une fois par heure (une requête pour la saison en cours)"""
    while True:
        try:
            async with async_session_maker() as db:
                if await should_refresh(db, 'ejp', 60):
                    # Un refus d'EDF est signalé une seule fois par le service, et n'est redemandé qu'une heure plus tard
                    result = await edf_ejp_service.update_ejp_cache(db)
                    if result["created"] or result["updated"]:
                        logger.info(f"[SCHEDULER] EJP : {result['created']} jours ajoutés, {result['updated']} corrigés")
                    await update_refresh_time(db, 'ejp')
        except Exception as e:
            logger.error(f"[SCHEDULER ERROR] Failed to refresh EJP cache: {e}", exc_info=True)

        await asyncio.sleep(600)


async def snapshot_client_versions_task() -> None:
    """MED-249 : instantané du jour des versions de clients (toutes les 10 minutes, jour UTC courant seulement)"""
    while True:
        try:
            async with async_session_maker() as db:
                if await should_refresh(db, 'client_versions_daily', 9):
                    written = await snapshot_day(db)
                    logger.debug(f"[SCHEDULER] versions des clients : {written} lignes pour aujourd'hui")
                    await update_refresh_time(db, 'client_versions_daily')
        except Exception as e:
            logger.warning(f"[SCHEDULER] instantané des versions de clients en échec : {type(e).__name__}: {e}")

        await asyncio.sleep(600)


def start_background_tasks() -> list["asyncio.Task[None]"]:
    """Start all background tasks ; rend les tâches pour qu'un pod qui perd la main puisse les annuler."""
    tasks = [
        asyncio.create_task(refresh_tempo_cache_task()),
        asyncio.create_task(refresh_ecowatt_cache_task()),
        asyncio.create_task(refresh_tempo_forecast_cache_task()),
        asyncio.create_task(refresh_consumption_france_cache_task()),
        asyncio.create_task(refresh_generation_forecast_cache_task()),
        asyncio.create_task(refresh_zen_flex_cache_task()),
        asyncio.create_task(refresh_ejp_cache_task()),
        asyncio.create_task(snapshot_client_versions_task()),
    ]
    logger.info("[SCHEDULER] Background tasks started (Tempo, EcoWatt, Tempo Forecast, Consumption France, Generation Forecast, Zen Flex, EJP, versions des clients)")
    return tasks


class Election(Protocol):
    """Contrat de startup_lock.LeaderElection utilisé ici."""

    async def try_acquire(self) -> bool: ...

    async def still_leader(self) -> bool: ...

    async def release(self) -> None: ...


async def _cancel(tasks: list["asyncio.Task[None]"]) -> None:
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def run_background_tasks_as_leader(election: Election) -> None:
    """Tâches de fond sur UN seul pod (MED-174) : celui qui tient le verrou de leader.

    Les autres pods retentent l'élection toutes les LEADER_RETRY_SECONDS ; le leader vérifie à chaque tour qu'il
    tient toujours le verrou, et arrête ses tâches s'il l'a perdu (connexion coupée) pour laisser la main.
    Annulée à l'arrêt du pod : annule les tâches et rend le verrou. Une erreur d'élection (base injoignable)
    n'arrête pas la boucle.
    """
    tasks: list["asyncio.Task[None]"] = []
    try:
        while True:
            try:
                if tasks:
                    if not await election.still_leader():
                        logger.warning("[SCHEDULER] verrou de leader perdu : tâches de fond arrêtées sur ce pod")
                        await _cancel(tasks)
                        tasks = []
                elif await election.try_acquire():
                    tasks = start_background_tasks()
            except Exception as e:
                logger.warning(f"[SCHEDULER] élection du leader en échec : {type(e).__name__}: {e}")
            await asyncio.sleep(settings.LEADER_RETRY_SECONDS)
    finally:
        await _cancel(tasks)
        try:
            await election.release()
        except Exception as e:
            logger.warning(f"[SCHEDULER] verrou de leader non rendu : {type(e).__name__}: {e}")

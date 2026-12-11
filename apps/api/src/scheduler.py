"""Scheduler for Client Mode

Runs background tasks (Europe/Paris, ~20 gateway calls a day):
- Startup runs are delayed by a random 0-5 min, crons by a random 0-10 min (MED-164, MED-171)
- Sync PDL data at startup, every 30 min from 6h to 9h30, then 12h and 18h
- Run scheduled exports after each sync, and every minute when due
- Sync Tempo every hour from 7h to 23h, only while tomorrow's color is unknown
- Sync EcoWatt at 12h15 (friday) and 17h (daily) if J+3 is incomplete
- Republish Home Assistant Tempo sensors at 6h and 22h Paris (Tempo day and HP/HC boundaries, MED-195)

Uses APScheduler for task scheduling.
"""

import asyncio
import logging
import random
from datetime import datetime, UTC, timedelta
from typing import Any, Optional, TYPE_CHECKING
from zoneinfo import ZoneInfo

from .config import settings

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession
    from .models.client_mode import ExportConfig

logger = logging.getLogger(__name__)

# MED-164 : sans gigue, tous les clients auto-hébergés appellent la passerelle à la même seconde
# (811 appels en une minute à 21:00 le 04/12). Chaque cron est retardé d'un tirage uniforme entre
# 0 et N secondes (APScheduler, jamais en avance). 10 min étalent la rafale ; zen-flex, toutes les
# 15 min, garde 5 min pour que ses passages restent espacés.
GATEWAY_JITTER_SECONDS = 600
FREQUENT_GATEWAY_JITTER_SECONDS = 300

# MED-171 : les passages du démarrage partaient à la seconde du lancement, donc en rafale quand beaucoup
# de clients redémarrent ensemble (mise à jour d'image, coupure). Chacun tire son propre délai entre 0 et
# 5 min. Le déclenchement manuel (POST /sync/trigger) appelle sync_all directement : il reste immédiat.
STARTUP_JITTER_SECONDS = 300


def _startup_run_time() -> datetime:
    """Premier passage d'un job de démarrage : maintenant plus un délai aléatoire propre à ce job."""
    return datetime.now(UTC) + timedelta(seconds=random.uniform(0, STARTUP_JITTER_SECONDS))  # noqa: S311

# Jobs de synchro PDL (MED-153) : APScheduler saute par défaut un passage en retard de plus d'1 s (boucle
# occupée, conteneur en pause). Un retard de 25 min reste rattrapé, une seule fois (coalesce), avant le
# créneau suivant (toutes les 30 min le matin) ; le verrou évite le chevauchement.
SYNC_JOB_OPTIONS: dict[str, Any] = {"coalesce": True, "misfire_grace_time": 25 * 60}

# MED-195 (issue #261) : la journée Tempo bascule à 6 h et les HC commencent à 22 h, heure de Paris quel
# que soit le TZ du conteneur. Aucune gigue : seul le broker MQTT local est appelé, jamais la passerelle.
TEMPO_BOUNDARY_TZ = ZoneInfo("Europe/Paris")
# Premier passage peu après le démarrage : une borne manquée pendant un arrêt (jobstore en mémoire, export
# HA manuel) laisserait sinon la couleur et le prix de la veille jusqu'à la borne suivante.
TEMPO_BOUNDARY_STARTUP_DELAY_SECONDS = 60

# Try to import apscheduler
try:
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    from apscheduler.triggers.interval import IntervalTrigger
    from apscheduler.triggers.cron import CronTrigger

    APSCHEDULER_AVAILABLE = True
except ImportError:
    APSCHEDULER_AVAILABLE = False
    logger.warning("[SCHEDULER] APScheduler not installed. Automatic sync disabled.")


class SyncScheduler:
    """Scheduler for automatic data synchronization

    Syncs PDL data when Enedis publishes (morning) and runs scheduled exports after each sync.
    """

    def __init__(self) -> None:
        self._scheduler: Optional["AsyncIOScheduler"] = None
        self._running = False
        # Une seule sync PDL à la fois : la sync du démarrage peut encore tourner au cron suivant
        self._sync_lock = asyncio.Lock()
        # Bilan du dernier passage de synchro PDL (MED-153), exposé par /sync/status
        self.last_sync_run: dict[str, Any] | None = None
        # Calendriers dont le saut faute de lecteur a déjà été annoncé en info (issue #272)
        self._calendar_skip_logged: set[str] = set()

    def start(self) -> None:
        """Start the scheduler

        Only starts if:
        - CLIENT_MODE is enabled
        - APScheduler is available
        """
        if not settings.CLIENT_MODE:
            logger.info("[SCHEDULER] Not starting scheduler (CLIENT_MODE is False)")
            return

        if not APSCHEDULER_AVAILABLE:
            logger.error("[SCHEDULER] APScheduler not installed. Install with: pip install apscheduler")
            return

        if self._running:
            logger.warning("[SCHEDULER] Scheduler already running")
            return

        self._scheduler = AsyncIOScheduler()

        # Sync PDL : au démarrage, puis quand Enedis publie J-1 (matin), puis 2 contrôles en journée
        self._scheduler.add_job(
            self._run_sync,
            id="sync_all_startup",
            **SYNC_JOB_OPTIONS,
            name="Sync all PDLs (startup)",
            replace_existing=True,
            next_run_time=_startup_run_time(),
        )
        self._scheduler.add_job(
            self._run_sync,
            trigger=CronTrigger(hour="6-9", minute="*/30", jitter=GATEWAY_JITTER_SECONDS),
            id="sync_all_morning",
            **SYNC_JOB_OPTIONS,
            name="Sync all PDLs (6h-9h30 every 30 min)",
            replace_existing=True,
        )
        self._scheduler.add_job(
            self._run_sync,
            trigger=CronTrigger(hour="12,18", minute=0, jitter=GATEWAY_JITTER_SECONDS),
            id="sync_all_daytime",
            **SYNC_JOB_OPTIONS,
            name="Sync all PDLs (12h, 18h)",
            replace_existing=True,
        )

        # Add export scheduler job - runs every minute to check for due exports
        self._scheduler.add_job(
            self._run_scheduled_exports,
            trigger=IntervalTrigger(minutes=1),
            id="run_scheduled_exports",
            name="Check and run scheduled exports",
            replace_existing=True,
        )

        # Capteurs Tempo de Home Assistant republiés aux bornes de la journée Tempo (MED-195) : sinon la
        # couleur en vigueur et le prix courant attendent l'export MQTT planifié (30 min par défaut, ou manuel)
        self._scheduler.add_job(
            self._run_tempo_boundary_exports,
            trigger=CronTrigger(hour="6,22", minute=0, timezone=TEMPO_BOUNDARY_TZ),
            id="export_tempo_boundaries",
            name="Republish Home Assistant Tempo sensors (6h, 22h Paris)",
            next_run_time=datetime.now(UTC) + timedelta(seconds=TEMPO_BOUNDARY_STARTUP_DELAY_SECONDS),
            replace_existing=True,
            coalesce=True,
            misfire_grace_time=10 * 60,
        )

        # Add Tempo sync job - every hour from 7h to 23h, only while tomorrow's color is unknown
        # (RTE publie vers 10h40) + run immédiat au démarrage pour remplir l'historique si absent
        self._scheduler.add_job(
            self._run_tempo_sync,
            trigger=CronTrigger(minute=0, hour="7-23", jitter=GATEWAY_JITTER_SECONDS),
            id="sync_tempo",
            name="Sync Tempo calendar from gateway",
            replace_existing=True,
        )
        # Sync initiale Tempo au démarrage (indépendante du cron)
        self._scheduler.add_job(
            self._run_tempo_sync,
            id="sync_tempo_startup",
            name="Sync Tempo calendar (startup)",
            replace_existing=True,
            next_run_time=_startup_run_time(),
        )

        # Zen Flex : J+1 publié par EDF en cours de journée, même rythme que Tempo
        self._scheduler.add_job(
            self._run_zen_flex_sync,
            trigger=CronTrigger(minute="*/15", hour="6-23", jitter=FREQUENT_GATEWAY_JITTER_SECONDS),
            id="sync_zen_flex",
            name="Sync Zen Flex calendar from gateway",
            replace_existing=True,
            next_run_time=_startup_run_time(),  # Run au démarrage
        )

        # Add EcoWatt sync jobs
        # 1. Daily at 17h00 - RTE updates J+3 around 17h
        self._scheduler.add_job(
            self._run_ecowatt_sync,
            trigger=CronTrigger(hour=17, minute=0, jitter=GATEWAY_JITTER_SECONDS),
            id="sync_ecowatt_daily",
            name="Sync EcoWatt daily at 17h",
            replace_existing=True,
        )
        # 2. Friday at 12h15 - RTE updates earlier on Fridays
        self._scheduler.add_job(
            self._run_ecowatt_sync,
            trigger=CronTrigger(day_of_week="fri", hour=12, minute=15, jitter=GATEWAY_JITTER_SECONDS),
            id="sync_ecowatt_friday",
            name="Sync EcoWatt Friday at 12h15",
            replace_existing=True,
        )
        # 3. Fallback at 8h30 and 20h30 if J+3 data is incomplete (and at startup)
        self._scheduler.add_job(
            self._run_ecowatt_sync_if_incomplete,
            trigger=CronTrigger(hour="8,20", minute=30, jitter=GATEWAY_JITTER_SECONDS),
            id="sync_ecowatt_fallback",
            name="Sync EcoWatt if incomplete (8h30, 20h30)",
            replace_existing=True,
            next_run_time=_startup_run_time(),  # Run au démarrage
        )

        # Add Consumption France sync job - 8h, 14h, 20h
        # (au démarrage seulement si la dernière sync a plus de 6 h : redémarrages répétés)
        self._scheduler.add_job(
            self._run_consumption_france_sync,
            trigger=CronTrigger(hour="8,14,20", minute=0, jitter=GATEWAY_JITTER_SECONDS),
            id="sync_consumption_france",
            name="Sync Consumption France from gateway (8h, 14h, 20h)",
            replace_existing=True,
        )
        self._scheduler.add_job(
            self._run_consumption_france_sync,
            id="sync_consumption_france_startup",
            name="Sync Consumption France (startup)",
            replace_existing=True,
            next_run_time=_startup_run_time(),
            kwargs={"min_interval": timedelta(hours=6)},
        )

        # Add Generation Forecast sync job - 9h, 21h (au démarrage si plus de 12 h)
        self._scheduler.add_job(
            self._run_generation_forecast_sync,
            trigger=CronTrigger(hour="9,21", minute=0, jitter=GATEWAY_JITTER_SECONDS),
            id="sync_generation_forecast",
            name="Sync Generation Forecast from gateway (9h, 21h)",
            replace_existing=True,
        )
        self._scheduler.add_job(
            self._run_generation_forecast_sync,
            id="sync_generation_forecast_startup",
            name="Sync Generation Forecast (startup)",
            replace_existing=True,
            next_run_time=_startup_run_time(),
            kwargs={"min_interval": timedelta(hours=12)},
        )

        self._scheduler.start()
        self._running = True

        logger.info(
            "[SCHEDULER] Started (~20 gateway calls a day). PDL: startup, 6h-9h30 every 30 min, 12h, 18h. "
            "Tempo: hourly 7h-23h while tomorrow is unknown. EcoWatt: 17h, Friday 12h15, fallback 8h30/20h30. "
            "France: 8h/14h/20h. Forecast: 9h/21h. "
            f"Jitter: startup 0-{STARTUP_JITTER_SECONDS}s, crons 0-{GATEWAY_JITTER_SECONDS}s."
        )

    def stop(self) -> None:
        """Stop the scheduler"""
        if self._scheduler and self._running:
            self._scheduler.shutdown(wait=False)
            self._running = False
            logger.info("[SCHEDULER] Stopped")

    async def _run_sync(self) -> None:
        """Run sync job, then the scheduled exports (fresh data, even after a partial sync)"""
        if self._sync_lock.locked():
            logger.info("[SCHEDULER] Sync already running, skipping this run")
            return
        async with self._sync_lock:
            await self._run_sync_locked()

    async def _run_sync_locked(self) -> None:
        logger.info("[SCHEDULER] Starting scheduled sync...")
        run: dict[str, Any] = {
            "started_at": datetime.now(UTC).isoformat(),
            "finished_at": None,
            "success": False,
            "error": None,
        }

        try:
            # Import here to avoid circular imports
            from .models.database import async_session_maker
            from .services.sync import PDL_LIST_MAX_AGE, SyncService

            async with async_session_maker() as db:
                sync_service = SyncService(db)
                # Liste des PDL relue au plus une fois par heure par le planificateur (MED-171)
                result = await sync_service.sync_all(max_pdl_list_age=PDL_LIST_MAX_AGE)

                if result.get("success"):
                    run["success"] = True
                    logger.info("[SCHEDULER] Sync completed successfully")
                else:
                    errors = result.get("errors", [])
                    run["error"] = "; ".join(
                        f"{e.get('pdl') or 'global'} : {e.get('error')}" for e in errors[:5]
                    ) or "Synchro en échec sans détail"
                    logger.warning(f"[SCHEDULER] Sync completed with {len(errors)} errors")

        except Exception as e:
            run["error"] = str(e) or type(e).__name__
            logger.error(f"[SCHEDULER] Sync failed: {run['error']}")
        finally:
            run["finished_at"] = datetime.now(UTC).isoformat()
            self.last_sync_run = run

        await self._run_scheduled_exports(force=True)

    async def _run_scheduled_exports(self, force: bool = False) -> None:
        """Vérifie les exports planifiés et les exécute

        Gère deux planifications indépendantes pour Home Assistant :
        - MQTT Discovery : export_interval_minutes (colonne DB) + next_export_at (colonne DB)
        - Energy Dashboard : energy_interval_minutes (JSON config) + next_energy_export_at (JSON config)

        Pour les autres types (VictoriaMetrics, MQTT), seul export_interval_minutes est utilisé.
        force=True (après une sync) lance tous les exports planifiés sans attendre leur échéance ;
        les exports manuels (sans intervalle) ne sont jamais lancés par le scheduler.
        """
        try:
            from sqlalchemy import select

            from .models.client_mode import ExportConfig, ExportType
            from .models.database import async_session_maker

            now = datetime.now(UTC)

            async with async_session_maker() as db:
                # Récupérer toutes les configs activées
                stmt = select(ExportConfig).where(
                    ExportConfig.is_enabled.is_(True),
                )
                result = await db.execute(stmt)
                configs = result.scalars().all()

                for config in configs:
                    # --- Planification MQTT (colonne DB) ---
                    mqtt_interval = config.export_interval_minutes
                    if mqtt_interval and mqtt_interval > 0:
                        if force or not config.next_export_at or config.next_export_at <= now:
                            logger.info(f"[SCHEDULER] MQTT export due: {config.name}")
                            try:
                                await self._run_export(db, config, run_mqtt=True, run_energy=False)
                                config.next_export_at = now + timedelta(minutes=mqtt_interval)
                                await db.commit()
                            except Exception as e:
                                logger.error(f"[SCHEDULER] MQTT export failed for {config.name}: {e}")
                                config.last_export_status = "failed"
                                config.last_export_error = str(e)[:500]
                                config.next_export_at = now + timedelta(minutes=mqtt_interval)
                                await db.commit()

                    # --- Planification Energy Dashboard (JSON config, HA uniquement) ---
                    if config.export_type == ExportType.HOME_ASSISTANT:
                        cfg = config.config or {}
                        energy_interval = cfg.get("energy_interval_minutes")
                        if energy_interval and energy_interval > 0:
                            next_energy_str = cfg.get("next_energy_export_at")
                            next_energy_at = None
                            if next_energy_str:
                                try:
                                    next_energy_at = datetime.fromisoformat(next_energy_str)
                                except (ValueError, TypeError):
                                    pass

                            if force or not next_energy_at or next_energy_at <= now:
                                logger.info(f"[SCHEDULER] Energy Dashboard export due: {config.name}")
                                try:
                                    await self._run_export(db, config, run_mqtt=False, run_energy=True)
                                    # Stocker next_energy_export_at dans le JSON config
                                    updated_config = dict(config.config)
                                    updated_config["next_energy_export_at"] = (now + timedelta(minutes=energy_interval)).isoformat()
                                    config.config = updated_config
                                    await db.commit()
                                except Exception as e:
                                    logger.error(f"[SCHEDULER] Energy Dashboard export failed for {config.name}: {e}")
                                    updated_config = dict(config.config)
                                    updated_config["next_energy_export_at"] = (now + timedelta(minutes=energy_interval)).isoformat()
                                    config.config = updated_config
                                    await db.commit()

        except Exception as e:
            logger.error(f"[SCHEDULER] Scheduled exports check failed: {e}")

    async def _run_tempo_boundary_exports(self) -> None:
        """Republier les capteurs Tempo de chaque export Home Assistant actif qui les publie (MED-195)

        MQTT Discovery désactivé ou les deux groupes Tempo décochés : config ignorée. Broker absent :
        run_tempo_export ne fait rien. Une config en échec n'empêche pas les suivantes.
        """
        try:
            from sqlalchemy import select

            from .models.client_mode import ExportConfig, ExportType
            from .models.database import async_session_maker
            from .services.exporters import HomeAssistantExporter

            async with async_session_maker() as db:
                result = await db.execute(select(ExportConfig).where(ExportConfig.is_enabled.is_(True)))
                for config in result.scalars().all():
                    options = config.config or {}
                    if config.export_type != ExportType.HOME_ASSISTANT or not options.get("mqtt_enabled", True):
                        continue
                    if not (options.get("export_rte_tempo", True) or options.get("export_edf_tempo", True)):
                        continue
                    try:
                        usage_point_ids = await self._export_usage_point_ids(db, config)
                        count = await HomeAssistantExporter(options).run_tempo_export(db, usage_point_ids)
                        logger.info(f"[SCHEDULER] Tempo republié (6h/22h) : {config.name}, {count} entités")
                    except Exception as e:
                        logger.error(f"[SCHEDULER] Tempo (6h/22h) en échec pour {config.name}: {e}")
        except Exception as e:
            logger.error(f"[SCHEDULER] Tempo (6h/22h) : lecture des exports impossible: {e}")

    async def _export_usage_point_ids(self, db: "AsyncSession", config: "ExportConfig") -> list[str]:
        """PDL d'un export : ceux de la config, sinon tous les PDL synchronisés

        Consommation OU production : un PDL production seule n'a plus de consommation synchronisée
        depuis #234 (MED-173).
        """
        if config.usage_point_ids:
            return list(config.usage_point_ids)
        from sqlalchemy import select, union

        from .models.client_mode import ConsumptionData, ProductionData

        result = await db.execute(
            union(select(ConsumptionData.usage_point_id), select(ProductionData.usage_point_id))
        )
        return [row[0] for row in result.all()]

    async def _run_export(
        self,
        db: "AsyncSession",
        config: "ExportConfig",
        run_mqtt: bool = True,
        run_energy: bool = True,
    ) -> None:
        """Exécute un export selon les flags demandés

        Pour Home Assistant, MQTT et Energy Dashboard sont indépendants :
        - run_mqtt=True : exécute MQTT Discovery (si mqtt_enabled dans config)
        - run_energy=True : exécute Energy Dashboard (si energy_enabled dans config)

        Args:
            db: Database session (AsyncSession)
            config: Export configuration (ExportConfig)
            run_mqtt: Exécuter la partie MQTT Discovery
            run_energy: Exécuter la partie Energy Dashboard
        """
        from sqlalchemy import select

        from .models.client_mode import (
            ConsumptionData,
            ProductionData,
            DataGranularity,
            ExportType,
        )
        from .services.exporters import (
            HomeAssistantExporter,
            MQTTExporter,
            VictoriaMetricsExporter,
        )
        from .services.exporters.base import pdls_without_consumption

        logger.info(f"[SCHEDULER] Running export: {config.name} ({config.export_type.value}) [mqtt={run_mqtt}, energy={run_energy}]")

        # Get PDLs to export
        usage_point_ids = await self._export_usage_point_ids(db, config)

        total_exported = 0
        errors: list[str] = []

        # Home Assistant : délègue à run_full_export avec les flags
        if config.export_type == ExportType.HOME_ASSISTANT:
            exporter = HomeAssistantExporter(config.config)
            try:
                ha_results = await exporter.run_full_export(
                    db, usage_point_ids,
                    run_mqtt=run_mqtt,
                    run_energy=run_energy,
                )
                total_exported += (
                    ha_results.get("consumption", 0)
                    + ha_results.get("production", 0)
                    + ha_results.get("tempo", 0)
                    + ha_results.get("ecowatt", 0)
                )
                # Statistiques importées dans l'Energy Dashboard (sinon « 0 records » même en cas de succès)
                energy_results = ha_results.get("energy_dashboard") or {}
                total_exported += (
                    energy_results.get("consumption", 0)
                    + energy_results.get("cost", 0)
                    + energy_results.get("production", 0)
                )
                if ha_results.get("errors"):
                    errors.extend(ha_results["errors"])
            except Exception as e:
                logger.error(f"[SCHEDULER] Home Assistant export failed: {e}")
                errors.append(str(e))

        # VictoriaMetrics handling
        elif config.export_type == ExportType.VICTORIAMETRICS:
            vm_exporter = VictoriaMetricsExporter(config.config)
            # PDL production seule : pas de consommation poussée, la production reste (#234, MED-173)
            no_consumption = await pdls_without_consumption(db, usage_point_ids)

            for pdl in usage_point_ids:
                with_consumption = pdl not in no_consumption
                # Export consumption daily
                if config.export_consumption and with_consumption:
                    cons_daily_stmt = select(ConsumptionData).where(
                        ConsumptionData.usage_point_id == pdl,
                        ConsumptionData.granularity == DataGranularity.DAILY,
                    )
                    cons_daily_result = await db.execute(cons_daily_stmt)
                    data = [
                        {"date": r.date.isoformat(), "value": r.value}
                        for r in cons_daily_result.scalars().all()
                    ]
                    if data:
                        count = await vm_exporter.export_consumption(pdl, data, "daily")
                        total_exported += count

                # Export consumption detailed (if enabled)
                if config.export_consumption and config.export_detailed and with_consumption:
                    cons_detail_stmt = select(ConsumptionData).where(
                        ConsumptionData.usage_point_id == pdl,
                        ConsumptionData.granularity == DataGranularity.DETAILED,
                    )
                    cons_detail_result = await db.execute(cons_detail_stmt)
                    data = [
                        {
                            "date": f"{r.date.isoformat()}T{r.interval_start}:00" if r.interval_start else r.date.isoformat(),
                            "value": r.value,
                        }
                        for r in cons_detail_result.scalars().all()
                    ]
                    if data:
                        count = await vm_exporter.export_consumption(pdl, data, "detailed")
                        total_exported += count

                # Export production daily
                if config.export_production:
                    prod_daily_stmt = select(ProductionData).where(
                        ProductionData.usage_point_id == pdl,
                        ProductionData.granularity == DataGranularity.DAILY,
                    )
                    prod_daily_result = await db.execute(prod_daily_stmt)
                    data = [
                        {"date": r.date.isoformat(), "value": r.value}
                        for r in prod_daily_result.scalars().all()
                    ]
                    if data:
                        count = await vm_exporter.export_production(pdl, data, "daily")
                        total_exported += count

                # Export production detailed (if enabled)
                if config.export_production and config.export_detailed:
                    prod_detail_stmt = select(ProductionData).where(
                        ProductionData.usage_point_id == pdl,
                        ProductionData.granularity == DataGranularity.DETAILED,
                    )
                    prod_detail_result = await db.execute(prod_detail_stmt)
                    data = [
                        {
                            "date": f"{r.date.isoformat()}T{r.interval_start}:00" if r.interval_start else r.date.isoformat(),
                            "value": r.value,
                        }
                        for r in prod_detail_result.scalars().all()
                    ]
                    if data:
                        count = await vm_exporter.export_production(pdl, data, "detailed")
                        total_exported += count
        elif config.export_type == ExportType.MQTT:
            mqtt_exporter = MQTTExporter(config.config)
            # Cases de la configuration : quotidien et courbe par PDL (MED-168)
            mqtt_results = await mqtt_exporter.run_full_export(
                db,
                usage_point_ids,
                export_consumption=config.export_consumption,
                export_production=config.export_production,
                export_detailed=config.export_detailed,
            )
            total_exported += sum(
                mqtt_results.get(key, 0)
                for key in (
                    "consumption",
                    "production",
                    "tempo",
                    "zen_flex",
                    "ecowatt",
                    "consumption_daily",
                    "production_daily",
                    "consumption_detailed",
                    "production_detailed",
                )
            )
            if mqtt_results.get("errors"):
                errors.extend(mqtt_results["errors"])
        else:
            raise ValueError(f"Unknown export type: {config.export_type}")

        # Update config status
        config.last_export_at = datetime.now(UTC)
        config.last_export_status = "success" if not errors else "partial"
        config.last_export_error = "; ".join(errors[:3]) if errors else None  # Limit to first 3 errors
        config.export_count += 1
        await db.commit()

        logger.info(f"[SCHEDULER] Export {config.name} completed: {total_exported} records")

    def _log_calendar_skip(self, name: str) -> None:
        """Saut d'une synchro de calendrier sans lecteur : en info au premier passage, en debug ensuite"""
        message = (
            f"[SCHEDULER] {name} : aucun lecteur planifié (export HA, MQTT, VictoriaMetrics, PDL), "
            f"synchro sautée ; les pages du client le rafraîchissent à la lecture"
        )
        if name in self._calendar_skip_logged:
            logger.debug(message)
        else:
            self._calendar_skip_logged.add(name)
            logger.info(message)

    async def _run_tempo_sync(self) -> None:
        """Run Tempo sync job

        Sync si :
        - La table est vide (première exécution → sync historique complet)
        - La couleur de demain n'est pas encore connue
        """
        logger.debug("[SCHEDULER] Checking if Tempo sync is needed...")

        try:
            from sqlalchemy import select, func

            from .models.database import async_session_maker
            from .models.tempo_day import TempoDay
            from .services import calendar_demand
            from .services.sync import SyncService

            async with async_session_maker() as db:
                # Issue #272 : aucun lecteur planifié, pas d'appel passerelle (les pages rafraîchissent à la lecture)
                if not await calendar_demand.tempo_needed(db):
                    self._log_calendar_skip("Tempo")
                    return
                self._calendar_skip_logged.discard("Tempo")

                # Vérifier si la table est vide (sync initiale nécessaire)
                count_result = await db.execute(select(func.count()).select_from(TempoDay))
                total_days = count_result.scalar() or 0

                if total_days == 0:
                    logger.info("[SCHEDULER] Table Tempo vide, sync initiale depuis la passerelle...")
                    sync_service = SyncService(db)
                    sync_result = await sync_service.sync_tempo()
                    created = sync_result.get('created', 0)
                    updated = sync_result.get('updated', 0)
                    if sync_result.get("errors"):
                        logger.warning(f"[SCHEDULER] Tempo sync initiale avec erreurs: {sync_result['errors']}")
                    else:
                        logger.info(f"[SCHEDULER] Tempo sync initiale: {created} créés, {updated} mis à jour")
                    return

                # Check if tomorrow's color is already known
                tomorrow = (datetime.now(UTC) + timedelta(days=1)).strftime("%Y-%m-%d")

                result = await db.execute(
                    select(TempoDay).where(TempoDay.id == tomorrow)
                )
                tomorrow_day = result.scalar_one_or_none()

                if tomorrow_day and tomorrow_day.color:
                    logger.debug(f"[SCHEDULER] Tomorrow's Tempo color already known: {tomorrow_day.color.value}")
                    return

                # Tomorrow's color is not known, sync from gateway
                logger.info("[SCHEDULER] Tomorrow's Tempo color unknown, syncing from gateway...")
                sync_service = SyncService(db)
                sync_result = await sync_service.sync_tempo()

                if sync_result.get("errors"):
                    logger.warning(f"[SCHEDULER] Tempo sync completed with errors: {sync_result['errors']}")
                else:
                    logger.info(
                        f"[SCHEDULER] Tempo sync completed: "
                        f"{sync_result.get('created', 0)} created, {sync_result.get('updated', 0)} updated"
                    )

        except Exception as e:
            logger.error(f"[SCHEDULER] Tempo sync failed: {e}")

    async def _run_zen_flex_sync(self) -> None:
        """Synchro Zen Flex si demain est inconnu ou si l'historique local a des trous"""
        try:
            from sqlalchemy import func, select

            from .models.database import async_session_maker
            from .models.zen_flex_day import ZenFlexDay
            from .services import calendar_demand
            from .services.edf_zen_flex import OFFER_START, paris_today
            from .services.sync import SyncService

            async with async_session_maker() as db:
                # Issue #272 : aucun lecteur planifié, pas d'appel passerelle (les pages rafraîchissent à la lecture)
                if not await calendar_demand.zen_flex_needed(db):
                    self._log_calendar_skip("Zen Flex")
                    return
                self._calendar_skip_logged.discard("Zen Flex")

                today = paris_today()
                tomorrow = today + timedelta(days=1)
                known = (await db.execute(
                    select(func.count()).select_from(ZenFlexDay).where(ZenFlexDay.date.between(OFFER_START, today))
                )).scalar() or 0
                tomorrow_known = (await db.execute(
                    select(ZenFlexDay.id).where(ZenFlexDay.date == tomorrow)
                )).scalar_one_or_none()

                if tomorrow_known and known >= (today - OFFER_START).days + 1:
                    logger.debug("[SCHEDULER] Zen Flex à jour, pas de synchro")
                    return

                sync_result = await SyncService(db).sync_zen_flex()
                if sync_result.get("errors"):
                    logger.warning(f"[SCHEDULER] Zen Flex sync completed with errors: {sync_result['errors']}")
                else:
                    logger.info(
                        f"[SCHEDULER] Zen Flex sync completed: "
                        f"{sync_result.get('created', 0)} created, {sync_result.get('updated', 0)} updated"
                    )

        except Exception as e:
            logger.error(f"[SCHEDULER] Zen Flex sync failed: {e}", exc_info=True)

    async def _run_ecowatt_sync(self) -> None:
        """Run EcoWatt sync job (unconditional)

        Called at specific times when RTE publishes new data:
        - Daily at 17h00
        - Friday at 12h15
        """
        logger.info("[SCHEDULER] Running scheduled EcoWatt sync...")

        try:
            from .models.database import async_session_maker
            from .services.sync import SyncService

            async with async_session_maker() as db:
                sync_service = SyncService(db)
                sync_result = await sync_service.sync_ecowatt()

                if sync_result.get("errors"):
                    logger.warning(f"[SCHEDULER] EcoWatt sync completed with errors: {sync_result['errors']}")
                else:
                    logger.info(
                        f"[SCHEDULER] EcoWatt sync completed: "
                        f"{sync_result.get('created', 0)} created, {sync_result.get('updated', 0)} updated"
                    )

        except Exception as e:
            logger.error(f"[SCHEDULER] EcoWatt sync failed: {e}")

    async def _run_ecowatt_sync_if_incomplete(self) -> None:
        """Run EcoWatt sync only if J+3 data is incomplete

        This is a fallback check that runs every hour to ensure we have
        complete data up to J+3 (current day + 3 future days).

        EcoWatt signals for J+3 are initialized as green by default,
        but real values are published:
        - At ~17h every day
        - At ~12h15 on Fridays
        """
        logger.debug("[SCHEDULER] Checking if EcoWatt J+3 data is complete...")

        try:
            from sqlalchemy import select

            from .models.database import async_session_maker
            from .models.ecowatt import EcoWatt
            from .services.sync import SyncService

            async with async_session_maker() as db:
                # Check if we have data for today through J+3
                # EcoWatt.periode est un DateTime sans fuseau : bornes UTC naïves (asyncpg refuse le mélange)
                today = datetime.now(UTC).replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
                dates_needed = [today + timedelta(days=i) for i in range(4)]  # J, J+1, J+2, J+3

                # Query existing data
                existing_result = await db.execute(
                    select(EcoWatt.periode).where(
                        EcoWatt.periode >= today,
                        EcoWatt.periode < today + timedelta(days=4)
                    )
                )
                existing_dates = {row[0].replace(tzinfo=None).date() for row in existing_result.all()}
                needed_dates = {d.date() for d in dates_needed}

                missing_dates = needed_dates - existing_dates

                if not missing_dates:
                    logger.debug("[SCHEDULER] EcoWatt data complete for J to J+3")
                    return

                # Missing data, sync from gateway
                logger.info(f"[SCHEDULER] EcoWatt missing data for: {sorted(missing_dates)}, syncing...")
                sync_service = SyncService(db)
                sync_result = await sync_service.sync_ecowatt()

                if sync_result.get("errors"):
                    logger.warning(f"[SCHEDULER] EcoWatt sync completed with errors: {sync_result['errors']}")
                else:
                    logger.info(
                        f"[SCHEDULER] EcoWatt sync completed: "
                        f"{sync_result.get('created', 0)} created, {sync_result.get('updated', 0)} updated"
                    )

        except Exception as e:
            logger.error(f"[SCHEDULER] EcoWatt fallback sync failed: {e}")


    async def _run_consumption_france_sync(self, min_interval: timedelta | None = None) -> None:
        """Run Consumption France sync job

        Syncs national consumption data from the gateway.
        Data is updated every 15 minutes by RTE.
        """
        logger.debug("[SCHEDULER] Running Consumption France sync...")

        try:
            from .models.database import async_session_maker
            from .services.sync import SyncService

            async with async_session_maker() as db:
                sync_service = SyncService(db)
                sync_result = await sync_service.sync_consumption_france(min_interval=min_interval)

                if sync_result.get("errors"):
                    logger.warning(f"[SCHEDULER] Consumption France sync completed with errors: {sync_result['errors']}")
                else:
                    logger.info(
                        f"[SCHEDULER] Consumption France sync completed: "
                        f"{sync_result.get('created', 0)} created, {sync_result.get('updated', 0)} updated"
                    )

        except Exception as e:
            logger.error(f"[SCHEDULER] Consumption France sync failed: {e}")

    async def _run_generation_forecast_sync(self, min_interval: timedelta | None = None) -> None:
        """Run Generation Forecast sync job

        Syncs renewable generation forecasts from the gateway.
        Data is updated less frequently than consumption data.
        """
        logger.debug("[SCHEDULER] Running Generation Forecast sync...")

        try:
            from .models.database import async_session_maker
            from .services.sync import SyncService

            async with async_session_maker() as db:
                sync_service = SyncService(db)
                sync_result = await sync_service.sync_generation_forecast(min_interval=min_interval)

                if sync_result.get("errors"):
                    logger.warning(f"[SCHEDULER] Generation Forecast sync completed with errors: {sync_result['errors']}")
                else:
                    logger.info(
                        f"[SCHEDULER] Generation Forecast sync completed: "
                        f"{sync_result.get('created', 0)} created, {sync_result.get('updated', 0)} updated"
                    )

        except Exception as e:
            logger.error(f"[SCHEDULER] Generation Forecast sync failed: {e}")


# Global scheduler instance
scheduler = SyncScheduler()

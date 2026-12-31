"""Calendriers Tempo, Zen Flex et EJP à la demande (issue #272)

Mode client : les jobs planifiés ne synchronisent un calendrier depuis la passerelle que si un
lecteur PLANIFIÉ s'en sert (export Home Assistant, MQTT, VictoriaMetrics, coûts d'un PDL en Tempo,
en Pointe Mobile, en Zen Flex ou en EJP, même inactif s'il est encore exporté vers Home Assistant). Les pages du client
(Tempo, Zen Flex, Simulateur, Conso) lisent la base locale par GET /tempo/days, /zen-flex/days
et /ejp/days : ces routes appellent refresh_for_read, qui rattrape le calendrier au plus une fois
par heure, en tâche de fond, et ne fait attendre la page que READ_REFRESH_WAIT secondes au plus (le
Simulateur calcule une seule fois sur la réponse).

Les options absentes d'une config valent true, comme dans les exporteurs : une config ancienne
garde ses calendriers.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import PDL, EnergyOffer, EnergyProvider, ExportConfig, ExportType
from ..models.client_mode import ConsumptionData, ContractData
from ..models.database import async_session_maker
from ..models.ejp_day import EjpDay
from ..models.tempo_day import TempoDay
from ..models.zen_flex_day import ZenFlexDay
from .edf_ejp import missing_ejp_days
from .edf_zen_flex import OFFER_START
from .custom_offers import is_custom_provider
from .exporters.ejp_rule import is_ejp
from .exporters.offer_rules import has_mobile_peak, offer_rule_of
from .exporters.tariff import effective_option, is_tempo, is_zen_flex_offer

logger = logging.getLogger(__name__)

CalendarKind = Literal["tempo", "zen_flex", "ejp"]

PARIS = ZoneInfo("Europe/Paris")
READ_REFRESH_MIN_INTERVAL = timedelta(hours=1)
# Attente maximale d'une route sur le rafraîchissement (passerelle lente ou en panne : base locale servie)
READ_REFRESH_WAIT = 5.0

# Dernière tentative de rafraîchissement à la lecture, par calendrier (échec compris)
_last_read_attempt: dict[str, datetime] = {}
# Rafraîchissements en cours : testé et rempli sans await entre les deux (une boucle, pas de verrou)
_in_flight: set[str] = set()
# Tâches de fond lancées par les routes : référence gardée jusqu'à leur fin (sinon ramassées en vol)
_background: set[asyncio.Task[None]] = set()
# Tâche de fond en cours par calendrier : les lectures simultanées attendent la même
_running: dict[str, asyncio.Task[None]] = {}


async def _enabled_exports(db: AsyncSession) -> list[tuple[ExportType, dict[str, Any]]]:
    rows = (await db.execute(
        select(ExportConfig.export_type, ExportConfig.config).where(ExportConfig.is_enabled.is_(True))
    )).all()
    return [(export_type, config or {}) for export_type, config in rows]


async def _mobile_peak_offers(db: AsyncSession) -> set[str]:
    """Offres choisies avec l'option Pointe Mobile : leurs jours de pointe sont estimés d'après Tempo (MED-311)"""
    rows = (await db.execute(
        select(EnergyOffer.id, EnergyOffer.offer_type, EnergyOffer.name, EnergyOffer.peak_day_price, EnergyProvider.name)
        .join(PDL, PDL.selected_offer_id == EnergyOffer.id)
        .outerjoin(EnergyProvider, EnergyProvider.id == EnergyOffer.provider_id)
        .where(EnergyOffer.peak_day_price > 0)
    )).all()
    return {
        offer_id
        for offer_id, offer_type, name, peak_day_price, provider_name in rows
        if has_mobile_peak(offer_rule_of(offer_type, name, provider_name), peak_day_price)
    }


async def _active_pdl_offers(db: AsyncSession) -> list[tuple[str | None, str | None, str | None]]:
    """(option effective, offer_type, nom de l'offre) de chaque PDL actif"""
    rows = (await db.execute(
        select(PDL.pricing_option, EnergyOffer.offer_type, EnergyOffer.name, EnergyOffer.provider_id)
        .outerjoin(EnergyOffer, EnergyOffer.id == PDL.selected_offer_id)
        .where(PDL.is_active.is_(True))
    )).all()
    return [
        (effective_option(option, offer_type, custom_offer=is_custom_provider(provider_id)), offer_type, name)
        for option, offer_type, name, provider_id in rows
    ]


async def _calendar_pdl_exported(db: AsyncSession, kind: CalendarKind) -> bool:
    """Un export activé lit-il un PDL en Tempo (en Zen Flex, en EJP), même inactif ? (MED-286)

    Exports Home Assistant seuls pour Tempo et Zen Flex : les autres lecteurs sont traités par tempo_needed et
    zen_flex_needed. Pour l'EJP, MQTT et VictoriaMetrics aussi : ils publient ses heures normales et de pointe.

    Sans couleur ni type de jour connu, l'export d'un tel PDL s'arrête : sans cette règle, un PDL inactif
    encore exporté resterait bloqué. Mêmes PDL que l'export planifié (ceux de la config, sinon ceux qui ont
    des relevés) et même tarif que l'exporteur (cf. _get_pdl_contract_info) : pour Tempo, l'option effective
    (tariff.effective_option) ou l'option Pointe Mobile ; pour l'EJP, l'option effective ; pour Zen Flex, l'offre
    choisie seule.
    """
    rows = (await db.execute(
        select(ExportConfig.export_type, ExportConfig.config, ExportConfig.usage_point_ids)
        .where(ExportConfig.is_enabled.is_(True))
    )).all()
    selections = [
        usage_point_ids
        for export_type, config, usage_point_ids in rows
        if (
            (config or {}).get("mqtt_enabled", True) or (config or {}).get("energy_enabled", True)
            if export_type == ExportType.HOME_ASSISTANT
            else kind == "ejp"
        )
    ]
    if not selections:
        return False
    pdls = (await db.execute(
        select(
            PDL.usage_point_id, PDL.pricing_option, EnergyOffer.offer_type, EnergyOffer.name,
            EnergyOffer.provider_id, ContractData.pricing_option, PDL.selected_offer_id
        )
        .outerjoin(EnergyOffer, EnergyOffer.id == PDL.selected_offer_id)
        .outerjoin(ContractData, ContractData.usage_point_id == PDL.usage_point_id)
        .where(PDL.has_consumption.is_not(False))
    )).all()
    mobile_peak = await _mobile_peak_offers(db) if kind == "tempo" else set()
    readers = set()
    for pdl, option, offer_type, offer_name, provider_id, contract_option, offer_id in pdls:
        effective = effective_option(option, offer_type, contract_option, custom_offer=is_custom_provider(provider_id))
        reads = {
            "tempo": offer_id in mobile_peak or is_tempo(effective),
            "zen_flex": is_zen_flex_offer(offer_type, offer_name),
            "ejp": is_ejp(effective),
        }
        if reads[kind]:
            readers.add(pdl)
    if not readers:
        return False
    if any(readers.intersection(selected) for selected in selections if selected):
        return True
    if all(selections):
        return False
    # Export de tous les PDL : ceux qui ont des relevés, cherchés pour les seuls PDL concernés
    found = await db.execute(
        select(ConsumptionData.id).where(ConsumptionData.usage_point_id.in_(readers)).limit(1)
    )
    return found.first() is not None


async def tempo_needed(db: AsyncSession) -> bool:
    """Un lecteur planifié lit-il le calendrier Tempo ?"""
    for export_type, config in await _enabled_exports(db):
        if export_type == ExportType.HOME_ASSISTANT:
            if config.get("mqtt_enabled", True) and (
                config.get("export_rte_tempo", True) or config.get("export_edf_tempo", True)
            ):
                return True
        elif export_type == ExportType.MQTT:
            return True
        elif export_type == ExportType.VICTORIAMETRICS and config.get("export_tempo", True):
            return True
    # Séries et coûts (Energy Dashboard, statistiques, carte Linky) : option effective Tempo, comme les exports
    if any(is_tempo(option) for option, _, _ in await _active_pdl_offers(db)):
        return True
    # Coûts d'une offre Pointe Mobile d'un PDL actif
    mobile_peak = await _mobile_peak_offers(db)
    if mobile_peak and (await db.execute(
        select(PDL.id).where(PDL.is_active.is_(True), PDL.selected_offer_id.in_(mobile_peak)).limit(1)
    )).first():
        return True
    return await _calendar_pdl_exported(db, "tempo")


async def zen_flex_needed(db: AsyncSession) -> bool:
    """Un lecteur planifié lit-il le calendrier Zen Flex ?"""
    for export_type, config in await _enabled_exports(db):
        if export_type == ExportType.HOME_ASSISTANT:
            if config.get("mqtt_enabled", True) and config.get("export_zen_flex", True):
                return True
        elif export_type == ExportType.MQTT:
            return True
    # Prix d'un PDL en Zen Flex : l'exporteur se fie à l'offre choisie, quelle que soit l'option
    if any(is_zen_flex_offer(offer_type, name) for _, offer_type, name in await _active_pdl_offers(db)):
        return True
    return await _calendar_pdl_exported(db, "zen_flex")


async def ejp_needed(db: AsyncSession) -> bool:
    """Un lecteur planifié lit-il le calendrier EJP ? Seuls les PDL en EJP s'en servent (répartition et coûts)"""
    if any(is_ejp(option) for option, _, _ in await _active_pdl_offers(db)):
        return True
    return await _calendar_pdl_exported(db, "ejp")


async def ejp_up_to_date(db: AsyncSession, today: date) -> bool:
    """Tous les jours de saison connus jusqu'à aujourd'hui (demain n'est jamais publié, cf. edf_ejp)"""
    return not missing_ejp_days(set((await db.execute(select(EjpDay.date))).scalars()), today)


async def _up_to_date(db: AsyncSession, kind: CalendarKind, today: date) -> bool:
    """Calendrier local à jour : demain connu, et pour Zen Flex l'historique complet (même test que le job)

    EJP : ejp_up_to_date.
    """
    if kind == "ejp":
        return await ejp_up_to_date(db, today)
    tomorrow = today + timedelta(days=1)
    if kind == "tempo":
        found = await db.execute(select(TempoDay.id).where(TempoDay.id == tomorrow.isoformat()))
        return found.scalar_one_or_none() is not None
    if (await db.execute(select(ZenFlexDay.id).where(ZenFlexDay.date == tomorrow))).scalar_one_or_none() is None:
        return False
    past_days = (await db.execute(
        select(func.count()).select_from(ZenFlexDay).where(ZenFlexDay.date.between(OFFER_START, today))
    )).scalar() or 0
    return past_days >= (today - OFFER_START).days + 1


async def refresh_on_read(kind: CalendarKind, now: datetime | None = None) -> bool:
    """Rattraper le calendrier depuis la passerelle si une page le lit et qu'il n'est pas à jour

    Au plus une tentative par heure et par calendrier (un échec compte), une seule à la fois.
    Rend True quand une synchro a été tentée.
    """
    now = now or datetime.now(UTC)
    last = _last_read_attempt.get(kind)
    if kind in _in_flight or (last is not None and now - last < READ_REFRESH_MIN_INTERVAL):
        return False
    _in_flight.add(kind)
    try:
        async with async_session_maker() as db:
            if await _up_to_date(db, kind, now.astimezone(PARIS).date()):
                return False
        _last_read_attempt[kind] = now
        logger.info(f"[CALENDAR] {kind} : calendrier pas à jour, rafraîchissement à la lecture depuis la passerelle")
        try:
            from .sync import SyncService

            async with async_session_maker() as db:
                service = SyncService(db)
                sync = {"tempo": service.sync_tempo, "zen_flex": service.sync_zen_flex, "ejp": service.sync_ejp}[kind]
                result = await sync()
            if result.get("errors"):
                logger.warning(f"[CALENDAR] {kind} : rafraîchissement à la lecture avec erreurs : {result['errors']}")
        except Exception as e:
            logger.warning(f"[CALENDAR] {kind} : rafraîchissement à la lecture en échec : {e}")
        return True
    finally:
        _in_flight.discard(kind)


async def _refresh_in_background(kind: CalendarKind, after: Callable[[], Awaitable[Any]] | None) -> None:
    try:
        if await refresh_on_read(kind) and after is not None:
            await after()
    except Exception as e:
        logger.warning(f"[CALENDAR] {kind} : rafraîchissement à la lecture en échec : {e}")


def schedule_refresh_on_read(
    kind: CalendarKind, after: Callable[[], Awaitable[Any]] | None = None
) -> asyncio.Task[None]:
    """Lancer refresh_on_read en tâche de fond, ou rendre celle déjà en cours pour ce calendrier

    after : appelé après une tentative (ex. vider le cache de réponses de la route).
    """
    running = _running.get(kind)
    if running is not None and not running.done():
        return running
    task = asyncio.create_task(_refresh_in_background(kind, after))
    _running[kind] = task
    _background.add(task)
    task.add_done_callback(_background.discard)
    return task


async def refresh_for_read(kind: CalendarKind, after: Callable[[], Awaitable[Any]] | None = None) -> None:
    """Rafraîchir avant de servir une page, sans l'attendre plus de READ_REFRESH_WAIT secondes

    Au délai, la synchro continue en fond (asyncio.wait n'annule pas) et la page reçoit la base locale.
    """
    await asyncio.wait({schedule_refresh_on_read(kind, after)}, timeout=READ_REFRESH_WAIT)

"""Sync Service for Client Mode

This service synchronizes data from MyElectricalData API to local PostgreSQL.
It runs every 30 minutes and fetches:
- Up to 2 years of detailed data (30-min intervals)
- Up to 3 years of daily data

Data is stored permanently in PostgreSQL for local analysis and export.
"""

import asyncio
import hashlib
import logging
import random
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import httpx
from sqlalchemy import Select, select, and_, delete, func, text, tuple_, union, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.myelectricaldata import (
    GatewayResponseError,
    RateLimitExceededError,
    UsagePointsUnreadableError,
    get_med_adapter,
)
from ..config import settings
from ..models import PDL, EnergyProvider, EnergyOffer
from ..models.ecowatt import EcoWatt
from ..models.tempo_day import TempoDay, TempoColor
from ..models.ejp_day import EjpDay
from ..models.zen_flex_day import ZenFlexDay, ZenFlexDayType
from .edf_ejp import missing_ejp_days
from .edf_zen_flex import OFFER_START, paris_today
from .consumption_france_cache import invalidate_consumption_france_cache
from .ecowatt_forecast_cache import invalidate_forecast_cache
from .custom_offers import CUSTOM_PROVIDER_ID, is_custom_provider
from .exporters import home_assistant
from .exporters.tariff import effective_option
from .upsert import (
    ENERGY_KEY,
    conflict_target,
    daily_index_target,
    dialect_insert,
    energy_update_set,
    index_exists,
    is_sqlite,
)
from ..models.client_mode import (
    AddressData,
    ConfirmedEmptyDay,
    ConsumptionData,
    ContractData,
    DataGranularity,
    MaxPowerData,
    ProductionData,
    SyncStatus,
    SyncStatusType,
)
from ..adapters.enedis_format import address_v5_to_2026, contract_v5_to_2026, extract_points
from ..services.enedis_contract import merge_offpeak_hours, parse_address, parse_contract
from ..services.local_data import (
    EMPTY_DAY_RETRY,
    LocalDataService,
    _missing_ranges,
    _unwrap,
    confirmed_empty_days_query,
    parse_max_power_points,
)

logger = logging.getLogger(__name__)

# Maximum history to fetch
MAX_DETAILED_DAYS = 730  # 2 years
MAX_DAILY_DAYS = 1095  # 3 years

# Contrat et adresse changent rarement : un rafraîchissement par jour suffit
METADATA_REFRESH_HOURS = 24
# Types de données du bilan de sync_pdl, dans l'ordre des appels
# Refus locaux qui ne visent qu'une part du quota horaire de la passerelle (MED-131, MED-190) : budget des courbes
# historiques, budget de l'historique. La mesure est différée à l'heure suivante, le reste du PDL continue ; seuls
# le plafond horaire, le 429 d'Enedis et le quota par compte suspendent le PDL
DEFERRED_REASONS = frozenset({"load_curve_budget", "history_budget"})
# Refus brefs de la passerelle (MED-229, #277) : file du 5/s saturée (queue_full, MED-176) ou trop d'appels en vol
# pour le compte (user_inflight, MED-174), avec une reprise annoncée à quelques secondes. Sur le contrat ou l'adresse
# (métadonnées rafraîchies toutes les 24 h), ils diffèrent la seule métadonnée au lieu de suspendre tout le PDL
SHORT_REFUSAL_REASONS = frozenset({"queue_full", "user_inflight"})
# Au-delà de cette distance de reprise, un refus sans raison brève reste un quota qui suspend le PDL
SHORT_REFUSAL_MAX_WAIT = timedelta(seconds=60)
# Réessai unique d'une mesure après un refus bref (MED-232) : gigue ajoutée à l'attente annoncée. La passerelle étale
# déjà ses retry_at sur 30 s (ENEDIS_QUEUE_RETRY_JITTER), la gigue du client reste petite
SHORT_REFUSAL_RETRY_JITTER_SECONDS = 2.0

RESULT_KEYS = (
    "contract", "address", "consumption_daily", "consumption_detail", "max_power", "production_daily",
    "production_detail",
)
# Enedis peut publier ou corriger J-1 et J-2 avec retard : on les redemande toutes les 6 h
DAILY_REFRESH_WINDOW_DAYS = 2
DAILY_REFRESH_INTERVAL = timedelta(hours=6)

# MED-228 : à 6 h (Paris, 05Z) ~290 PDL démarraient ensemble leur synchro du jour, ~1240 appels de mesure
# récents pour un plafond Enedis de 1000/h partagé par toute la passerelle (14/12 : 540 refus distincts). Les passages
# planifiés du matin ne synchronisent chaque PDL qu'à partir de son créneau, stable et tiré de son identifiant,
# parmi 6 créneaux de 30 min de 6 h à 8 h 30 (heure du conteneur, comme le cron) : la demande se répartit sur
# trois heures. Démarrage, journée et passage manuel restent complets.
MORNING_SPREAD_START = time(6, 0)
MORNING_SPREAD_END = time(10, 0)  # fin exclue : après le dernier passage du matin (9 h 30 + gigue)
MORNING_SPREAD_SLOTS = 6
MORNING_SPREAD_STEP = timedelta(minutes=30)


def morning_slot(usage_point_id: str) -> int:
    """Créneau du matin d'un PDL (0 = 6 h, 5 = 8 h 30), stable d'un lancement à l'autre."""
    digest = hashlib.sha256(usage_point_id.encode()).digest()
    return int.from_bytes(digest[:8], "big") % MORNING_SPREAD_SLOTS


def _morning_slot_start(usage_point_id: str) -> time:
    start = datetime.combine(date.min, MORNING_SPREAD_START) + MORNING_SPREAD_STEP * morning_slot(usage_point_id)
    return start.time()


def morning_due(usage_point_id: str, local_now: datetime) -> bool:
    """Un passage du matin à `local_now` (heure du conteneur) doit-il synchroniser ce PDL ?

    Hors de la plage du matin, toujours. Dedans, à partir de son créneau : un passage retardé par la gigue
    (jusqu'à 10 min) garde le créneau de son heure prévue.
    """
    current = local_now.time()
    if not MORNING_SPREAD_START <= current < MORNING_SPREAD_END:
        return True
    return current >= _morning_slot_start(usage_point_id)


# Courbe de charge non souscrite chez Enedis pour une période (ADAM-ERR0191) : par exemple la
# production d'un contrat en revente totale, où Enedis ne collecte que l'index quotidien. Les
# semaines antérieures ne sont plus redemandées pendant NO_SERVICE_RETRY (quota de la passerelle).
NO_SERVICE_CODE = "ADAM-ERR0191"
NO_SERVICE_MARKER = "Courbe de charge non souscrite chez Enedis avant le "
NO_SERVICE_RETRY = timedelta(days=7)

# Trou Enedis (issue #253) : une plage quotidienne ancienne que la passerelle rend en succès sans point ni
# erreur est mémorisée jour par jour (confirmed_empty_days) et n'est revérifiée qu'après EMPTY_DAY_RETRY.
# Les jours plus récents que J-EMPTY_DAY_MIN_AGE ne le sont jamais : Enedis peut encore les publier, et
# date.today() suit le fuseau du client (souvent UTC) quand la passerelle compte J-2 à Paris.
# EMPTY_DAY_RETRY et la requête des marqueurs vivent dans local_data (lus aussi par l'affichage, MED-202).
EMPTY_DAY_MIN_AGE = 3


def parse_energy_points(
    points: list[dict[str, Any]],
    usage_point_id: str,
    granularity: DataGranularity,
) -> list[dict[str, Any]]:
    """Lignes `ConsumptionData` / `ProductionData` tirées de points Data Connect 2026 ({v, d, p?}).

    Seul parseur des relevés : la synchro et `/detail/batch` (MED-192) écrivent ainsi la même clé
    (PDL, jour, granularité, début d'intervalle), donc un upsert, jamais deux lignes pour un créneau.
    Un point sans date ou sans valeur lisible est ignoré.
    """
    records = []
    for reading in points:
        date_str = reading.get("d", "")
        value = reading.get("v")

        if not date_str or value is None:
            continue

        try:
            if "T" in date_str or " " in date_str:
                if "T" in date_str:
                    dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
                else:
                    dt = datetime.strptime(date_str, "%Y-%m-%d %H:%M:%S")

                record_date = dt.date()
                interval_start = dt.strftime("%H:%M") if granularity == DataGranularity.DETAILED else None
            else:
                record_date = date.fromisoformat(date_str)
                interval_start = None
        except ValueError as e:
            logger.warning(f"[SYNC] Failed to parse date '{date_str}': {e}")
            continue

        try:
            value_int = int(float(value))
        except (TypeError, ValueError):
            logger.warning(f"[SYNC] Failed to parse value '{value}' for date '{date_str}'")
            continue

        records.append({
            "usage_point_id": usage_point_id,
            "date": record_date,
            "granularity": granularity,
            "interval_start": interval_start,
            "value": value_int,
            "source": "myelectricaldata",
            "raw_data": reading,
        })

    return records


def _dedupe_energy_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Une ligne par clé naturelle, la dernière gagne.

    L'API peut renvoyer des doublons (passage à l'heure d'hiver : 01:30 existe deux fois ce jour-là) et
    PostgreSQL refuse un ON CONFLICT DO UPDATE si le même lot contient deux lignes en conflit.
    """
    seen: dict[tuple, int] = {}
    for idx, record in enumerate(records):
        seen[(record["usage_point_id"], record["date"], record["granularity"], record.get("interval_start"))] = idx
    if len(seen) < len(records):
        logger.debug(f"[SYNC] Dédupliqué {len(records) - len(seen)} enregistrements en double dans le batch")
        records = [records[i] for i in sorted(seen.values())]
    return records


async def _daily_upsert_mode(db: AsyncSession) -> bool | str:
    """Cible d'unicité des lignes quotidiennes : voir `_daily_upsert_effective`."""
    global _daily_upsert_effective
    if _daily_upsert_effective is None:
        if is_sqlite(db):
            # SQLite : index partiel des lignes quotidiennes, à la place de NULLS NOT DISTINCT
            _daily_upsert_effective = await index_exists(db, "uq_consumption_data_daily")
        else:
            result = await db.execute(
                text("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'uq_consumption_data'")
            )
            definition = result.scalar() or ""
            if "NULLS NOT DISTINCT" in definition:
                _daily_upsert_effective = True
            elif await index_exists(db, "uq_consumption_data_daily"):
                _daily_upsert_effective = "index"
            else:
                _daily_upsert_effective = False
        if not _daily_upsert_effective:
            logger.warning(
                "[SYNC] Lignes quotidiennes sans contrainte d'unicité (PostgreSQL < 15 non migré, ou index "
                "SQLite absent) : remplacement sous verrou, pas de rafraîchissement forcé de J-2/J-1"
            )
    return _daily_upsert_effective


async def _replace_daily_records(
    db: AsyncSession,
    records: list[dict[str, Any]],
    model_class: type[ConsumptionData | ProductionData],
) -> None:
    """Remplacer les lignes quotidiennes de `records` quand aucune contrainte ne les rend uniques (MED-103).

    PostgreSQL < 15 sans la migration b8d1f3a5c7e9 : la contrainte uq_<table> laisse deux NULL
    distincts, ON CONFLICT n'y joue jamais et chaque synchro ajoutait une copie de chaque jour
    (issue #201). Supprimer puis insérer, sous un verrou transactionnel par table, garde une
    seule ligne par jour, même entre deux synchros simultanées, et efface au passage les copies
    déjà stockées pour ces jours. Le verrou tombe au commit de `upsert_energy_records`.
    """
    table = model_class.__tablename__
    if not is_sqlite(db):
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": DAILY_REPLACE_LOCK.format(table=table)}
        )
    keys = sorted({(r["usage_point_id"], r["date"], r["granularity"]) for r in records})
    await db.execute(
        delete(model_class).where(
            model_class.interval_start.is_(None),
            tuple_(model_class.usage_point_id, model_class.date, model_class.granularity).in_(keys),
        )
    )
    now = datetime.now(UTC)
    await db.execute(dialect_insert(db, model_class).values([{**r, "updated_at": now} for r in records]))


# Lignes par INSERT : 8 paramètres chacune, pour environ 32 766 au plus par requête (SQLite, asyncpg).
# /detail lit sa plage d'un bloc, 90 jours de courbe font déjà 4 320 lignes (MED-325).
UPSERT_MAX_ROWS = 1000


async def upsert_energy_records(
    db: AsyncSession,
    records: list[dict[str, Any]],
    model_class: type[ConsumptionData | ProductionData],
) -> int:
    """Upsert de relevés consommation/production, quotidien ou détaillé, commit compris.

    Même logique que la synchro : PostgreSQL 15+ vise la contrainte uq_<table> (NULLS NOT DISTINCT) ;
    l'index partiel uq_<table>_daily (SQLite, PostgreSQL < 15 migré) ne couvre que les lignes
    quotidiennes (interval_start NULL) : quotidiennes et détaillées passent alors dans deux requêtes.
    Sans aucune cible pour les quotidiennes, ON CONFLICT ne joue jamais : remplacement sous verrou.
    """
    if not records:
        return 0

    records = _dedupe_energy_records(records)

    mode = await _daily_upsert_mode(db)
    daily = [record for record in records if record.get("interval_start") is None]
    detailed = [record for record in records if record.get("interval_start") is not None]
    if not mode:
        if daily:
            await _replace_daily_records(db, daily, model_class)
        batches = [(detailed, False)] if detailed else []
    elif is_sqlite(db) or mode == "index":
        batches = [(batch, batch is daily) for batch in (daily, detailed) if batch]
    else:
        batches = [(records, False)]

    constraint = f"uq_{model_class.__tablename__}"
    now = datetime.now(UTC)
    for batch, is_daily in batches:
        target = daily_index_target(ENERGY_KEY) if is_daily else conflict_target(db, constraint, ENERGY_KEY)
        for start in range(0, len(batch), UPSERT_MAX_ROWS):
            stmt = dialect_insert(db, model_class).values(batch[start : start + UPSERT_MAX_ROWS])
            # On conflict, update value and raw_data; updated_at only moves with the value (MED-233)
            await db.execute(
                stmt.on_conflict_do_update(**target, set_=energy_update_set(model_class, stmt, now))
            )

    # Un seul commit pour tous les lots : une plage est écrite en entier ou pas du tout
    await db.commit()
    return len(records)


async def upsert_energy(
    db: AsyncSession,
    model_class: type[ConsumptionData | ProductionData],
    points: list[dict[str, Any]],
    usage_point_id: str,
    granularity: DataGranularity,
) -> int:
    """Upsert des points lus hors synchro (quotidien ou courbe), commit compris (MED-192, #302).

    `SyncStatus` n'est pas touché : la synchro reste la source principale. Renvoie le nombre de lignes écrites.
    """
    records = parse_energy_points(points, usage_point_id, granularity)
    if not records:
        return 0
    return await upsert_energy_records(db, records, model_class)


def _parse_iso_date(value: Any) -> date | None:
    """Date ISO de la passerelle ("2026-01-10" ou "2026-01-10T00:00:00+01:00"), None si illisible"""
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or len(value) < 10:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _normalize_utc(ts: datetime | None) -> datetime | None:
    if ts is None:
        return None
    if ts.tzinfo is None:
        return ts.replace(tzinfo=UTC)
    return ts.astimezone(UTC)


def _is_no_service(response: Any) -> bool:
    """Réponse de la passerelle « aucun service souscrit ACCES à la donnée » (ADAM-ERR0191)"""
    return isinstance(response, dict) and NO_SERVICE_CODE in str(response.get("error") or "")


def _no_service_before(sync_status: Any, now: datetime) -> date | None:
    """Date avant laquelle la courbe de charge n'est pas souscrite, mémorisée depuis moins de NO_SERVICE_RETRY"""
    message = sync_status.error_message or ""
    if not message.startswith(NO_SERVICE_MARKER):
        return None
    seen = _normalize_utc(sync_status.last_error_at)
    if seen is None or now - seen >= NO_SERVICE_RETRY:
        return None
    return _parse_iso_date(message[len(NO_SERVICE_MARKER):])


def _confirmed_empty(response: Any) -> bool:
    """Succès de la passerelle, sans erreur et sans aucun point : la plage demandée n'a pas de mesure.

    Jamais vrai pour une réponse partielle (un point suffit, la passerelle tait alors ses erreurs d'appel),
    un échec, ni un succès qui porte une erreur (PARTIAL_DATA, refus après des mesures en cache).
    """
    return (
        isinstance(response, dict)
        and response.get("success") is True
        and response.get("data") is not None
        and not response.get("error")
        and not extract_points(_unwrap(response))
    )


def _next_midnight_utc() -> datetime:
    """Retourne la date et l'heure du prochain minuit UTC (remise à zéro des quotas journaliers Enedis)."""
    now = datetime.now(UTC)
    return datetime.combine(now.date() + timedelta(days=1), time.min, tzinfo=UTC)


def _error_text(error: BaseException) -> str:
    """Message lisible d'une erreur ; son type quand str() est vide (httpx.ReadTimeout(""), MED-153)."""
    return str(error) or type(error).__name__


# Seul get_current_user (middleware/auth.py) de la passerelle répond 401 : jeton absent ou identifiants refusés.
# Les refus Enedis relayés (ENEDIS_ACCESS_DENIED, ENEDIS_ERROR, ADAM-ERR0191) arrivent dans un 200 (MED-200)
GATEWAY_AUTH_REFUSED_MESSAGE = (
    "Passerelle MyElectricalData : identifiants refusés (HTTP 401), vérifier MED_CLIENT_ID et MED_CLIENT_SECRET ; "
    "synchro arrêtée pour ce passage"
)
# Hors sync_all, EcoWatt est le seul job planifié du client à appeler une route authentifiée de la passerelle
# (Tempo, Zen Flex, offres, consommation France et prévision de production visent des routes publiques,
# sondé et relu pour MED-209). Un passage = un appel : rien à arrêter, seul le message change.
ECOWATT_GATEWAY_AUTH_REFUSED_MESSAGE = (
    "EcoWatt non mis à jour : passerelle MyElectricalData, identifiants refusés (HTTP 401), "
    "vérifier MED_CLIENT_ID et MED_CLIENT_SECRET"
)


def _is_short_refusal(error: RateLimitExceededError) -> bool:
    """Refus bref de la passerelle (MED-229) : raison queue_full ou user_inflight, ou, sans raison, reprise à moins
    d'une minute.

    Le quota par compte (RATE_LIMIT_EXCEEDED, sans retry_at : minuit UTC), le plafond horaire et le 429 d'Enedis
    restent des quotas qui suspendent le PDL, même reçus juste avant leur échéance (hourly_limit à hh:59:30) :
    une raison explicite l'emporte sur la distance de reprise, qui ne départage que les refus sans raison. Une
    reprise estimée par le client (ENEDIS_RATE_LIMITED d'avant MED-131 : heure pleine) n'est pas annoncée : ce
    quota horaire reste un quota, même reçu dans la dernière minute de l'heure (MED-232, revue Codex).
    """
    if error.reason in SHORT_REFUSAL_REASONS:
        return True
    if error.reason is not None or error.retry_at_estimated:
        return False
    return error.retry_at is not None and error.retry_at - datetime.now(UTC) <= SHORT_REFUSAL_MAX_WAIT


def _short_refusal_retry_enabled() -> bool:
    """Interrupteur du réessai unique après un refus bref (MED-232, setting SYNC_SHORT_REFUSAL_RETRY)."""
    return bool(settings.SYNC_SHORT_REFUSAL_RETRY)


async def _short_refusal_sleep(seconds: float) -> None:
    """Attente avant le réessai unique (remplacée dans les tests)."""
    await asyncio.sleep(seconds)


def _short_refusal_retry_delay(error: RateLimitExceededError) -> float | None:
    """Attente avant le réessai unique d'une mesure, ou None si le refus n'y donne pas droit (MED-232).

    Seul un refus bref (_is_short_refusal) dont la reprise est annoncée à moins de SHORT_REFUSAL_MAX_WAIT est réessayé :
    queue_full et user_inflight sont brefs quelle que soit leur distance, une file longue peut annoncer plus d'une
    minute. Les quotas (plafond horaire, 429 Enedis, quota par compte) et les budgets différés ne le sont jamais.
    """
    if error.retry_at is None or not _is_short_refusal(error):
        return None
    wait = (error.retry_at - datetime.now(UTC)).total_seconds()
    if wait > SHORT_REFUSAL_MAX_WAIT.total_seconds():
        return None
    return max(wait, 0.0) + random.uniform(0, SHORT_REFUSAL_RETRY_JITTER_SECONDS)


def _is_gateway_auth_refused(error: BaseException) -> bool:
    """La passerelle refuse les identifiants du client (HTTP 401), directement ou en cause chaînée (corps
    `{"error": …}` converti en ValueError par l'adaptateur) : tous les appels suivants le seraient aussi (MED-200).
    """
    current: BaseException | None = error
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        if isinstance(current, httpx.HTTPStatusError) and current.response.status_code == 401:
            return True
        seen.add(id(current))
        current = current.__cause__
    return False


def _is_gateway_unavailable(error: BaseException) -> bool:
    """Passerelle indisponible (5xx, erreur réseau ou timeout, page de proxy en 200) : les chunks suivants
    échoueraient pareil, on s'arrête et le passage suivant du planificateur reprend (MED-153).
    Un refus d'identifiants (401, MED-200) arrête aussi les chunks.

    Une erreur métier (ValueError de parsing, ADAM-ERR0191 en 200, PARTIAL_DATA) n'en est pas une.
    """
    if _is_gateway_auth_refused(error):
        return True
    cause = error.__cause__
    if isinstance(cause, httpx.HTTPStatusError):
        # L'adaptateur transforme un corps d'erreur JSON en ValueError chaînée à l'erreur HTTP d'origine
        error = cause
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code >= 500
    return isinstance(error, (httpx.TransportError, GatewayResponseError))


# Quota de la passerelle : compté par compte et remis à zéro à minuit UTC. Gardé en mémoire
# (un redémarrage coûte au plus un appel refusé) ; lu par sync_all, le point d'entrée du planificateur
_quota_blocked_until: datetime | None = None


def _quota_blocked() -> bool:
    return _quota_blocked_until is not None and datetime.now(UTC) < _quota_blocked_until


def _block_until(retry_at: datetime | None) -> None:
    """Suspend la synchro jusqu'à `retry_at` (quota Enedis horaire de la passerelle, MED-131), sinon jusqu'à
    minuit UTC (quota journalier par compte, sans heure de reprise)."""
    global _quota_blocked_until
    _quota_blocked_until = retry_at or _next_midnight_utc()


def _quota_resume_label() -> str:
    """« minuit UTC » pour le quota journalier par compte, sinon l'heure de reprise annoncée (MED-131)."""
    if _quota_blocked_until is None or _quota_blocked_until == _next_midnight_utc():
        return "minuit UTC"
    return _quota_blocked_until.isoformat()


def _block_until_midnight_utc() -> None:
    _block_until(None)


def _retry_at_from(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


# Liste des PDL du compte (MED-171) : sync_all la relisait à chaque passage (988 /pdl en 4 min lors d'une
# rafale). Le planificateur la réutilise tant qu'elle a moins d'une heure ; une lecture fraîche (passage
# manuel, liste demandée par l'utilisateur) la remplace. Seule une liste lue avec succès est gardée.
PDL_LIST_MAX_AGE = timedelta(hours=1)
_pdl_list_cache: tuple[datetime, dict[str, Any]] | None = None


def invalidate_pdl_list_cache() -> None:
    """Oublie la liste mémorisée : la prochaine synchro relit la passerelle (changement de compte, de PDL)."""
    global _pdl_list_cache
    _pdl_list_cache = None


def _remember_pdl_list(response: dict[str, Any]) -> None:
    """Mémorise une liste non vide. Une liste vide est valide (compte sans PDL, la passerelle l'a dit), mais
    on la relit à chaque passage : défense en profondeur, une réponse illisible lève désormais
    UsagePointsUnreadableError (MED-215) et n'arrive jamais ici, mais une liste vide gardée une heure
    ferait passer un incident pour « plus aucun PDL » au volet des PDL partagés (MED-171)."""
    global _pdl_list_cache
    _pdl_list_cache = (datetime.now(UTC), response) if response.get("usage_points") else None


def _cached_pdl_list(max_age: timedelta | None) -> dict[str, Any] | None:
    """Liste mémorisée si elle a moins de `max_age`, sinon None (None = toujours relire)."""
    if max_age is None or _pdl_list_cache is None:
        return None
    fetched_at, response = _pdl_list_cache
    return response if datetime.now(UTC) - fetched_at < max_age else None


def listed_pdl(usage_point_id: str) -> dict[str, Any] | None:
    """PDL tel que donné par la dernière liste lue à la passerelle, quel que soit son âge

    None s'il n'y est pas : client redémarré sans liste depuis, ou PDL partagé (relu à chaque passage).
    """
    listed = _pdl_list_cache[1].get("usage_points", []) if _pdl_list_cache else []
    return next((item for item in listed if item.get("usage_point_id") == usage_point_id), None)


def restore_gateway_option(pdl: PDL) -> None:
    """Offre retirée d'un PDL (mode client) : l'option redevient celle de la passerelle, sans attendre la synchro

    La synchro garde le type de l'offre choisie dans l'option (issue #294) : elle resterait sinon exportée après le
    retrait. PDL absent de la dernière liste : option inchangée, la synchro suivante corrige.
    """
    remote = listed_pdl(pdl.usage_point_id)
    if remote is not None:
        pdl.pricing_option = remote.get("pricing_option")


def option_after_base_offer(pdl: PDL, previous_offer_type: str | None, offer_type: str) -> str | None:
    """Option d'un PDL dont on vient de choisir une offre à prix unique du catalogue (mode client, issue #294)

    Le choix ne retire pas la ventilation HC/HP ou Tempo de la passerelle (cf. effective_option) : l'option est
    reprise de la dernière liste lue. PDL absent de cette liste (cf. listed_pdl) : l'option du PDL, sauf si elle
    vient de l'offre précédente. La synchro suivante corrige.
    """
    remote = listed_pdl(pdl.usage_point_id)
    if remote is not None:
        gateway_option = remote.get("pricing_option")
    else:
        gateway_option = None if pdl.pricing_option == previous_offer_type else pdl.pricing_option
    return effective_option(gateway_option, offer_type)


# Verrous globaux pour éviter les syncs concurrentes
_energy_sync_lock = asyncio.Lock()

# Unicité des lignes quotidiennes (interval_start NULL), lue une fois par process :
# True = contrainte NULLS NOT DISTINCT (PostgreSQL 15+, migration c3d4e5f6g7h8) ou index partiel SQLite,
# "index" = index partiel uq_<table>_daily sous PostgreSQL < 15 (migration b8d1f3a5c7e9, MED-103),
# False = aucune (PostgreSQL < 15 non migré) : remplacement sous verrou, None = pas encore lu
_daily_upsert_effective: bool | str | None = None

# Verrou transactionnel PostgreSQL des remplacements quotidiens sans cible d'unicité (MED-103)
DAILY_REPLACE_LOCK = "myelectricaldata:daily-replace:{table}"


def _strip_nul(obj: Any) -> Any:
    """Retire \x00 (et surrogates isolés) : PostgreSQL les refuse dans JSON/TEXT."""
    if isinstance(obj, str):
        return obj.replace("\x00", "").encode("utf-8", "ignore").decode("utf-8")
    if isinstance(obj, dict):
        return {_strip_nul(k): _strip_nul(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_strip_nul(v) for v in obj]
    return obj


async def get_activation_date(db: AsyncSession, usage_point_id: str, data_type: str) -> date | None:
    """Date de mise en service (consommation ou production) : Enedis n'a aucune donnée avant (#188).

    Lue dans le contrat déjà synchronisé (synthese_contrat), sinon dans le PDL pour la consommation.
    Sert à la synchro et aux lectures de l'interface (routers/enedis_client.py).
    """
    result = await db.execute(select(ContractData.raw_data).where(ContractData.usage_point_id == usage_point_id))
    raw = result.scalar_one_or_none()
    if isinstance(raw, dict):
        key = "production_activation_date" if data_type == "production" else "activation_date"
        activation = _parse_iso_date(parse_contract(raw).get(key))
        if activation is not None:
            return activation
    if data_type == "production":
        return None
    result = await db.execute(select(PDL.activation_date).where(PDL.usage_point_id == usage_point_id))
    return _parse_iso_date(result.scalar_one_or_none())


class SharedPdlNotFoundError(LookupError):
    """Le PDL n'est (plus) partagé avec le compte admin à la passerelle."""


class SharedPdlAlreadyOwnedError(ValueError):
    """Le PDL est déjà un PDL du compte : il ne doit jamais devenir purgeable."""


class PdlRemovedError(RuntimeError):
    """Le PDL partagé a été retiré (et purgé) pendant son passage : plus rien à lire ni à écrire (MED-330)."""


PDL_REMOVED_RESULT = "skipped (PDL retiré)"


def _recent_first_chunks(ranges: list[tuple[date, date]], chunk_days: int) -> list[tuple[date, date]]:
    """Blocs [début, fin[ d'au plus `chunk_days` jours, du plus récent au plus ancien (MED-190).

    Chaque plage est découpée À REBOURS depuis sa fin : le premier bloc finit au jour le plus récent et fait la
    taille pleine, donc un seul appel couvre J-3 à J-1, et le suivant est entièrement historique. Découpée en
    avant puis inversée, une plage laisserait un premier bloc de quelques jours et un deuxième encore récent,
    qui ferait passer une année d'historique sur la réserve des jours récents de la passerelle.
    """
    chunks: list[tuple[date, date]] = []
    for range_start, range_end in sorted(ranges, reverse=True):
        current_end = range_end
        while current_end > range_start:
            current_start = max(current_end - timedelta(days=chunk_days), range_start)
            chunks.append((current_start, current_end))
            current_end = current_start
    return chunks


def _is_deferred_history(error: RateLimitExceededError, chunk_end: date, today: date) -> bool:
    """Refus de budget (MED-131, MED-190) sur un bloc entièrement historique (MED-243, #249).

    Même classe que la passerelle : fin exclue <= aujourd'hui - ENEDIS_RECENT_DAYS. Les blocs partent du plus récent
    et la boucle s'arrête au premier refus : tout ce qui est plus récent que ce bloc est déjà en base ou a été
    demandé sans refus. Une réponse vide sur ces jours (J-1 pas encore publié) n'est pas une erreur, avec ou sans
    refus ensuite : le statut dit si la synchro a échoué, oldest/newest_data_date disent ce qui est en base. Un bloc
    qui touche les jours récents (courbe refusée aux heures de pointe, MED-228) reste un échec.
    """
    return error.reason in DEFERRED_REASONS and chunk_end <= today - timedelta(days=settings.ENEDIS_RECENT_DAYS)


def _deferred_history_message(error: RateLimitExceededError, chunk_start: date, chunk_end: date) -> str:
    """Message du statut pour un historique reporté : plage inclusive, heure annoncée par la passerelle.

    Rien ne relance la synchro à retry_at (pas de _block_until pour un refus différé) : l'historique est retenté
    aux passages planifiés suivants, refusé à nouveau tant que le budget n'est pas rouvert.
    """
    resume = error.retry_at or _next_midnight_utc()
    last_day = chunk_end - timedelta(days=1)
    span = chunk_start.isoformat() if last_day <= chunk_start else f"{chunk_start.isoformat()} au {last_day.isoformat()}"
    return (
        f"Historique différé (budget de la passerelle) : {span}, "
        f"reprise aux prochaines synchros (budget annoncé libre à {resume.isoformat()})"
    )


class SyncService:
    """Service to sync data from MyElectricalData API to the local database (PostgreSQL or SQLite)"""

    # Heure locale du passage planifié du matin en cours (MED-228), None hors de ce passage
    _morning_now: datetime | None = None
    # Réessais après refus bref du passage en cours (MED-232) : None hors passage, liste vide = budget intact
    _short_retry_pass: list[dict[str, Any]] | None = None
    # PDL.id du PDL partagé en cours de synchro (MED-330) : None = aucune garde (PDL du compte, avec ou sans ligne)
    _shared_pdl_id: str | None = None
    # PDL partagés au lancement du passage : absents de la base à leur tour, ils ont été retirés entre-temps.
    # Un PDL du compte peut, lui, n'avoir aucune ligne locale et reste synchronisé (#234)
    expected_shared: frozenset[str] = frozenset()

    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.adapter = get_med_adapter()

    async def _lock_shared_pdl(self) -> None:
        """Verrouille le PDL partagé en cours jusqu'au commit, avant toute écriture à son numéro (MED-330).

        Même verrou que `purge_pdl`, qui le prend aussi en premier : la purge attend et efface ce qui est écrit, ou elle
        est passée et PdlRemovedError arrête le passage. À prendre APRÈS la réponse de la passerelle, jamais tenu
        pendant un appel (SQLite n'a qu'un écrivain, MED-194), et AVANT de modifier un objet de la session : écrire
        `sync_status` avant le PDL serait l'ordre inverse de la purge, donc un interblocage.
        """
        if self._shared_pdl_id is None:
            return
        with self.db.no_autoflush:
            touched = await self.db.execute(
                update(PDL)
                .where(PDL.id == self._shared_pdl_id)
                .values(updated_at=PDL.updated_at)
                .returning(PDL.id)
                .execution_options(synchronize_session=False)
            )
        if touched.scalar_one_or_none() is None:
            await self.db.rollback()
            raise PdlRemovedError("PDL partagé retiré pendant sa synchro")

    async def _check_shared_pdl(self) -> None:
        """Lève PdlRemovedError si le PDL partagé en cours a été retiré ; sans verrou, avant un appel (MED-330).

        Par id : un PDL retiré puis choisi de nouveau est une autre ligne, dont la synchro est déjà relancée.
        """
        if self._shared_pdl_id is None:
            return
        found = await self.db.scalar(select(PDL.id).where(PDL.id == self._shared_pdl_id))
        # commit et non rollback : ferme la lecture avant l'appel sans expirer les objets du passage
        await self.db.commit()
        if found is None:
            raise PdlRemovedError("PDL partagé retiré pendant sa synchro")

    async def _raise_if_removed(self) -> None:
        """Après une erreur : PdlRemovedError si elle vient du retrait du PDL partagé (refus, ligne disparue)."""
        if self._shared_pdl_id is not None:
            await self.db.rollback()
            await self._check_shared_pdl()

    async def _apply_remote_fields(self, pdl: PDL, remote: dict[str, Any]) -> None:
        """Recopie sur un PDL local les champs servis par la passerelle (PDL du compte ou partagé)."""
        pdl.name = remote.get("name", pdl.name)
        pdl.subscribed_power = remote.get("subscribed_power")
        # L'offre choisie dans le client fixe l'option, même règle que les exports (issue #294)
        offer = await self.db.get(EnergyOffer, pdl.selected_offer_id) if pdl.selected_offer_id else None
        pdl.pricing_option = effective_option(
            remote.get("pricing_option"),
            offer.offer_type if offer else None,
            custom_offer=offer is not None and is_custom_provider(offer.provider_id),
        )
        pdl.has_consumption = remote.get("has_consumption", True)
        pdl.has_production = remote.get("has_production", False)
        pdl.is_active = remote.get("is_active", True)
        activation_date = _parse_iso_date(remote.get("activation_date"))
        if activation_date is not None:
            pdl.activation_date = activation_date
        # Parse offpeak_hours (en conservant les jours HC complets saisis localement)
        offpeak = remote.get("offpeak_hours")
        if isinstance(offpeak, (list, dict)):
            pdl.offpeak_hours = merge_offpeak_hours(pdl.offpeak_hours, offpeak)

    async def sync_pdl_list(self, user_id: str) -> list[dict[str, Any]]:
        """Sync PDL list from remote API to local database

        This creates PDL records in the local database for each PDL
        returned by the remote API.

        Args:
            user_id: The local user ID to associate PDLs with

        Returns:
            List of synced PDL dicts
        """
        logger.info("[SYNC] Syncing PDL list from remote API...")

        try:
            # Get all usage points from API
            usage_points_response = await self.adapter.get_usage_points()
            _remember_pdl_list(usage_points_response)
            remote_pdls = usage_points_response.get("usage_points", [])

            logger.info(f"[SYNC] Found {len(remote_pdls)} PDLs in remote API")

            synced_pdls = []
            for remote_pdl in remote_pdls:
                usage_point_id = remote_pdl.get("usage_point_id")
                if not usage_point_id:
                    continue

                # Check if PDL already exists locally
                result = await self.db.execute(
                    select(PDL).where(PDL.usage_point_id == usage_point_id)
                )
                existing_pdl = result.scalar_one_or_none()

                if existing_pdl:
                    # Update existing PDL with remote data
                    # Devenu un PDL du compte (MED-112) : il n'est plus un partage, donc jamais purgé
                    existing_pdl.shared_owner_id = None
                    existing_pdl.shared_owner_email = None
                    await self._apply_remote_fields(existing_pdl, remote_pdl)

                    logger.debug(f"[SYNC] Updated existing PDL: {usage_point_id}")
                    synced_pdls.append({"usage_point_id": usage_point_id, "action": "updated"})
                else:
                    # Create new PDL
                    # Parse offpeak_hours
                    offpeak = remote_pdl.get("offpeak_hours")
                    offpeak_dict = None
                    if isinstance(offpeak, dict):
                        offpeak_dict = offpeak
                    elif isinstance(offpeak, list):
                        offpeak_dict = {"ranges": offpeak}

                    new_pdl = PDL(
                        user_id=user_id,
                        usage_point_id=usage_point_id,
                        name=remote_pdl.get("name", f"PDL {usage_point_id[-4:]}"),
                        subscribed_power=remote_pdl.get("subscribed_power"),
                        pricing_option=remote_pdl.get("pricing_option"),
                        offpeak_hours=offpeak_dict,
                        has_consumption=remote_pdl.get("has_consumption", True),
                        has_production=remote_pdl.get("has_production", False),
                        is_active=remote_pdl.get("is_active", True),
                        activation_date=_parse_iso_date(remote_pdl.get("activation_date")),
                    )
                    self.db.add(new_pdl)
                    logger.info(f"[SYNC] Created new PDL: {usage_point_id} ({remote_pdl.get('name')})")
                    synced_pdls.append({"usage_point_id": usage_point_id, "action": "created"})

            await self._sync_production_links(remote_pdls)

            await self.db.commit()
            # Un PDL partagé devenu propre ne doit plus être impersoné par l'adaptateur
            await self.refresh_shared_owners()
            logger.info(f"[SYNC] PDL list sync complete: {len(synced_pdls)} PDLs")
            return synced_pdls

        except Exception as e:
            logger.error(f"[SYNC] Failed to sync PDL list: {e}")
            raise

    async def _sync_production_links(self, remote_pdls: list[dict[str, Any]]) -> None:
        """Recopie la liaison consommation / production des PDL distants (MED-112)

        `linked_production_pdl_id` porte l'UUID du PDL de production dans la base DISTANTE : on le
        traduit en UUID local par `usage_point_id`. Passe faite après la boucle de synchro, pour que
        la cible soit trouvée quel que soit l'ordre de la liste. Une cible absente de la liste laisse
        la liaison inchangée (jamais d'UUID orphelin, `pdls.id` est une clé étrangère). Une clé absente
        ou nulle ne défait la liaison locale que pour un PDL partagé (le propriétaire fait foi) ; un
        PDL du compte la garde, la liaison se règle en local en mode client.
        """
        usage_point_by_remote_id = {
            remote_pdl["id"]: remote_pdl["usage_point_id"]
            for remote_pdl in remote_pdls
            if remote_pdl.get("id") and remote_pdl.get("usage_point_id")
        }
        to_link = [
            remote_pdl
            for remote_pdl in remote_pdls
            if remote_pdl.get("usage_point_id") and "linked_production_pdl_id" in remote_pdl
        ]
        if not to_link:
            return

        # Les PDL créés dans la boucle doivent avoir leur ligne (et leur id) avant la résolution
        await self.db.flush()
        usage_point_ids = {remote_pdl["usage_point_id"] for remote_pdl in to_link}
        usage_point_ids |= set(usage_point_by_remote_id.values())
        result = await self.db.execute(select(PDL).where(PDL.usage_point_id.in_(usage_point_ids)))
        local_by_usage_point = {pdl.usage_point_id: pdl for pdl in result.scalars()}

        for remote_pdl in to_link:
            local_pdl = local_by_usage_point.get(remote_pdl["usage_point_id"])
            if local_pdl is None:
                continue
            target_usage_point = usage_point_by_remote_id.get(remote_pdl.get("linked_production_pdl_id"))
            target = local_by_usage_point.get(target_usage_point) if target_usage_point else None
            if remote_pdl.get("linked_production_pdl_id") and target is None:
                logger.warning(
                    f"[SYNC] PDL {remote_pdl['usage_point_id']} : production liée absente de la liste, liaison ignorée"
                )
            if target is not None:
                local_pdl.linked_production_pdl_id = target.id
            elif local_pdl.shared_owner_id is not None and not remote_pdl.get("linked_production_pdl_id"):
                # Le propriétaire a délié : un PDL partagé suit la passerelle. Un PDL du compte garde
                # sa liaison locale (PATCH /pdl/{id}/link-production n'écrit qu'en base locale en mode
                # client, la passerelle répond toujours null).
                local_pdl.linked_production_pdl_id = None

    # =========================================================================
    # PDL partagés avec l'admin (MED-112)
    # =========================================================================

    async def refresh_shared_owners(self) -> dict[str, str]:
        """Pousse à l'adaptateur la table usage_point_id -> propriétaire des PDL partagés choisis."""
        rows = await self.db.execute(
            select(PDL.usage_point_id, PDL.shared_owner_id).where(PDL.shared_owner_id.is_not(None))
        )
        owners = {usage_point_id: owner_id for usage_point_id, owner_id in rows.all()}
        self.adapter.set_shared_owners(owners)
        return owners

    async def purge_pdl(self, usage_point_id: str) -> None:
        """Supprime un PDL partagé et toutes ses données locales (mesures, statut, contrat, adresse)."""
        # PDL verrouillé AVANT les mesures, comme l'écriture d'une lecture de page (`_persist_energy`) : elle finit
        # d'abord et ses lignes sont purgées, ou elle attend et ne trouve plus le PDL. L'ordre inverse interbloque.
        await self.db.execute(
            update(PDL)
            .where(PDL.usage_point_id == usage_point_id)
            .values(updated_at=PDL.updated_at)
            .execution_options(synchronize_session=False)
        )
        for model in (
            ConsumptionData, ProductionData, MaxPowerData, SyncStatus, ContractData, AddressData, ConfirmedEmptyDay
        ):
            await self.db.execute(delete(model).where(model.usage_point_id == usage_point_id))
        pdl = (await self.db.execute(select(PDL).where(PDL.usage_point_id == usage_point_id))).scalar_one_or_none()
        if pdl is not None:
            # liaisons conso -> production qui visaient ce PDL
            await self.db.execute(
                update(PDL).where(PDL.linked_production_pdl_id == pdl.id).values(linked_production_pdl_id=None)
            )
            await self.db.delete(pdl)

    async def _forget_purged(self, usage_point_ids: list[str]) -> None:
        """Efface des configurations d'export ce qui cite les PDL purgés, après le commit de la purge (MED-330)"""
        try:
            await home_assistant.forget_pdls(self.db, usage_point_ids)
        except Exception as e:
            # Le retrait reste acquis ; le prochain import Énergie remplacera le constat
            await self.db.rollback()
            logger.warning(f"[SYNC] Configuration d'export non nettoyée après le retrait de {usage_point_ids} : {e}")

    async def sync_shared_pdls(self, own_usage_points: set[str] | None = None) -> dict[str, Any]:
        """Met à jour les PDL partagés choisis, purge ceux dont le partage a été retiré.

        Ne fait rien (aucun appel) sans PDL partagé choisi : un compte non admin n'appelle jamais
        /admin/shared-pdls. Une liste illisible (erreur réseau, 403) ne purge RIEN : seul un retrait
        constaté sur une réponse valide efface les données d'un tiers.
        """
        selected = list((await self.db.execute(select(PDL).where(PDL.shared_owner_id.is_not(None)))).scalars().all())
        if not selected:
            self.adapter.set_shared_owners({})
            return {"synced": [], "purged": []}

        remote = {p["usage_point_id"]: p for p in await self.adapter.get_shared_pdls() if p.get("usage_point_id")}
        if own_usage_points is None:
            own_usage_points = {
                up["usage_point_id"]
                for up in (await self.adapter.get_usage_points()).get("usage_points", [])
                if up.get("usage_point_id")
            }

        synced, purged = [], []
        for pdl in selected:
            if pdl.usage_point_id in own_usage_points:
                # Devenu un PDL du compte depuis le choix : plus un partage, donc jamais purgé
                pdl.shared_owner_id = None
                pdl.shared_owner_email = None
                continue
            shared = remote.get(pdl.usage_point_id)
            if shared is None or not shared.get("owner_id"):
                logger.info(f"[SYNC] Partage retiré pour le PDL {pdl.usage_point_id} : purge locale")
                await self.purge_pdl(pdl.usage_point_id)
                purged.append(pdl.usage_point_id)
                continue
            pdl.shared_owner_id = shared["owner_id"]
            pdl.shared_owner_email = shared.get("owner_email")
            await self._apply_remote_fields(pdl, shared)
            synced.append(pdl.usage_point_id)

        await self._sync_production_links([remote[u] for u in synced])
        await self.db.commit()
        await self.refresh_shared_owners()
        await self._forget_purged(purged)
        return {"synced": synced, "purged": purged}

    async def list_shared_choices(self) -> list[dict[str, Any]]:
        """PDL partagés avec l'admin à la passerelle, avec l'état de choix local de chacun.

        `selected` : synchronisé dans ce client. `own` : déjà un PDL du compte, donc pas à choisir.
        Lève l'erreur de la passerelle (403 d'un compte non admin) : l'écran l'affiche.
        """
        remote = await self.adapter.get_shared_pdls()
        rows = await self.db.execute(select(PDL.usage_point_id, PDL.shared_owner_id))
        local = {usage_point_id: owner_id for usage_point_id, owner_id in rows.all()}
        choices = []
        for shared in remote:
            usage_point_id = shared.get("usage_point_id")
            if not usage_point_id:
                continue
            choices.append({
                "usage_point_id": usage_point_id,
                "name": shared.get("name"),
                "owner_email": shared.get("owner_email"),
                "has_consumption": shared.get("has_consumption", True),
                "has_production": shared.get("has_production", False),
                "is_active": shared.get("is_active", True),
                "selected": usage_point_id in local and local[usage_point_id] is not None,
                "own": usage_point_id in local and local[usage_point_id] is None,
            })
        return choices

    async def select_shared_pdl(self, usage_point_id: str, user_id: str) -> PDL:
        """Ajoute un PDL partagé à la synchro du client (crée sa ligne locale, sans mesures).

        Lève SharedPdlNotFoundError si la passerelle ne le partage pas (ou plus), SharedPdlAlreadyOwnedError si c'est déjà
        un PDL du compte (il ne doit jamais devenir purgeable).
        """
        remote = {p["usage_point_id"]: p for p in await self.adapter.get_shared_pdls() if p.get("usage_point_id")}
        shared = remote.get(usage_point_id)
        if shared is None or not shared.get("owner_id"):
            raise SharedPdlNotFoundError(usage_point_id)
        pdl = (await self.db.execute(select(PDL).where(PDL.usage_point_id == usage_point_id))).scalar_one_or_none()
        if pdl is not None and pdl.shared_owner_id is None:
            raise SharedPdlAlreadyOwnedError(usage_point_id)
        if pdl is None:
            pdl = PDL(user_id=user_id, usage_point_id=usage_point_id)
            self.db.add(pdl)
        pdl.shared_owner_id = shared["owner_id"]
        pdl.shared_owner_email = shared.get("owner_email")
        await self._apply_remote_fields(pdl, shared)
        if not pdl.name:
            pdl.name = f"PDL {usage_point_id[-4:]}"

        # Liaisons conso / production entre PDL partagés choisis, ce PDL compris
        selected = set(await self.refresh_shared_owners()) | {usage_point_id}
        await self._sync_production_links([remote[u] for u in selected if u in remote])
        await self.db.commit()
        await self.refresh_shared_owners()
        return pdl

    async def unselect_shared_pdl(self, usage_point_id: str) -> bool:
        """Retire un PDL partagé de la synchro : purge sa ligne et ses mesures locales.

        Renvoie False sans rien toucher si ce n'est pas un PDL partagé choisi (PDL du compte compris).
        """
        pdl = (await self.db.execute(select(PDL).where(PDL.usage_point_id == usage_point_id))).scalar_one_or_none()
        if pdl is None or pdl.shared_owner_id is None:
            return False
        await self.purge_pdl(usage_point_id)
        await self.db.commit()
        await self.refresh_shared_owners()
        await self._forget_purged([usage_point_id])
        return True

    def _next_planned_sync_at(self) -> datetime:
        """Prochain passage réel du planificateur (jobs sync_all_*), maintenant + 30 min sans planificateur.

        Sert de next_sync_at après chaque passage, données manquantes ou non, succès ou échec (MED-153) :
        l'ancien « maintenant + 30 min » restait figé dès que plus rien ne manquait (issue #235).
        """
        from ..scheduler import scheduler  # import paresseux : le planificateur importe ce module

        aps = scheduler._scheduler
        planned = [
            job.next_run_time.astimezone(UTC)
            for job in (aps.get_jobs() if aps is not None else [])
            if job.id.startswith("sync_all_") and job.next_run_time is not None
        ]
        return min(planned) if planned else datetime.now(UTC) + timedelta(minutes=30)

    async def _sync_one(self, usage_point_id: str, results: dict[str, Any]) -> None:
        """Synchronise un PDL dans le bilan de sync_all (erreurs, blocage au quota, créneau du matin)."""
        if _quota_blocked():
            results["pdls"][usage_point_id] = {"skipped": "rate limited"}
            return
        if self._morning_now is not None and not morning_due(usage_point_id, self._morning_now):
            # Différé à son créneau (MED-228) : ni appel ni erreur, les passages suivants le prendront
            results["pdls"][usage_point_id] = {"skipped": f"morning slot {_morning_slot_start(usage_point_id):%H:%M}"}
            return

        try:
            result = await self.sync_pdl(usage_point_id)
            results["pdls"][usage_point_id] = result
            # Vérifier si sync_pdl a rencontré une erreur ou un rate limiting
            pdl_errors = [
                f"{dtype}: {res}"
                for dtype, res in result.items()
                if dtype != "usage_point_id" and isinstance(res, str) and res.startswith(("error:", "rate_limited:"))
            ]
            if result.get("auth_refused"):
                # Seul ERROR du passage : la boucle des PDL et le volet partagé s'arrêtent (MED-200)
                logger.error(f"[SYNC] {GATEWAY_AUTH_REFUSED_MESSAGE} (PDL {usage_point_id})")
                results["auth_refused"] = True
            if pdl_errors:
                prefix = [GATEWAY_AUTH_REFUSED_MESSAGE] if result.get("auth_refused") else []
                results["errors"].append({"pdl": usage_point_id, "error": "; ".join(prefix + pdl_errors)})
            if any(e.split(": ", 1)[1].startswith("rate_limited:") for e in pdl_errors):
                _block_until(_retry_at_from(result.get("retry_at")))
        except Exception as e:
            logger.error(f"[SYNC] Error syncing PDL {usage_point_id}: {e}")
            results["pdls"][usage_point_id] = {"error": str(e)}
            results["errors"].append({"pdl": usage_point_id, "error": str(e)})

    async def _sync_all_shared(self, results: dict[str, Any], own_usage_points: set[str] | None = None) -> None:
        """Volet PDL partagés de sync_all : liste des partages, purge des retraits, puis données."""
        if _quota_blocked():
            # Le quota a pu être atteint pendant la boucle des PDL propres : aucun appel de plus
            results["shared_purged"] = []
            return
        try:
            shared = await self.sync_shared_pdls(own_usage_points)
        except RateLimitExceededError as e:
            results["errors"].append({"pdl": None, "error": f"PDL partagés : rate_limited: {e}"})
            _block_until(e.retry_at)
            return
        except Exception as e:
            if _is_gateway_auth_refused(e):
                # Les PDL partagés passent par le même secret : aucun appel de plus (MED-200)
                logger.error(f"[SYNC] PDL partagés : {GATEWAY_AUTH_REFUSED_MESSAGE}")
                results["errors"].append({"pdl": None, "error": f"PDL partagés : {GATEWAY_AUTH_REFUSED_MESSAGE}"})
                results["auth_refused"] = True
                await self.db.rollback()
                results["shared_purged"] = []
                return
            # liste illisible : rien n'est purgé, les PDL choisis gardent leur propriétaire connu
            logger.error(f"[SYNC] Failed to get shared PDLs: {e}")
            results["errors"].append({"pdl": None, "error": f"PDL partagés : {e}"})
            await self.db.rollback()
            shared = {"synced": list((await self.refresh_shared_owners()).keys()), "purged": []}
        results["shared_purged"] = shared["purged"]
        self.expected_shared = frozenset(shared["synced"])
        for usage_point_id in shared["synced"]:
            await self._sync_one(usage_point_id, results)
            if results.get("auth_refused"):
                break

    async def sync_all(
        self, max_pdl_list_age: timedelta | None = None, morning_now: datetime | None = None
    ) -> dict[str, Any]:
        """Sync all data for all PDLs

        Args:
            max_pdl_list_age: réutilise la liste des PDL lue depuis moins longtemps (planificateur, MED-171) ;
                None relit toujours la passerelle (passage manuel)
            morning_now: heure locale d'un passage planifié du matin (MED-228) : chaque PDL n'est synchronisé
                qu'à partir de son créneau ; None (démarrage, journée, manuel) synchronise tout

        Returns:
            Dict with sync results for each PDL
        """
        self._morning_now = morning_now
        # Un seul réessai après refus bref pour tout le passage, tous PDL confondus (MED-232)
        self._short_retry_pass = []
        try:
            results = await self._sync_all_run(max_pdl_list_age)
            results["short_refusal_retry"] = self._short_retry_pass
            return results
        finally:
            self._morning_now = None
            self._short_retry_pass = None

    async def _sync_all_run(self, max_pdl_list_age: timedelta | None) -> dict[str, Any]:
        """Corps de sync_all (liste des PDL, PDL propres puis partagés)."""
        logger.info("[SYNC] Starting full sync...")
        results: dict[str, Any] = {"pdls": {}, "errors": [], "started_at": datetime.now(UTC).isoformat()}
        own_usage_points: set[str] | None = None  # None : liste du compte illisible, relue par le volet partagé
        skip_shared = False  # liste du compte illisible sur une réponse 200 (MED-215) : volet partagé sauté

        if _quota_blocked():
            logger.info(f"[SYNC] Quota de la passerelle atteint, synchro suspendue jusqu'à {_quota_blocked_until}")
            results["errors"].append({"pdl": None, "error": "Quota atteint, reprise après " + _quota_resume_label()})
            results["completed_at"] = datetime.now(UTC).isoformat()
            results["success"] = False
            return results

        try:
            usage_points_response = _cached_pdl_list(max_pdl_list_age)
            if usage_points_response is None:
                usage_points_response = await self.adapter.get_usage_points()
                _remember_pdl_list(usage_points_response)
            else:
                logger.info("[SYNC] Liste des PDL lue il y a moins d'une heure, réutilisée")
            usage_points = usage_points_response.get("usage_points", [])
            own_usage_points = {up["usage_point_id"] for up in usage_points if up.get("usage_point_id")}

            logger.info(f"[SYNC] Found {len(usage_points)} usage points to sync")

            for up in usage_points:
                usage_point_id = up.get("usage_point_id")
                if not usage_point_id:
                    continue
                await self._sync_one(usage_point_id, results)
                if results.get("auth_refused"):
                    break

        except RateLimitExceededError as e:
            # Pas de repli : chaque PDL local essuierait le même refus
            logger.warning(f"[SYNC] Quota atteint dès la liste des PDL : {e}")
            results["errors"].append({"pdl": None, "error": f"rate_limited: {e}"})
            _block_until(e.retry_at)
        except UsagePointsUnreadableError as e:
            # /pdl a répondu mais sans liste (MED-215) : repli local comme pour un 5xx, mais pas de volet
            # partagé à ce passage, qui relirait /pdl sur une passerelle en difficulté pour échouer pareil
            await self._sync_local_fallback(e, results)
            skip_shared = True
        except Exception as e:
            if not _is_gateway_auth_refused(e):
                await self._sync_local_fallback(e, results)
            else:
                # Identifiants refusés : chaque PDL local essuierait le même 401, ni repli ni blocage (MED-200)
                logger.error(f"[SYNC] {GATEWAY_AUTH_REFUSED_MESSAGE}")
                results["errors"].append({"pdl": None, "error": GATEWAY_AUTH_REFUSED_MESSAGE})
                results["auth_refused"] = True

        if skip_shared:
            logger.warning("[SYNC] Liste des PDL du compte illisible : PDL partagés ni relus ni purgés à ce passage")
            results["shared_purged"] = []
        elif not results.get("auth_refused"):
            await self._sync_all_shared(results, own_usage_points)

        results["completed_at"] = datetime.now(UTC).isoformat()
        results["success"] = len(results["errors"]) == 0

        logger.info(f"[SYNC] Sync completed. Success: {results['success']}")
        return results

    async def _sync_local_fallback(self, e: Exception, results: dict[str, Any]) -> None:
        """Repli de sync_all sur les PDL locaux actifs quand la liste de la passerelle est illisible."""
        # Liste illisible (timeout, 5xx du matin) : les PDL connus localement restent à synchroniser.
        # Rien n'est purgé ni désactivé sur une liste qu'on n'a pas pu lire (MED-153, cf. MED-112)
        # Des ids et non des instances : un rollback pendant la synchro d'un PDL expire toute la
        # session, relire pdl.usage_point_id ensuite levait MissingGreenlet (relevé du 10/12/2026)
        local = (
            await self.db.execute(
                select(PDL.usage_point_id).where(PDL.is_active.is_(True), PDL.shared_owner_id.is_(None))
            )
        ).scalars().all()
        logger.error(
            f"[SYNC] Failed to get usage points ({_error_text(e)}), repli sur {len(local)} PDL locaux actifs"
        )
        results["errors"].append({
            "pdl": None,
            "error": f"Liste des PDL illisible ({_error_text(e)}), repli sur {len(local)} PDL locaux actifs",
        })
        for usage_point_id in local:
            await self._sync_one(usage_point_id, results)
            if results.get("auth_refused"):
                break

    async def sync_pdl(self, usage_point_id: str) -> dict[str, Any]:
        """Synchronise un PDL. Appelé seul (passage manuel), il forme son propre passage : un réessai après refus
        bref lui est ouvert (MED-232) ; appelé par sync_all, il partage celui du passage."""
        if self._short_retry_pass is not None:
            return await self._sync_pdl_run(usage_point_id)
        self._short_retry_pass = []
        try:
            return await self._sync_pdl_run(usage_point_id)
        finally:
            self._short_retry_pass = None

    async def _fetch_with_short_retry(self, usage_point_id: str, measure: str, fetch_func: Any, *args: Any) -> Any:
        """Appel d'un morceau de mesure, réessayé UNE fois par passage après un refus bref (MED-232).

        Sur queue_full ou user_inflight (ou un refus sans raison) avec une reprise à moins de 60 s, attendre la
        reprise plus une petite gigue, puis refaire le même appel. Le budget est d'un réessai par passage
        (sync_all, ou sync_pdl lancé seul) : le passage s'allonge d'au plus ~62 s, sans boucle. Un second refus, un
        refus non éligible ou un budget épuisé remontent tels quels : comportement d'avant (rate_limited, fin du
        passage). Le rollback précède l'attente : aucune transaction d'écriture SQLite n'est tenue pendant le sommeil
        (BUSY_TIMEOUT_MS de 30 s, MED-194).
        """
        await self._check_shared_pdl()
        try:
            return await fetch_func(usage_point_id, *args)
        except RateLimitExceededError as e:
            retry_pass = self._short_retry_pass
            delay = _short_refusal_retry_delay(e)
            if retry_pass is None or retry_pass or delay is None or not _short_refusal_retry_enabled():
                raise
            entry: dict[str, Any] = {
                "usage_point_id": usage_point_id,
                "data_type": measure,
                "reason": e.reason,
                "wait_seconds": round(delay, 1),
                "outcome": "pending",
            }
            retry_pass.append(entry)
            await self.db.rollback()
            logger.info(
                f"[SYNC] Refus bref ({e.reason or 'sans raison'}) pour {usage_point_id} {measure}, "
                f"réessai unique dans {delay:.1f} s"
            )
        await _short_refusal_sleep(delay)
        try:
            await self._check_shared_pdl()
            response = await fetch_func(usage_point_id, *args)
        except PdlRemovedError:
            entry["outcome"] = "skipped"
            raise
        except RateLimitExceededError as e:
            entry["outcome"] = "refused"
            logger.info(f"[SYNC] Réessai unique refusé pour {usage_point_id} {measure} ({e.reason or e})")
            raise
        except Exception:
            entry["outcome"] = "error"
            raise
        entry["outcome"] = "success"
        logger.info(f"[SYNC] Réessai unique réussi pour {usage_point_id} {measure}")
        return response

    async def _sync_pdl_run(self, usage_point_id: str) -> dict[str, Any]:
        """Sync all data for a specific PDL

        Args:
            usage_point_id: 14-digit PDL number

        Returns:
            Dict with sync results
        """
        logger.info(f"[SYNC] Syncing PDL {usage_point_id}...")

        # Check if PDL is active before syncing
        pdl_check = await self.db.execute(
            select(PDL).where(PDL.usage_point_id == usage_point_id)
        )
        pdl_check_result = pdl_check.scalar_one_or_none()

        if pdl_check_result is None and usage_point_id in self.expected_shared:
            logger.info(f"[SYNC] PDL partagé {usage_point_id} retiré avant son tour, passage sauté")
            return {"usage_point_id": usage_point_id, **dict.fromkeys(RESULT_KEYS, PDL_REMOVED_RESULT)}

        if pdl_check_result and not pdl_check_result.is_active:
            logger.info(f"[SYNC] Skipping PDL {usage_point_id} (is_active=False)")
            return {
                "usage_point_id": usage_point_id,
                "consumption_daily": "skipped (inactive PDL)",
                "consumption_detail": "skipped (inactive PDL)",
                "max_power": "skipped (inactive PDL)",
                "production_daily": "skipped (inactive PDL)",
                "production_detail": "skipped (inactive PDL)",
                "contract": "skipped (inactive PDL)",
                "address": "skipped (inactive PDL)",
            }

        result: dict[str, Any] = {
            "usage_point_id": usage_point_id,
            "consumption_daily": None,
            "consumption_detail": None,
            "max_power": None,
            "production_daily": None,
            "production_detail": None,
            "contract": None,
            "address": None,
        }

        # Consommation (#234) : un PDL absent de la base garde le défaut du modèle (consommation active), comme
        # pdl.has_consumption à la création. Lu ici : un rollback en cours de passage expire l'objet
        has_consumption = pdl_check_result is None or pdl_check_result.has_consumption
        if pdl_check_result is not None and pdl_check_result.shared_owner_id is not None:
            self._shared_pdl_id = pdl_check_result.id
        try:
            await self._sync_pdl_data(usage_point_id, has_consumption, result)
        except PdlRemovedError:
            # Ni erreur ni quota : le bilan garde ce qui était fait, les PDL suivants continuent (MED-330)
            logger.info(f"[SYNC] PDL partagé {usage_point_id} retiré pendant sa synchro, passage arrêté")
            for key in RESULT_KEYS:
                if result[key] is None:
                    result[key] = PDL_REMOVED_RESULT
        finally:
            self._shared_pdl_id = None
        return result

    async def _sync_pdl_data(self, usage_point_id: str, has_consumption: bool, result: dict[str, Any]) -> None:
        """Appels et écritures d'un PDL, du contrat à la courbe de production ; remplit `result`."""
        rate_limited = False
        rate_limit_retry_at: datetime | None = None
        # Identifiants refusés par la passerelle (401) : tous les appels suivants le seraient aussi (MED-200)
        auth_refused = False

        # Sync contract and address first (they're small), at most once a day to spare the API quota
        try:
            if await self._should_refresh_metadata(ContractData, usage_point_id):
                await self._sync_contract(usage_point_id)
                result["contract"] = "success"
            else:
                result["contract"] = "skipped (recent)"
        except RateLimitExceededError as e:
            if _is_short_refusal(e):
                # Passerelle saturée un instant (MED-229) : métadonnée différée, last_sync_at inchangé, elle sera
                # retentée à la prochaine synchro ; les mesures et les autres PDL continuent
                logger.info(f"[SYNC] Refus bref lors de la synchro du contrat pour {usage_point_id}, différée: {e}")
                result["contract"] = f"deferred: {e}"
            else:
                rate_limited = True
                rate_limit_retry_at = e.retry_at
                logger.warning(f"[SYNC] Quota atteint lors de la synchro du contrat pour {usage_point_id}: {e}")
                result["contract"] = f"rate_limited: {e}"
        except Exception as e:
            await self._raise_if_removed()
            auth_refused = auth_refused or _is_gateway_auth_refused(e)
            logger.warning(f"[SYNC] Failed to sync contract for {usage_point_id}: {e}")
            result["contract"] = f"error: {e}"

        if not (rate_limited or auth_refused):
            try:
                if await self._should_refresh_metadata(AddressData, usage_point_id):
                    await self._sync_address(usage_point_id)
                    result["address"] = "success"
                else:
                    result["address"] = "skipped (recent)"
            except RateLimitExceededError as e:
                if _is_short_refusal(e):
                    # Passerelle saturée un instant (MED-229) : métadonnée différée, last_sync_at inchangé, elle sera
                    # retentée à la prochaine synchro ; les mesures et les autres PDL continuent
                    logger.info(f"[SYNC] Refus bref lors de la synchro de l'adresse pour {usage_point_id}, différée: {e}")
                    result["address"] = f"deferred: {e}"
                else:
                    rate_limited = True
                    rate_limit_retry_at = e.retry_at
                    logger.warning(f"[SYNC] Quota atteint lors de la synchro de l'adresse pour {usage_point_id}: {e}")
                    result["address"] = f"rate_limited: {e}"
            except Exception as e:
                await self._raise_if_removed()
                auth_refused = auth_refused or _is_gateway_auth_refused(e)
                logger.warning(f"[SYNC] Failed to sync address for {usage_point_id}: {e}")
                result["address"] = f"error: {e}"

        # Sync consumption data only if PDL has consumption (#234)
        if not has_consumption:
            logger.debug(f"[SYNC] Skipping consumption sync for {usage_point_id} (has_consumption=False)")
            for key in ("consumption_daily", "consumption_detail", "max_power"):
                result[key] = "skipped (no consumption)"

        if has_consumption and not (rate_limited or auth_refused):
            try:
                daily_count = await self._sync_consumption_daily(usage_point_id)
                result["consumption_daily"] = f"synced {daily_count} days"
            except RateLimitExceededError as e:
                if e.reason in DEFERRED_REASONS:
                    # Budget local seulement (MED-131, MED-190) : la mesure repart à l'heure suivante, le PDL continue
                    result["consumption_daily"] = f"deferred: {e}"
                else:
                    rate_limited = True
                    rate_limit_retry_at = e.retry_at
                    result["consumption_daily"] = f"rate_limited: {e}"
            except Exception as e:
                await self._raise_if_removed()
                auth_refused = auth_refused or _is_gateway_auth_refused(e)
                logger.warning(f"[SYNC] Failed to sync consumption daily for {usage_point_id}: {e}")
                result["consumption_daily"] = f"error: {e}"

        if has_consumption and not (rate_limited or auth_refused):
            try:
                detail_count = await self._sync_consumption_detail(usage_point_id)
                result["consumption_detail"] = f"synced {detail_count} intervals"
            except RateLimitExceededError as e:
                if e.reason in DEFERRED_REASONS:
                    # Budget local seulement (courbes historiques MED-131, historique MED-190) : le reste du quota reste libre, les
                    # autres données et les autres PDL continuent, la courbe repart à l'heure suivante
                    result["consumption_detail"] = f"deferred: {e}"
                else:
                    rate_limited = True
                    rate_limit_retry_at = e.retry_at
                    result["consumption_detail"] = f"rate_limited: {e}"
            except Exception as e:
                await self._raise_if_removed()
                auth_refused = auth_refused or _is_gateway_auth_refused(e)
                logger.warning(f"[SYNC] Failed to sync consumption detail for {usage_point_id}: {e}")
                result["consumption_detail"] = f"error: {e}"

        if has_consumption and not (rate_limited or auth_refused):
            try:
                max_power_count = await self._sync_consumption_max_power(usage_point_id)
                result["max_power"] = f"synced {max_power_count} days"
            except RateLimitExceededError as e:
                if e.reason in DEFERRED_REASONS:
                    # Budget local seulement (MED-131, MED-190) : la mesure repart à l'heure suivante, le PDL continue
                    result["max_power"] = f"deferred: {e}"
                else:
                    rate_limited = True
                    rate_limit_retry_at = e.retry_at
                    result["max_power"] = f"rate_limited: {e}"
            except Exception as e:
                await self._raise_if_removed()
                auth_refused = auth_refused or _is_gateway_auth_refused(e)
                logger.warning(f"[SYNC] Failed to sync max power for {usage_point_id}: {e}")
                result["max_power"] = f"error: {e}"

        # Sync production data only if PDL has production
        pdl_result = await self.db.execute(
            select(PDL).where(PDL.usage_point_id == usage_point_id)
        )
        pdl = pdl_result.scalar_one_or_none()
        if pdl is None:
            if rate_limit_retry_at is not None:
                # Le quota vaut pour les autres PDL : son heure de reprise reste au bilan malgré le retrait
                result["retry_at"] = rate_limit_retry_at.isoformat()
            await self._check_shared_pdl()

        if pdl and pdl.has_production:
            if not (rate_limited or auth_refused):
                try:
                    daily_count = await self._sync_production_daily(usage_point_id)
                    result["production_daily"] = f"synced {daily_count} days"
                except RateLimitExceededError as e:
                    if e.reason in DEFERRED_REASONS:
                        # Budget local seulement (MED-131, MED-190) : la mesure repart à l'heure suivante, le PDL continue
                        result["production_daily"] = f"deferred: {e}"
                    else:
                        rate_limited = True
                        rate_limit_retry_at = e.retry_at
                        result["production_daily"] = f"rate_limited: {e}"
                except Exception as e:
                    await self._raise_if_removed()
                    auth_refused = auth_refused or _is_gateway_auth_refused(e)
                    logger.warning(f"[SYNC] Failed to sync production daily for {usage_point_id}: {e}")
                    result["production_daily"] = f"error: {e}"

            if not (rate_limited or auth_refused):
                try:
                    detail_count = await self._sync_production_detail(usage_point_id)
                    result["production_detail"] = f"synced {detail_count} intervals"
                except RateLimitExceededError as e:
                    if e.reason in DEFERRED_REASONS:
                        # Budget local seulement (courbes historiques MED-131, historique MED-190) : le reste du quota reste libre, les
                        # autres données et les autres PDL continuent, la courbe repart à l'heure suivante
                        result["production_detail"] = f"deferred: {e}"
                    else:
                        rate_limited = True
                        rate_limit_retry_at = e.retry_at
                        result["production_detail"] = f"rate_limited: {e}"
                except Exception as e:
                    await self._raise_if_removed()
                    auth_refused = auth_refused or _is_gateway_auth_refused(e)
                    logger.warning(f"[SYNC] Failed to sync production detail for {usage_point_id}: {e}")
                    result["production_detail"] = f"error: {e}"
            else:
                skipped = "skipped (auth refused)" if auth_refused else "skipped (rate limited)"
                if result["production_daily"] is None:
                    result["production_daily"] = skipped
                result["production_detail"] = skipped
        else:
            logger.debug(f"[SYNC] Skipping production sync for {usage_point_id} (has_production=False)")
            result["production_daily"] = "skipped (no production)"
            result["production_detail"] = "skipped (no production)"

        if auth_refused:
            # Lu par _sync_one : plus aucun PDL ni volet partagé dans ce passage (MED-200). Sans blocage dans le
            # temps : le secret peut être corrigé à tout moment, le passage suivant ne coûte qu'un appel
            for key in RESULT_KEYS:
                if result[key] is None:
                    result[key] = "skipped (auth refused)"
            result["auth_refused"] = True
        elif rate_limited:
            # Remplir les champs non exécutés pour clarté
            for key in ("consumption_daily", "consumption_detail", "max_power", "contract", "address"):
                if result[key] is None:
                    result[key] = "skipped (rate limited)"
            if rate_limit_retry_at is not None:
                # Lu par _sync_one : suspendre jusqu'à cette heure et non jusqu'à minuit UTC (MED-131)
                result["retry_at"] = rate_limit_retry_at.isoformat()

    async def _should_refresh_metadata(
        self, model_class: type[ContractData | AddressData], usage_point_id: str
    ) -> bool:
        """True si le contrat ou l'adresse n'ont pas été rafraîchis depuis METADATA_REFRESH_HOURS."""
        result = await self.db.execute(
            select(model_class.last_sync_at).where(model_class.usage_point_id == usage_point_id)
        )
        last_sync_at = _normalize_utc(result.scalar_one_or_none())
        if last_sync_at is None:
            return True
        return datetime.now(UTC) - last_sync_at >= timedelta(hours=METADATA_REFRESH_HOURS)

    async def _daily_upsert_is_effective(self) -> bool:
        """True si ON CONFLICT joue pour les lignes quotidiennes (interval_start NULL).

        Sans NULLS NOT DISTINCT ni index partiel, redemander un jour déjà en base l'insère une seconde
        fois : le rafraîchissement forcé de J-2/J-1 multiplierait alors les totaux quotidiens.
        """
        return bool(await self._daily_upsert_mode())

    async def _daily_upsert_mode(self) -> bool | str:
        """Cible d'unicité des lignes quotidiennes : voir `_daily_upsert_effective`."""
        return await _daily_upsert_mode(self.db)

    def _force_refresh_from(self, sync_status: SyncStatus, start_date: date, end_date: date) -> date | None:
        """Début de la fenêtre à redemander (J-2, J-1) si le dernier passage date de plus de 6 h."""
        last_sync_at = _normalize_utc(sync_status.last_sync_at)
        if last_sync_at is not None and datetime.now(UTC) - last_sync_at < DAILY_REFRESH_INTERVAL:
            return None
        return max(start_date, end_date - timedelta(days=DAILY_REFRESH_WINDOW_DAYS))

    async def _sync_contract(self, usage_point_id: str) -> None:
        """Sync contract data for a PDL"""
        await self._check_shared_pdl()
        response = await self.adapter.get_contract(usage_point_id)
        # Enveloppe {success, data} de la passerelle ; contrat Data Connect 2026 (ou v5 converti)
        contract = _strip_nul(contract_v5_to_2026(_unwrap(response)))
        if not isinstance(contract, dict) or "situation_contrat" not in contract:
            logger.warning(f"[SYNC] Contrat illisible pour {usage_point_id}, valeurs en base conservées")
            return
        parsed = parse_contract(contract)

        await self._lock_shared_pdl()
        # Check if contract already exists
        result = await self.db.execute(
            select(ContractData).where(ContractData.usage_point_id == usage_point_id)
        )
        existing = result.scalar_one_or_none()

        if existing:
            # Update existing contract : un champ absent (comptage indisponible…) ne remplace pas la valeur en base
            for field in ("subscribed_power", "segment"):
                if parsed.get(field) is not None:
                    setattr(existing, field, parsed[field])
            if parsed.get("offpeak_hours") is not None:
                # Plages du contrat fusionnées : jours entièrement HC et saisons saisis localement conservés
                existing.offpeak_hours = merge_offpeak_hours(existing.offpeak_hours, parsed["offpeak_hours"])
            existing.raw_data = contract
            existing.last_sync_at = datetime.now(UTC)
        else:
            # Create new contract
            new_contract = ContractData(
                usage_point_id=usage_point_id,
                subscribed_power=parsed.get("subscribed_power"),
                offpeak_hours=parsed.get("offpeak_hours"),
                segment=parsed.get("segment"),
                raw_data=contract,
                last_sync_at=datetime.now(UTC),
            )
            self.db.add(new_contract)

        try:
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise
        logger.debug(f"[SYNC] Contract synced for {usage_point_id}")

    async def _sync_address(self, usage_point_id: str) -> None:
        """Sync address data for a PDL"""
        await self._check_shared_pdl()
        response = await self.adapter.get_address(usage_point_id)
        # Enveloppe {success, data} de la passerelle ; adresse donnees_generales_auto (ou v5 convertie)
        address_data = _strip_nul(address_v5_to_2026(_unwrap(response)))
        if not isinstance(address_data, dict) or "address" not in address_data:
            logger.warning(f"[SYNC] Adresse illisible pour {usage_point_id}, valeurs en base conservées")
            return
        fields = parse_address(address_data)

        await self._lock_shared_pdl()
        # Check if address already exists
        result = await self.db.execute(
            select(AddressData).where(AddressData.usage_point_id == usage_point_id)
        )
        existing = result.scalar_one_or_none()

        if existing:
            # Update existing address
            existing.street = fields.get("street")
            existing.postal_code = fields.get("postal_code")
            existing.city = fields.get("city")
            existing.country = fields.get("country")
            existing.insee_code = fields.get("insee_code")
            existing.raw_data = address_data
            existing.last_sync_at = datetime.now(UTC)
        else:
            # Create new address
            address = AddressData(
                usage_point_id=usage_point_id,
                street=fields.get("street"),
                postal_code=fields.get("postal_code"),
                city=fields.get("city"),
                country=fields.get("country"),
                insee_code=fields.get("insee_code"),
                raw_data=address_data,
                last_sync_at=datetime.now(UTC),
            )
            self.db.add(address)

        try:
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise
        logger.debug(f"[SYNC] Address synced for {usage_point_id}")

    async def _sync_consumption_daily(self, usage_point_id: str) -> int:
        """Sync daily consumption data

        Returns:
            Number of records synced
        """
        return await self._sync_energy_data(
            usage_point_id=usage_point_id,
            data_type="consumption",
            granularity=DataGranularity.DAILY,
            max_days=MAX_DAILY_DAYS,
            fetch_func=self.adapter.get_consumption_daily,
            model_class=ConsumptionData,
        )

    async def _sync_consumption_detail(self, usage_point_id: str) -> int:
        """Sync detailed consumption data (30-min intervals)

        Returns:
            Number of records synced
        """
        return await self._sync_energy_data(
            usage_point_id=usage_point_id,
            data_type="consumption",
            granularity=DataGranularity.DETAILED,
            max_days=MAX_DETAILED_DAYS,
            fetch_func=self.adapter.get_consumption_detail,
            model_class=ConsumptionData,
        )

    async def _sync_production_daily(self, usage_point_id: str) -> int:
        """Sync daily production data"""
        return await self._sync_energy_data(
            usage_point_id=usage_point_id,
            data_type="production",
            granularity=DataGranularity.DAILY,
            max_days=MAX_DAILY_DAYS,
            fetch_func=self.adapter.get_production_daily,
            model_class=ProductionData,
        )

    async def _sync_production_detail(self, usage_point_id: str) -> int:
        """Sync detailed production data"""
        return await self._sync_energy_data(
            usage_point_id=usage_point_id,
            data_type="production",
            granularity=DataGranularity.DETAILED,
            max_days=MAX_DETAILED_DAYS,
            fetch_func=self.adapter.get_production_detail,
            model_class=ProductionData,
        )

    async def _activation_date(self, usage_point_id: str, data_type: str) -> date | None:
        """Date de mise en service (consommation ou production) : Enedis n'a aucune donnée avant (#188)."""
        return await get_activation_date(self.db, usage_point_id, data_type)

    async def _sync_start(self, usage_point_id: str, data_type: str, window_start: date, end_date: date) -> date:
        """Début de la plage à synchroniser : la fenêtre Enedis, pas avant la mise en service du contrat.

        Sans cette borne, les semaines antérieures au contrat restent « manquantes » et sont redemandées
        à chaque synchro (réponses NO_DATA, quota de la passerelle consommé pour rien).
        """
        activation = await self._activation_date(usage_point_id, data_type)
        if activation is None or activation <= window_start:
            return window_start
        return min(activation, end_date)

    @staticmethod
    def _confirmed_empty_days(usage_point_id: str, data_type: str, start: date, end: date) -> Select[tuple[date]]:
        """Jours de [start, end[ confirmés sans mesure (règle commune avec l'affichage, MED-202)."""
        return confirmed_empty_days_query(usage_point_id, data_type, start, end)

    async def _remember_empty_days(self, usage_point_id: str, data_type: str, start: date, end: date) -> None:
        """Mémorise les jours de [start, end[ plus vieux que J-EMPTY_DAY_MIN_AGE, rendus vides par la passerelle.

        Un marqueur expiré de la plage est remplacé (revalidation sans doublon). Committé tout de suite : un
        quota atteint au chunk suivant fait un rollback, qui ne doit pas effacer les trous déjà confirmés.
        """
        last = min(end, date.today() - timedelta(days=EMPTY_DAY_MIN_AGE))
        if start >= last:
            return
        days = [start + timedelta(days=n) for n in range((last - start).days)]
        await self._lock_shared_pdl()
        await self.db.execute(
            delete(ConfirmedEmptyDay).where(
                ConfirmedEmptyDay.usage_point_id == usage_point_id,
                ConfirmedEmptyDay.data_type == data_type,
                ConfirmedEmptyDay.granularity == DataGranularity.DAILY.value,
                ConfirmedEmptyDay.day >= start,
                ConfirmedEmptyDay.day < last,
            )
        )
        checked_at = datetime.now(UTC)
        self.db.add_all(
            ConfirmedEmptyDay(
                usage_point_id=usage_point_id,
                data_type=data_type,
                granularity=DataGranularity.DAILY.value,
                day=day,
                checked_at=checked_at,
            )
            for day in days
        )
        await self.db.commit()
        logger.info(
            f"[SYNC] {data_type}/daily pour {usage_point_id} : {len(days)} jour(s) sans mesure chez Enedis "
            f"({start} - {last}), non redemandés pendant {EMPTY_DAY_RETRY.days} jours"
        )

    async def _find_missing_ranges(
        self,
        model_class: type[ConsumptionData | ProductionData],
        usage_point_id: str,
        start_date: date,
        end_date: date,
        granularity: DataGranularity,
        force_refresh_from: date | None = None,
    ) -> list[tuple[date, date]]:
        """Détecte les dates manquantes dans la base locale et les regroupe en plages.

        Interroge les dates distinctes existantes, puis identifie les trous. En quotidien, les jours confirmés
        sans mesure depuis moins de EMPTY_DAY_RETRY (trous Enedis, MED-191) comptent comme présents.
        Retourne des tuples (start, end) avec end exclusif.
        """
        query: Select[tuple[date]] = select(model_class.date).distinct().where(
            and_(
                model_class.usage_point_id == usage_point_id,
                model_class.granularity == granularity,
                model_class.date >= start_date,
                model_class.date < end_date,
            )
        )
        if granularity == DataGranularity.DAILY:
            # Trous Enedis confirmés : la courbe a sa propre mémoire (ADAM-ERR0191)
            data_type = "production" if model_class is ProductionData else "consumption"
            query = union(query, self._confirmed_empty_days(usage_point_id, data_type, start_date, end_date))
        result = await self.db.execute(query)
        existing_dates = {row[0] for row in result.fetchall()}
        return _missing_ranges(start_date, end_date, existing_dates, force_refresh_from)

    async def _sync_consumption_max_power(self, usage_point_id: str) -> int:
        """Sync daily max power (value in VA + time of the peak), same window as daily data."""
        sync_status = await self._get_or_create_sync_status(
            usage_point_id, "max_power", DataGranularity.DAILY
        )

        # [start_date, end_date[ avec end_date = today : J-1 inclus (Enedis refuse une fin à demain)
        end_date = date.today()
        start_date = await self._sync_start(
            usage_point_id, "consumption", end_date - timedelta(days=MAX_DAILY_DAYS), end_date
        )

        result = await self.db.execute(
            union(
                select(MaxPowerData.date).where(
                    and_(
                        MaxPowerData.usage_point_id == usage_point_id,
                        MaxPowerData.date >= start_date,
                        MaxPowerData.date < end_date,
                    )
                ),
                # Trous Enedis confirmés (MED-191)
                self._confirmed_empty_days(usage_point_id, "max_power", start_date, end_date),
            )
        )
        existing_dates = {row[0] for row in result.fetchall()}
        missing_ranges = _missing_ranges(
            start_date, end_date, existing_dates, self._force_refresh_from(sync_status, start_date, end_date)
        )

        if not missing_ranges:
            logger.debug(f"[SYNC] max_power pour {usage_point_id}: aucune donnée manquante")
            await self._lock_shared_pdl()
            sync_status.status = SyncStatusType.SUCCESS
            sync_status.error_message = None
            sync_status.next_sync_at = self._next_planned_sync_at()
            await self.db.commit()
            return 0

        await self._lock_shared_pdl()
        sync_status.status = SyncStatusType.RUNNING
        sync_status.last_sync_at = datetime.now(UTC)
        await self.db.commit()

        total_synced = 0
        rate_limit_error: RateLimitExceededError | None = None
        # Refus de budget sur l'historique seul (MED-243) : la mesure reste à jour, la reprise est reportée
        deferred_error: RateLimitExceededError | None = None
        deferred_message: str | None = None
        gateway_error: Exception | None = None
        errors: list[str] = []

        # Du plus récent au plus ancien (MED-190) : J-1 passe avant un refus de l'historique
        for current_start, current_end in _recent_first_chunks(missing_ranges, 365):
            if rate_limit_error or deferred_error or gateway_error:
                break
            try:
                response = await self._fetch_with_short_retry(
                    usage_point_id, "max_power", self.adapter.get_consumption_max_power,
                    current_start.isoformat(), current_end.isoformat(),
                )
                records = parse_max_power_points(response, usage_point_id)
                if records:
                    await self._lock_shared_pdl()
                    await LocalDataService(self.db).save_max_power(records)
                    total_synced += len(records)
                elif _confirmed_empty(response):
                    await self._remember_empty_days(usage_point_id, "max_power", current_start, current_end)
            except RateLimitExceededError as e:
                await self.db.rollback()
                await self._check_shared_pdl()
                await self.db.refresh(sync_status)
                if _is_deferred_history(e, current_end, end_date):
                    deferred_error = e
                    deferred_message = _deferred_history_message(e, current_start, current_end)
                    logger.info(f"[SYNC] max_power pour {usage_point_id} : {deferred_message}")
                    break
                rate_limit_error = e
                logger.warning(
                    f"[SYNC] Quota Enedis/passerelle atteint pour {usage_point_id} (max_power) : {e}. "
                    f"Reprise programmée à {(e.retry_at or _next_midnight_utc()).isoformat()}."
                )
                errors.append(str(e))
                break
            except Exception as e:
                await self.db.rollback()
                await self._check_shared_pdl()
                await self.db.refresh(sync_status)
                logger.warning(
                    f"[SYNC] Erreur fetch max_power pour {usage_point_id} "
                    f"({current_start} - {current_end}): {_error_text(e)}"
                )
                errors.append(_error_text(e))
                if _is_gateway_unavailable(e):
                    # Passerelle indisponible : les années suivantes échoueraient pareil (MED-153)
                    gateway_error = e
                    break

        await self._lock_shared_pdl()
        if rate_limit_error:
            sync_status.status = SyncStatusType.FAILED if total_synced == 0 else SyncStatusType.PARTIAL
            sync_status.error_message = str(rate_limit_error)
            sync_status.next_sync_at = rate_limit_error.retry_at or _next_midnight_utc()
        else:
            if gateway_error:
                sync_status.status = SyncStatusType.FAILED if total_synced == 0 else SyncStatusType.PARTIAL
            else:
                sync_status.status = SyncStatusType.PARTIAL if errors else SyncStatusType.SUCCESS
            sync_status.error_message = "; ".join([*errors[:5], *([deferred_message] if deferred_message else [])]) or None
            # Refus différé compris : le prochain essai est le passage planifié suivant, pas retry_at
            sync_status.next_sync_at = self._next_planned_sync_at()

        sync_status.error_count = (sync_status.error_count or 0) + len(errors)
        sync_status.records_synced_last_run = total_synced
        sync_status.total_records = (sync_status.total_records or 0) + total_synced
        if total_synced > 0:
            bounds = await self.db.execute(
                select(func.min(MaxPowerData.date), func.max(MaxPowerData.date)).where(
                    MaxPowerData.usage_point_id == usage_point_id
                )
            )
            sync_status.oldest_data_date, sync_status.newest_data_date = bounds.one()
        await self.db.commit()

        logger.info(f"[SYNC] max_power pour {usage_point_id}: {total_synced} jours synchronisés")
        if rate_limit_error:
            # sync_pdl arrête alors les types suivants du PDL
            raise rate_limit_error
        if gateway_error:
            # Statut déjà enregistré : sync_pdl le range en « error: » plutôt qu'en « synced 0 days » (MED-153)
            raise gateway_error
        if deferred_error:
            # Inchangé pour sync_pdl : « deferred: », le PDL continue (MED-131, MED-190)
            raise deferred_error
        return total_synced

    async def _sync_energy_data(
        self,
        usage_point_id: str,
        data_type: str,
        granularity: DataGranularity,
        max_days: int,
        fetch_func: Any,
        model_class: type[ConsumptionData | ProductionData],
    ) -> int:
        """Generic method to sync energy data (consumption or production)

        Stratégie local-first : détecte les trous dans la base locale
        et ne fetch que les plages manquantes depuis la passerelle.

        Args:
            usage_point_id: PDL number
            data_type: 'consumption' or 'production'
            granularity: DAILY or DETAILED
            max_days: Maximum number of days to fetch
            fetch_func: API function to call
            model_class: SQLAlchemy model class

        Returns:
            Number of records synced
        """
        # Get or create sync status
        sync_status = await self._get_or_create_sync_status(
            usage_point_id, data_type, granularity
        )

        # Plage totale [start_date, end_date[ avec end_date = today : J-1 inclus
        end_date = date.today()
        start_date = await self._sync_start(usage_point_id, data_type, end_date - timedelta(days=max_days), end_date)

        # Courbe de charge non souscrite avant une date (ADAM-ERR0191, mémorisé) : ne pas redemander avant
        no_service_before = (
            _no_service_before(sync_status, datetime.now(UTC)) if granularity == DataGranularity.DETAILED else None
        )
        if no_service_before and no_service_before > start_date:
            start_date = min(no_service_before, end_date)

        # Détecter les trous dans la base locale (et redemander J-2/J-1 en quotidien, corrigés par Enedis)
        force_refresh_from = (
            self._force_refresh_from(sync_status, start_date, end_date)
            if granularity == DataGranularity.DAILY and await self._daily_upsert_is_effective()
            else None
        )
        missing_ranges = await self._find_missing_ranges(
            model_class, usage_point_id, start_date, end_date, granularity, force_refresh_from
        )

        if not missing_ranges:
            logger.debug(
                f"[SYNC] {data_type}/{granularity.value} complet pour {usage_point_id}, "
                f"aucune donnée manquante"
            )
            await self._lock_shared_pdl()
            sync_status.status = SyncStatusType.SUCCESS
            if not no_service_before:
                # La mémoire ADAM-ERR0191 (NO_SERVICE_MARKER) vit dans ce message : la garder (MED-122)
                sync_status.error_message = None
            sync_status.next_sync_at = self._next_planned_sync_at()
            await self.db.commit()
            return 0

        logger.info(
            f"[SYNC] {data_type}/{granularity.value} pour {usage_point_id}: "
            f"{len(missing_ranges)} plage(s) manquante(s) détectée(s)"
        )

        # Update sync status to running
        await self._lock_shared_pdl()
        sync_status.status = SyncStatusType.RUNNING
        sync_status.last_sync_at = datetime.now(UTC)
        await self.db.commit()

        total_synced = 0
        errors = []
        # Clé du bilan de sync_pdl (consumption_daily, production_detail…) pour le réessai après refus bref
        measure = f"{data_type}_{'daily' if granularity == DataGranularity.DAILY else 'detail'}"
        rate_limit_error: RateLimitExceededError | None = None
        # Refus de budget sur l'historique seul (MED-243) : la mesure reste à jour, la reprise est reportée
        deferred_error: RateLimitExceededError | None = None
        deferred_message: str | None = None
        gateway_error: Exception | None = None

        try:
            chunk_size = 7 if granularity == DataGranularity.DETAILED else 365

            # Du plus récent au plus ancien : les jours récents passent avant un refus de l'historique (budget de la
            # passerelle, MED-190), une courbe souscrite récemment arrive d'abord, et la première semaine sans
            # service (ADAM-ERR0191) arrête la remontée vers le passé
            chunks = _recent_first_chunks(missing_ranges, chunk_size)

            for current_start, current_end in chunks:
                try:
                    response = await self._fetch_with_short_retry(
                        usage_point_id, measure, fetch_func, current_start.isoformat(), current_end.isoformat()
                    )

                    if isinstance(response, dict) and (
                        response.get("success") is False or response.get("data") is None
                    ):
                        logger.warning(
                            f"[SYNC] Passerelle sans données pour {usage_point_id} "
                            f"({current_start} - {current_end}): error={response.get('error')}"
                        )

                    if granularity == DataGranularity.DETAILED and _is_no_service(response):
                        # Aucune courbe de charge souscrite jusqu'à cette semaine : les semaines plus
                        # anciennes ne le sont pas non plus, inutile de les demander
                        no_service_before = current_end
                        sync_status.last_error_at = datetime.now(UTC)
                        logger.warning(
                            f"[SYNC] {data_type}/{granularity.value} pour {usage_point_id} : courbe de charge "
                            f"non souscrite chez Enedis avant le {current_end} ({NO_SERVICE_CODE}). "
                            f"Semaines antérieures ignorées pendant {NO_SERVICE_RETRY.days} jours."
                        )
                        break

                    # Parse and store data
                    records = self._parse_meter_reading(
                        response, usage_point_id, granularity
                    )
                    if records:
                        await self._lock_shared_pdl()
                        await self._upsert_energy_records(records, model_class)
                        total_synced += len(records)
                    elif granularity == DataGranularity.DAILY and _confirmed_empty(response):
                        await self._remember_empty_days(usage_point_id, data_type, current_start, current_end)

                except RateLimitExceededError as e:
                    await self.db.rollback()
                    await self._check_shared_pdl()
                    # Le rollback expire sync_status : le relire avant d'en lire error_count (MissingGreenlet sinon)
                    await self.db.refresh(sync_status)
                    if _is_deferred_history(e, current_end, end_date):
                        deferred_error = e
                        deferred_message = _deferred_history_message(e, current_start, current_end)
                        logger.info(
                            f"[SYNC] {data_type}/{granularity.value} pour {usage_point_id} : {deferred_message}"
                        )
                        break
                    rate_limit_error = e
                    logger.warning(
                        f"[SYNC] Quota Enedis/passerelle atteint pour {usage_point_id} "
                        f"({data_type}/{granularity.value}) : {e}. Reprise programmée à {(e.retry_at or _next_midnight_utc()).isoformat()}."
                    )
                    errors.append(str(e))
                    break
                except Exception as e:
                    await self.db.rollback()
                    await self._check_shared_pdl()
                    await self.db.refresh(sync_status)
                    logger.warning(
                        f"[SYNC] Erreur fetch {data_type}/{granularity.value} "
                        f"pour {usage_point_id} ({current_start} - {current_end}): {_error_text(e)}"
                    )
                    errors.append(_error_text(e))
                    if _is_gateway_unavailable(e):
                        # Passerelle indisponible (5xx, timeout) : les chunks suivants échoueraient pareil
                        # et allongeraient le passage, que le verrou ferait sauter au cron suivant (MED-153)
                        gateway_error = e
                        break

            # Update sync status
            await self._lock_shared_pdl()
            if rate_limit_error:
                sync_status.status = SyncStatusType.FAILED if total_synced == 0 else SyncStatusType.PARTIAL
                sync_status.error_message = str(rate_limit_error)
                sync_status.next_sync_at = rate_limit_error.retry_at or _next_midnight_utc()
            elif gateway_error:
                sync_status.status = SyncStatusType.FAILED if total_synced == 0 else SyncStatusType.PARTIAL
                sync_status.error_message = "; ".join(errors[:5])
                sync_status.next_sync_at = self._next_planned_sync_at()
            elif errors:
                sync_status.status = SyncStatusType.PARTIAL
                sync_status.error_message = "; ".join(errors[:5])
                sync_status.next_sync_at = self._next_planned_sync_at()
            else:
                sync_status.status = SyncStatusType.SUCCESS
                sync_status.error_message = None
                sync_status.next_sync_at = self._next_planned_sync_at()
            if deferred_error:
                # Exclut quota et panne (break au premier refus) : statut SUCCESS, ou PARTIAL d'une erreur antérieure ;
                # next_sync_at reste le passage planifié suivant, qui retentera l'historique
                sync_status.error_message = "; ".join([*errors[:5], deferred_message or ""])
            if no_service_before:
                # Mémorisé dans le message (pas de migration) ; last_error_at date la constatation
                sync_status.error_message = f"{NO_SERVICE_MARKER}{no_service_before.isoformat()}" + (
                    f" ; {sync_status.error_message}" if sync_status.error_message else ""
                )

            sync_status.error_count = (sync_status.error_count or 0) + len(errors)
            sync_status.records_synced_last_run = total_synced
            sync_status.total_records = (sync_status.total_records or 0) + total_synced

            if total_synced > 0:
                # Bornes réelles en base, pas la plage demandée
                bounds = await self.db.execute(
                    select(func.min(model_class.date), func.max(model_class.date)).where(
                        and_(
                            model_class.usage_point_id == usage_point_id,
                            model_class.granularity == granularity,
                        )
                    )
                )
                sync_status.oldest_data_date, sync_status.newest_data_date = bounds.one()

            await self.db.commit()

            logger.info(
                f"[SYNC] {data_type}/{granularity.value} pour {usage_point_id}: "
                f"{total_synced} enregistrements synchronisés"
            )

        except Exception as e:
            await self.db.rollback()
            await self._lock_shared_pdl()
            await self.db.refresh(sync_status)
            sync_status.status = SyncStatusType.FAILED
            sync_status.error_message = _error_text(e)
            sync_status.error_count = (sync_status.error_count or 0) + 1
            sync_status.last_error_at = datetime.now(UTC)
            await self.db.commit()
            raise

        if rate_limit_error:
            # Relancée hors du try : le statut est déjà enregistré, sync_pdl arrête les types suivants
            raise rate_limit_error
        if gateway_error:
            # Statut déjà enregistré : sync_pdl le range en « error: », le bilan de sync_all n'est plus un succès (MED-153)
            raise gateway_error
        if deferred_error:
            # Inchangé pour sync_pdl : « deferred: », le PDL continue (MED-131, MED-190)
            raise deferred_error
        return total_synced

    def _parse_meter_reading(
        self,
        response: dict[str, Any],
        usage_point_id: str,
        granularity: DataGranularity,
    ) -> list[dict[str, Any]]:
        """Parse meter reading response into records (Data Connect 2026 or v5, APIResponse wrapper or not)"""
        return parse_energy_points(extract_points(_unwrap(response)), usage_point_id, granularity)

    async def _upsert_energy_records(
        self,
        records: list[dict[str, Any]],
        model_class: type[ConsumptionData | ProductionData],
    ) -> None:
        """Upsert energy records using ON CONFLICT (PostgreSQL or SQLite)"""
        await upsert_energy_records(self.db, records, model_class)

    async def _get_or_create_sync_status(
        self,
        usage_point_id: str,
        data_type: str,
        granularity: DataGranularity,
    ) -> SyncStatus:
        """Get or create sync status for a PDL/data type/granularity combo"""
        stmt = select(SyncStatus).where(
            SyncStatus.usage_point_id == usage_point_id,
            SyncStatus.data_type == data_type,
            SyncStatus.granularity == granularity,
        )
        result = await self.db.execute(stmt)
        sync_status = result.scalar_one_or_none()

        if not sync_status:
            await self._lock_shared_pdl()
            sync_status = SyncStatus(
                usage_point_id=usage_point_id,
                data_type=data_type,
                granularity=granularity,
                status=SyncStatusType.PENDING,
            )
            self.db.add(sync_status)
            await self.db.commit()
            await self.db.refresh(sync_status)

        return sync_status

    async def get_sync_status_all(self) -> list[dict[str, Any]]:
        """Get sync status for all PDLs

        Returns:
            List of sync status dicts grouped by PDL
        """
        stmt = select(SyncStatus).order_by(SyncStatus.usage_point_id)
        result = await self.db.execute(stmt)
        statuses = result.scalars().all()

        # Group by PDL
        by_pdl: dict[str, dict[str, Any]] = {}
        for status in statuses:
            if status.usage_point_id not in by_pdl:
                by_pdl[status.usage_point_id] = {
                    "usage_point_id": status.usage_point_id,
                    "sync_types": {},
                }

            key = f"{status.data_type}_{status.granularity.value}"
            by_pdl[status.usage_point_id]["sync_types"][key] = {
                "status": status.status.value,
                "last_sync_at": status.last_sync_at.isoformat() if status.last_sync_at else None,
                "next_sync_at": status.next_sync_at.isoformat() if status.next_sync_at else None,
                "oldest_data_date": status.oldest_data_date.isoformat() if status.oldest_data_date else None,
                "newest_data_date": status.newest_data_date.isoformat() if status.newest_data_date else None,
                "total_records": status.total_records,
                "error_message": status.error_message,
            }

        return list(by_pdl.values())

    # =========================================================================
    # Energy Providers & Offers Sync
    # =========================================================================

    async def sync_energy_providers(self) -> dict[str, Any]:
        """Sync energy providers from remote MyElectricalData gateway

        Full mirror sync: creates, updates, and DELETES local providers to match remote.

        Returns:
            Dict with sync results (created, updated, unchanged, deleted counts)
        """
        logger.info("[SYNC] Syncing energy providers from remote gateway...")
        result: dict[str, Any] = {
            "created": 0,
            "updated": 0,
            "unchanged": 0,
            "deleted": 0,
            "errors": [],
        }

        try:
            response = await self.adapter.get_energy_providers()
            remote_providers = response.get("data", [])

            if not remote_providers and response.get("success") is False:
                logger.warning("[SYNC] Failed to get providers from remote gateway")
                result["errors"].append("Failed to get providers from remote gateway")
                return result

            logger.info(f"[SYNC] Found {len(remote_providers)} providers in remote gateway")

            # Track synced provider names to detect deletions
            synced_provider_names: set[str] = set()

            for remote_provider in remote_providers:
                provider_name = remote_provider.get("name", "?")
                try:
                    provider_id = remote_provider.get("id")

                    if not provider_id or not provider_name:
                        continue

                    synced_provider_names.add(provider_name)

                    # Check if provider exists locally by NAME (unique constraint)
                    existing = await self.db.execute(
                        select(EnergyProvider).where(EnergyProvider.name == provider_name)
                    )
                    existing_provider = existing.scalar_one_or_none()

                    if existing_provider:
                        # Update existing provider (keep local ID)
                        changed = False
                        if existing_provider.logo_url != remote_provider.get("logo_url"):
                            existing_provider.logo_url = remote_provider.get("logo_url")
                            changed = True
                        if existing_provider.website != remote_provider.get("website"):
                            existing_provider.website = remote_provider.get("website")
                            changed = True

                        if changed:
                            result["updated"] += 1
                            logger.debug(f"[SYNC] Updated provider: {provider_name}")
                        else:
                            result["unchanged"] += 1
                    else:
                        # Savepoint pour isoler l'insertion
                        async with self.db.begin_nested():
                            new_provider = EnergyProvider(
                                id=provider_id,
                                name=provider_name,
                                logo_url=remote_provider.get("logo_url"),
                                website=remote_provider.get("website"),
                                is_active=True,
                            )
                            self.db.add(new_provider)
                        result["created"] += 1
                        logger.info(f"[SYNC] Created provider: {provider_name}")

                except Exception as e:
                    logger.warning(f"[SYNC] Error syncing provider {provider_name}: {e}")
                    result["errors"].append(str(e))

            # Delete local providers that no longer exist on remote
            local_providers_result = await self.db.execute(select(EnergyProvider))
            local_providers = local_providers_result.scalars().all()

            for local_provider in local_providers:
                # Le fournisseur des prix saisis à la main n'existe que localement
                if is_custom_provider(local_provider.id):
                    continue
                if local_provider.name not in synced_provider_names:
                    # Delete associated offers first (cascade)
                    await self.db.execute(
                        EnergyOffer.__table__.delete().where(
                            EnergyOffer.provider_id == local_provider.id
                        )
                    )
                    await self.db.delete(local_provider)
                    result["deleted"] += 1
                    logger.info(f"[SYNC] Deleted provider: {local_provider.name}")

            await self.db.commit()
            logger.info(
                f"[SYNC] Providers sync complete: "
                f"{result['created']} created, {result['updated']} updated, "
                f"{result['unchanged']} unchanged, {result['deleted']} deleted"
            )

        except Exception as e:
            await self.db.rollback()
            logger.error(f"[SYNC] Failed to sync providers: {e}")
            result["errors"].append(str(e))

        return result

    async def sync_energy_offers(self) -> dict[str, Any]:
        """Sync energy offers from remote MyElectricalData gateway

        Full mirror sync: creates, updates, and DELETES local offers to match remote.
        Les offres inactives ou expirées sont aussi synchronisées (include_history) : elles restent
        sélectionnables (« Afficher les offres obsolètes ») et une offre choisie qui devient obsolète
        côté passerelle n'est plus supprimée localement, ce qui effaçait la sélection du PDL.

        Returns:
            Dict with sync results (created, updated, unchanged, deleted counts)
        """
        logger.info("[SYNC] Syncing energy offers from remote gateway...")
        result: dict[str, Any] = {
            "created": 0,
            "updated": 0,
            "unchanged": 0,
            "deleted": 0,
            "errors": [],
        }

        try:
            response = await self.adapter.get_energy_offers(include_history=True)
            remote_offers = response.get("data", [])

            if not remote_offers and response.get("success") is False:
                logger.warning("[SYNC] Failed to get offers from remote gateway")
                result["errors"].append("Failed to get offers from remote gateway")
                return result

            logger.info(f"[SYNC] Found {len(remote_offers)} offers in remote gateway")

            # Build mapping from remote provider_id to local provider_id via provider name
            # This is needed because local providers have different IDs than remote ones
            remote_to_local_provider: dict[str, str] = {}
            remote_providers_response = await self.adapter.get_energy_providers()
            remote_providers = remote_providers_response.get("data", [])
            for rp in remote_providers:
                remote_id = rp.get("id")
                remote_name = rp.get("name")
                if remote_id and remote_name:
                    # Find local provider with same name
                    local_result = await self.db.execute(
                        select(EnergyProvider.id).where(EnergyProvider.name == remote_name)
                    )
                    local_id = local_result.scalar_one_or_none()
                    if local_id:
                        remote_to_local_provider[remote_id] = local_id

            # Get ALL existing offer IDs (not just active) to detect deletions,
            # sauf les offres aux prix saisis à la main, qui n'existent que localement
            existing_result = await self.db.execute(
                select(EnergyOffer.id).where(EnergyOffer.provider_id != CUSTOM_PROVIDER_ID)
            )
            existing_offer_ids = set(row[0] for row in existing_result.all())
            synced_offer_ids: set[str] = set()

            for remote_offer in remote_offers:
                offer_name = remote_offer.get("name", "?")
                try:
                    offer_id = remote_offer.get("id")
                    remote_provider_id = remote_offer.get("provider_id")

                    if not offer_id or not offer_name or not remote_provider_id:
                        continue

                    # Map remote provider_id to local provider_id
                    local_provider_id = remote_to_local_provider.get(remote_provider_id)
                    if not local_provider_id:
                        logger.warning(f"[SYNC] No local provider found for offer {offer_name}, skipping")
                        continue

                    synced_offer_ids.add(offer_id)

                    # Check if offer exists locally
                    existing = await self.db.execute(
                        select(EnergyOffer).where(EnergyOffer.id == offer_id)
                    )
                    existing_offer = existing.scalar_one_or_none()

                    if existing_offer:
                        # Update existing offer (including provider_id mapping)
                        existing_offer.provider_id = local_provider_id
                        changed = self._update_offer_fields(existing_offer, remote_offer)
                        if changed:
                            result["updated"] += 1
                            logger.debug(f"[SYNC] Updated offer: {offer_name}")
                        else:
                            result["unchanged"] += 1
                    else:
                        # Savepoint pour isoler l'insertion et permettre un rollback partiel
                        async with self.db.begin_nested():
                            new_offer = self._create_offer_from_remote(remote_offer, local_provider_id)
                            self.db.add(new_offer)
                        result["created"] += 1
                        logger.info(f"[SYNC] Created offer: {offer_name}")

                except Exception as e:
                    logger.warning(f"[SYNC] Error syncing offer {offer_name}: {e}")
                    result["errors"].append(str(e))

            # DELETE offers that no longer exist in remote (full mirror)
            offers_to_delete = existing_offer_ids - synced_offer_ids
            for offer_id in offers_to_delete:
                try:
                    offer_result = await self.db.execute(
                        select(EnergyOffer).where(EnergyOffer.id == offer_id)
                    )
                    offer = offer_result.scalar_one_or_none()
                    if offer:
                        await self.db.delete(offer)
                        result["deleted"] += 1
                        logger.info(f"[SYNC] Deleted offer: {offer.name}")
                except Exception as e:
                    logger.error(f"[SYNC] Error deleting offer {offer_id}: {e}")

            await self.db.commit()
            logger.info(
                f"[SYNC] Offers sync complete: "
                f"{result['created']} created, {result['updated']} updated, "
                f"{result['unchanged']} unchanged, {result['deleted']} deleted"
            )

        except Exception as e:
            await self.db.rollback()
            logger.error(f"[SYNC] Failed to sync offers: {e}")
            result["errors"].append(str(e))

        return result

    def _update_offer_fields(self, offer: EnergyOffer, remote_data: dict[str, Any]) -> bool:
        """Update offer fields from remote data

        Args:
            offer: Existing EnergyOffer object
            remote_data: Remote offer data

        Returns:
            True if any field was changed
        """
        changed = False

        # Text fields
        if offer.name != remote_data.get("name"):
            offer.name = remote_data.get("name", offer.name)
            changed = True
        if offer.offer_type != remote_data.get("offer_type"):
            offer.offer_type = remote_data.get("offer_type", offer.offer_type)
            changed = True
        if offer.description != remote_data.get("description"):
            offer.description = remote_data.get("description")
            changed = True
        if offer.offer_url != remote_data.get("offer_url"):
            offer.offer_url = remote_data.get("offer_url")
            changed = True

        # Numeric fields (convert to Decimal for comparison)
        price_fields = [
            "subscription_price", "base_price", "hc_price", "hp_price",
            "base_price_weekend", "hp_price_weekend", "hc_price_weekend",
            "tempo_blue_hc", "tempo_blue_hp", "tempo_white_hc", "tempo_white_hp",
            "tempo_red_hc", "tempo_red_hp", "ejp_normal", "ejp_peak",
            "hc_price_winter", "hp_price_winter", "hc_price_summer", "hp_price_summer",
            "peak_day_price",
        ]
        prices_changed = False
        for field in price_fields:
            remote_value = remote_data.get(field)
            current_value = getattr(offer, field)
            # Compare as floats to handle Decimal vs float
            if remote_value is not None:
                if current_value is None or float(current_value) != float(remote_value):
                    setattr(offer, field, remote_value)
                    changed = prices_changed = True
            elif current_value is not None:
                setattr(offer, field, None)
                changed = prices_changed = True

        # Integer fields
        if offer.power_kva != remote_data.get("power_kva"):
            offer.power_kva = remote_data.get("power_kva")
            changed = True

        # JSON fields
        if offer.hc_schedules != remote_data.get("hc_schedules"):
            offer.hc_schedules = remote_data.get("hc_schedules")
            changed = True

        # Boolean fields
        remote_is_active = remote_data.get("is_active", True)
        if offer.is_active != remote_is_active:
            offer.is_active = remote_is_active
            changed = True

        # Datetime fields
        if remote_data.get("price_updated_at"):
            try:
                remote_date = datetime.fromisoformat(remote_data["price_updated_at"].replace("Z", "+00:00"))
                if offer.price_updated_at != remote_date:
                    offer.price_updated_at = remote_date
                    changed = True
            except (ValueError, TypeError):
                pass

        # Période de validité : une date nulle côté passerelle s'efface ici aussi (offre rouverte, historique
        # retiré) ; un champ absent de la réponse ou illisible laisse la date locale (MED-284)
        for field in ("valid_from", "valid_to"):
            if field not in remote_data:
                continue
            remote_value = remote_data[field]
            try:
                remote_date = datetime.fromisoformat(remote_value.replace("Z", "+00:00")) if remote_value else None
            except (ValueError, TypeError, AttributeError):
                continue
            if getattr(offer, field) != remote_date:
                setattr(offer, field, remote_date)
                changed = True

        # Source des prix (MED-300) : une passerelle plus ancienne ne l'envoie pas, la valeur locale reste tant
        # que les prix ne changent pas ; un prix changé ne garde rien de l'ancienne lecture
        source = self._remote_source(remote_data)
        if prices_changed:
            source = dict.fromkeys(("source_url", "source_read_on", "source_sha256")) | source
        for field, value in source.items():
            if getattr(offer, field) != value:
                setattr(offer, field, value)
                changed = True

        return changed

    @staticmethod
    def _remote_source(remote_data: dict[str, Any]) -> dict[str, Any]:
        """Champs de source présents et lisibles dans l'offre reçue ; null = source effacée"""
        source = {field: remote_data[field] for field in ("source_url", "source_sha256") if field in remote_data}
        if "source_read_on" in remote_data:
            read_on = remote_data["source_read_on"]
            try:
                source["source_read_on"] = date.fromisoformat(read_on) if read_on else None
            except (ValueError, TypeError):
                pass
        return source

    def _create_offer_from_remote(
        self, remote_data: dict[str, Any], local_provider_id: str | None = None
    ) -> EnergyOffer:
        """Create a new EnergyOffer from remote data

        Args:
            remote_data: Remote offer data
            local_provider_id: Local provider ID (if different from remote)

        Returns:
            New EnergyOffer object
        """
        # Parse datetime fields
        price_updated_at = None
        if remote_data.get("price_updated_at"):
            try:
                price_updated_at = datetime.fromisoformat(
                    remote_data["price_updated_at"].replace("Z", "+00:00")
                )
            except (ValueError, TypeError):
                pass

        valid_from = None
        if remote_data.get("valid_from"):
            try:
                valid_from = datetime.fromisoformat(
                    remote_data["valid_from"].replace("Z", "+00:00")
                )
            except (ValueError, TypeError):
                pass

        valid_to = None
        if remote_data.get("valid_to"):
            try:
                valid_to = datetime.fromisoformat(
                    remote_data["valid_to"].replace("Z", "+00:00")
                )
            except (ValueError, TypeError):
                pass

        return EnergyOffer(
            id=remote_data["id"],
            provider_id=local_provider_id or remote_data["provider_id"],
            name=remote_data["name"],
            offer_type=remote_data["offer_type"],
            description=remote_data.get("description"),
            subscription_price=remote_data.get("subscription_price", 0),
            base_price=remote_data.get("base_price"),
            hc_price=remote_data.get("hc_price"),
            hp_price=remote_data.get("hp_price"),
            base_price_weekend=remote_data.get("base_price_weekend"),
            hp_price_weekend=remote_data.get("hp_price_weekend"),
            hc_price_weekend=remote_data.get("hc_price_weekend"),
            tempo_blue_hc=remote_data.get("tempo_blue_hc"),
            tempo_blue_hp=remote_data.get("tempo_blue_hp"),
            tempo_white_hc=remote_data.get("tempo_white_hc"),
            tempo_white_hp=remote_data.get("tempo_white_hp"),
            tempo_red_hc=remote_data.get("tempo_red_hc"),
            tempo_red_hp=remote_data.get("tempo_red_hp"),
            ejp_normal=remote_data.get("ejp_normal"),
            ejp_peak=remote_data.get("ejp_peak"),
            hc_price_winter=remote_data.get("hc_price_winter"),
            hp_price_winter=remote_data.get("hp_price_winter"),
            hc_price_summer=remote_data.get("hc_price_summer"),
            hp_price_summer=remote_data.get("hp_price_summer"),
            peak_day_price=remote_data.get("peak_day_price"),
            hc_schedules=remote_data.get("hc_schedules"),
            power_kva=remote_data.get("power_kva"),
            price_updated_at=price_updated_at,
            valid_from=valid_from,
            valid_to=valid_to,
            offer_url=remote_data.get("offer_url"),
            is_active=remote_data.get("is_active", True),
            **self._remote_source(remote_data),
        )

    # =========================================================================
    # EcoWatt Sync
    # =========================================================================

    async def sync_ecowatt(self) -> dict[str, Any]:
        """Synchronise les signaux EcoWatt depuis la passerelle

        Même schéma que sync_tempo (issue #263, MED-208) : on précharge la table en un seul SELECT,
        on compare en mémoire et on n'écrit que les signaux nouveaux ou changés. Aucune requête dans
        la boucle, donc aucun autoflush : la transaction d'écriture SQLite ne s'ouvre qu'au commit
        final, et un passage sur des données identiques n'écrit rien.

        Returns:
            Dict with sync results (created, updated, unchanged counts)
        """
        logger.info("[SYNC] Syncing EcoWatt data from remote gateway...")
        result: dict[str, Any] = {
            "created": 0,
            "updated": 0,
            "unchanged": 0,
            "errors": [],
        }

        try:
            # Update sync tracker (commite seul : aucun verrou tenu pendant l'appel réseau)
            await self._update_sync_tracker("ecowatt_client")
            # Fetch EcoWatt forecast (includes current day + future days)
            response = await self.adapter.get_ecowatt_forecast()

            # Handle different response formats
            if response.get("success") and response.get("data"):
                signals = response["data"]
            elif isinstance(response.get("data"), list):
                signals = response["data"]
            else:
                # Try to get from root if it's a list directly
                signals = response if isinstance(response, list) else []

            if not signals:
                logger.warning("[SYNC] No EcoWatt data received from remote gateway")
                result["errors"].append("No EcoWatt data received")
                return result

            logger.info(f"[SYNC] Received {len(signals)} EcoWatt signals from remote gateway")

            # Un seul SELECT : la boucle ne fait plus aucune requête (pas d'autoflush signal par signal)
            rows = (await self.db.execute(select(EcoWatt))).scalars().all()
            known: dict[datetime, EcoWatt] = {row.periode: row for row in rows}  # type: ignore[misc]

            for signal in signals:
                try:
                    periode_str = signal.get("periode")
                    if not periode_str:
                        continue

                    # Clé inchangée : le fuseau est RETIRÉ, pas converti en UTC. La « corriger »
                    # décalerait la clé des lignes existantes (INSERT refusé par unique_ecowatt_periode).
                    if isinstance(periode_str, str):
                        periode_aware = datetime.fromisoformat(periode_str.replace("Z", "+00:00"))
                        periode = periode_aware.replace(tzinfo=None)
                    else:
                        periode = periode_str.replace(tzinfo=None) if hasattr(periode_str, 'replace') else periode_str

                    # generation_datetime n'est comparé que s'il est fourni : le repli utcnow()
                    # ne sert qu'à la création (sinon chaque passage marquerait tout comme changé)
                    gen_dt_str = signal.get("generation_datetime")
                    generation_datetime: datetime | None
                    if isinstance(gen_dt_str, str):
                        generation_datetime = datetime.fromisoformat(
                            gen_dt_str.replace("Z", "+00:00")
                        ).replace(tzinfo=None)
                    elif gen_dt_str and hasattr(gen_dt_str, 'replace'):
                        generation_datetime = gen_dt_str.replace(tzinfo=None)
                    else:
                        generation_datetime = None

                    # 24 valeurs horaires : complétées par des zéros puis coupées à 24
                    values = list(signal.get("values") or [])
                    if len(values) < 24:
                        values = values + [0] * (24 - len(values))
                    values = values[:24]

                    fields: dict[str, Any] = {
                        "dvalue": signal.get("dvalue", 1),
                        "message": signal.get("message"),
                        "values": values,
                        "hdebut": signal.get("hdebut", 0),
                        "hfin": signal.get("hfin", 23),
                    }
                    if generation_datetime is not None:
                        fields["generation_datetime"] = generation_datetime

                    existing = known.get(periode)
                    if existing is None:
                        new_signal = EcoWatt(
                            generation_datetime=generation_datetime or datetime.utcnow(),
                            periode=periode,
                            pas=signal.get("pas", 60),
                            **{k: v for k, v in fields.items() if k != "generation_datetime"},
                        )
                        self.db.add(new_signal)
                        # Une periode répétée dans la réponse devient une mise à jour, pas un 2e INSERT
                        known[periode] = new_signal
                        result["created"] += 1
                        logger.info(f"[SYNC] Created EcoWatt signal for {periode.date()}")
                        continue

                    # updated_at suit seul par son onupdate quand une colonne change vraiment
                    changed = False
                    for name, value in fields.items():
                        if getattr(existing, name) != value:
                            setattr(existing, name, value)
                            changed = True
                    result["updated" if changed else "unchanged"] += 1
                    if changed:
                        logger.debug(f"[SYNC] Updated EcoWatt signal for {periode.date()}")

                except Exception as e:
                    logger.error(f"[SYNC] Error processing EcoWatt signal: {e}")
                    result["errors"].append(str(e))

            await self.db.commit()
            if result["created"] or result["updated"]:
                # MED-240 : /api/ecowatt/forecast est servi par un cache partagé (Valkey, facultatif côté client)
                await invalidate_forecast_cache()
            logger.info(
                f"[SYNC] EcoWatt sync complete: "
                f"{result['created']} created, {result['updated']} updated, "
                f"{result['unchanged']} unchanged"
            )

        except Exception as e:
            if _is_gateway_auth_refused(e):
                # Texte brut du 401 (« Client error '401 Unauthorized' … ») remplacé par la variable à corriger
                logger.error(f"[SYNC] {ECOWATT_GATEWAY_AUTH_REFUSED_MESSAGE}")
                result["errors"].append(ECOWATT_GATEWAY_AUTH_REFUSED_MESSAGE)
            else:
                logger.error(f"[SYNC] Failed to sync EcoWatt: {e}")
                result["errors"].append(str(e))

        return result

    # =========================================================================
    # Tempo Sync
    # =========================================================================

    async def sync_tempo(self) -> dict[str, Any]:
        """Synchronise le calendrier Tempo depuis la passerelle

        La passerelle renvoie tout l'historique (plus de 4000 jours) : on précharge la table en un
        seul SELECT et on n'écrit que les jours nouveaux ou changés. Aucune requête dans la boucle,
        donc aucun autoflush : la transaction d'écriture SQLite ne s'ouvre qu'au commit final et ne
        bloque plus les autres jobs (issue #263, « database is locked »).

        Returns:
            Dict with sync results (created, updated, unchanged counts)
        """
        logger.info("[SYNC] Syncing Tempo data from remote gateway...")
        result: dict[str, Any] = {
            "created": 0,
            "updated": 0,
            "unchanged": 0,
            "errors": [],
        }

        try:
            # Update sync tracker (commite seul : aucun verrou tenu pendant l'appel réseau)
            await self._update_sync_tracker("tempo_client")

            # Fetch Tempo calendar (current season)
            response = await self.adapter.get_tempo_calendar()

            # Handle different response formats
            if response.get("success") and response.get("data"):
                calendar_data = response["data"]
            elif isinstance(response.get("data"), list):
                calendar_data = response["data"]
            else:
                calendar_data = response.get("calendar", [])

            if not calendar_data:
                logger.warning("[SYNC] No Tempo data received from remote gateway")
                result["errors"].append("No Tempo data received")
                return result

            logger.info(f"[SYNC] Received {len(calendar_data)} Tempo days from remote gateway")

            # Un seul SELECT : la boucle ne fait plus aucune requête (pas d'autoflush jour par jour)
            rows = (await self.db.execute(select(TempoDay))).scalars().all()
            known: dict[str, TempoDay] = {str(row.id): row for row in rows}

            for day_data in calendar_data:
                try:
                    # Parse the date
                    date_str = day_data.get("date") or day_data.get("id")
                    if not date_str:
                        continue

                    # Parse date string
                    if isinstance(date_str, str):
                        if "T" in date_str:
                            # ISO format with time
                            day_date = datetime.fromisoformat(date_str.replace("Z", "+00:00"))
                        else:
                            # Just date
                            day_date = datetime.strptime(date_str[:10], "%Y-%m-%d").replace(tzinfo=UTC)
                    else:
                        day_date = date_str

                    # Get color
                    color_str = day_data.get("color", "").upper()
                    if color_str not in ["BLUE", "WHITE", "RED"]:
                        logger.warning(f"[SYNC] Invalid Tempo color: {color_str}")
                        continue

                    color = TempoColor(color_str)
                    day_id = day_date.strftime("%Y-%m-%d")

                    # Parse RTE update date if present (une date naïve est de l'UTC, comme TZDateTime)
                    rte_updated = day_data.get("rte_updated_date") or day_data.get("updated_date")
                    rte_updated_date = None
                    if rte_updated and isinstance(rte_updated, str):
                        rte_updated_date = datetime.fromisoformat(rte_updated.replace("Z", "+00:00"))
                        if rte_updated_date.tzinfo is None:
                            rte_updated_date = rte_updated_date.replace(tzinfo=UTC)

                    existing = known.get(day_id)
                    if existing is None:
                        new_day = TempoDay(
                            id=day_id,
                            date=day_date,
                            color=color,
                            rte_updated_date=rte_updated_date,
                        )
                        self.db.add(new_day)
                        # Un jour répété dans la réponse devient une mise à jour, pas un 2e INSERT
                        known[day_id] = new_day
                        result["created"] += 1
                        continue

                    # Comparaison à l'instant près (fuseaux différents, même instant = inchangé) ;
                    # updated_at suit seul par son onupdate quand une colonne change vraiment
                    changed = False
                    if existing.color != color:
                        existing.color = color
                        changed = True
                    if rte_updated_date is not None and existing.rte_updated_date != rte_updated_date:
                        existing.rte_updated_date = rte_updated_date  # type: ignore[assignment]
                        changed = True
                    result["updated" if changed else "unchanged"] += 1

                except Exception as e:
                    logger.error(f"[SYNC] Error processing Tempo day: {e}")
                    result["errors"].append(str(e))

            await self.db.commit()
            logger.info(
                f"[SYNC] Tempo sync complete: "
                f"{result['created']} created, {result['updated']} updated, "
                f"{result['unchanged']} unchanged"
            )

        except Exception as e:
            logger.error(f"[SYNC] Failed to sync Tempo: {e}")
            result["errors"].append(str(e))

        return result

    async def sync_zen_flex(self) -> dict[str, Any]:
        """Synchronise le calendrier EDF Zen Flex depuis la passerelle

        Historique local incomplet (premier passage, ou passerelle encore en rattrapage) : tout le
        calendrier est redemandé ; sinon seuls les derniers jours.
        """
        logger.info("[SYNC] Syncing Zen Flex calendar from remote gateway...")
        result: dict[str, Any] = {"created": 0, "updated": 0, "errors": []}

        try:
            await self._update_sync_tracker("zen_flex_client")

            today = paris_today()
            rows = (await self.db.execute(select(ZenFlexDay))).scalars().all()
            known: dict[str, ZenFlexDay] = {str(row.id): row for row in rows}
            past_days = sum(1 for row in rows if OFFER_START <= row.date <= today)
            complete = past_days >= (today - OFFER_START).days + 1
            start = (today - timedelta(days=7)).isoformat() if complete else None

            response = await self.adapter.get_zen_flex_calendar(start=start)
            calendar_data = response.get("data") if isinstance(response, dict) else None
            if not response.get("success") or not isinstance(calendar_data, list):
                error = response.get("error") if isinstance(response, dict) else None
                result["errors"].append(f"Réponse de la passerelle invalide : {error or response}")
                return result

            if not calendar_data and start is None:
                logger.warning("[SYNC] Calendrier Zen Flex vide sur la passerelle (rattrapage pas encore commencé ?)")

            for day_data in calendar_data:
                day_id = str(day_data.get("date") or "")[:10]
                try:
                    day = date.fromisoformat(day_id)
                    day_type = ZenFlexDayType(str(day_data.get("day_type", "")).upper())
                except ValueError:
                    logger.warning(f"[SYNC] Jour Zen Flex invalide ignoré : {day_data}")
                    continue

                existing = known.get(day_id)
                if existing is None:
                    self.db.add(ZenFlexDay(id=day_id, date=day, day_type=day_type))
                    result["created"] += 1
                elif existing.day_type != day_type:
                    existing.day_type = day_type  # type: ignore[assignment]
                    result["updated"] += 1

            await self.db.commit()
            logger.info(f"[SYNC] Zen Flex sync complete: {result['created']} created, {result['updated']} updated")

        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                logger.info("[SYNC] Zen Flex calendar not available on remote gateway (404 Not Found), skipping")
            else:
                logger.error(f"[SYNC] Failed to sync Zen Flex: {e}")
                result["errors"].append(str(e))
        except Exception as e:
            logger.error(f"[SYNC] Failed to sync Zen Flex: {e}")
            result["errors"].append(str(e))

        return result

    async def sync_ejp(self) -> dict[str, Any]:
        """Synchronise le calendrier EJP depuis la passerelle (issue #299)

        Calendrier local incomplet : tout est redemandé ; sinon les derniers jours, qu'EDF a pu corriger.
        """
        result: dict[str, Any] = {"created": 0, "updated": 0, "errors": []}
        try:
            await self._update_sync_tracker("ejp_client")

            today = paris_today()
            known: dict[str, EjpDay] = {str(row.id): row for row in (await self.db.execute(select(EjpDay))).scalars()}
            complete = not missing_ejp_days({row.date for row in known.values()}, today)  # type: ignore[misc]
            start = (today - timedelta(days=7)).isoformat() if complete else None

            response = await self.adapter.get_ejp_calendar(start=start)
            calendar_data = response.get("data") if isinstance(response, dict) else None
            if not isinstance(calendar_data, list) or not response.get("success"):
                error = response.get("error") if isinstance(response, dict) else None
                result["errors"].append(f"Réponse de la passerelle invalide : {error or response}")
                return result

            for day_data in calendar_data:
                day_id, is_peak = str(day_data.get("date") or "")[:10], day_data.get("is_peak")
                try:
                    day = date.fromisoformat(day_id)
                except ValueError:
                    day = None
                if day is None or not isinstance(is_peak, bool):
                    logger.warning(f"[SYNC] Jour EJP invalide ignoré : {day_data}")
                    continue
                existing = known.get(day_id)
                if existing is None:
                    self.db.add(EjpDay(id=day_id, date=day, is_peak=is_peak))
                    result["created"] += 1
                elif existing.is_peak != is_peak:
                    existing.is_peak = is_peak  # type: ignore[assignment]
                    result["updated"] += 1

            await self.db.commit()
            logger.info(f"[SYNC] EJP sync complete: {result['created']} created, {result['updated']} updated")

        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                logger.info("[SYNC] EJP calendar not available on remote gateway (404 Not Found), skipping")
            else:
                logger.error(f"[SYNC] Failed to sync EJP: {e}")
                result["errors"].append(str(e))
        except Exception as e:
            logger.error(f"[SYNC] Failed to sync EJP: {e}")
            result["errors"].append(str(e))

        return result

    async def sync_all_energy_data(self) -> dict[str, Any]:
        """Sync all energy providers and offers from remote gateway

        Protégé par un verrou pour éviter les exécutions concurrentes.

        Returns:
            Dict with combined sync results
        """
        if _energy_sync_lock.locked():
            logger.info("[SYNC] Sync énergie déjà en cours, requête ignorée")
            return {
                "providers": {},
                "offers": {},
                "success": True,
                "skipped": True,
            }

        async with _energy_sync_lock:
            return await self._sync_all_energy_data_impl()

    async def _sync_all_energy_data_impl(self) -> dict[str, Any]:
        """Implémentation interne de la sync énergie (protégée par verrou)."""
        logger.info("[SYNC] Starting full energy data sync...")
        result: dict[str, Any] = {
            "providers": {},
            "offers": {},
            "success": False,
        }

        try:
            # Sync providers first (offers depend on them)
            result["providers"] = await self.sync_energy_providers()

            # Then sync offers
            result["offers"] = await self.sync_energy_offers()

            result["success"] = (
                len(result["providers"].get("errors", [])) == 0 and
                len(result["offers"].get("errors", [])) == 0
            )

            logger.info(f"[SYNC] Energy data sync complete. Success: {result['success']}")

        except Exception as e:
            logger.error(f"[SYNC] Failed to sync energy data: {e}")
            result["error"] = str(e)

        return result

    async def _update_sync_tracker(self, cache_type: str) -> None:
        """Update the last sync time for a cache type

        Args:
            cache_type: The cache type key (e.g., 'tempo_client', 'ecowatt_client')
        """
        from ..models.refresh_tracker import RefreshTracker

        result = await self.db.execute(
            select(RefreshTracker).where(RefreshTracker.cache_type == cache_type)
        )
        tracker = result.scalar_one_or_none()

        if tracker:
            tracker.last_refresh = datetime.now(UTC)
        else:
            new_tracker = RefreshTracker(cache_type=cache_type, last_refresh=datetime.now(UTC))
            self.db.add(new_tracker)

        await self.db.commit()

    async def _synced_recently(self, cache_type: str, min_interval: timedelta) -> bool:
        last_sync = _normalize_utc(await self.get_sync_tracker(cache_type))
        return last_sync is not None and datetime.now(UTC) - last_sync < min_interval

    async def get_sync_tracker(self, cache_type: str) -> datetime | None:
        """Get the last sync time for a cache type

        Args:
            cache_type: The cache type key (e.g., 'tempo_client', 'ecowatt_client')

        Returns:
            Last sync datetime or None if never synced
        """
        from ..models.refresh_tracker import RefreshTracker

        result = await self.db.execute(
            select(RefreshTracker.last_refresh).where(RefreshTracker.cache_type == cache_type)
        )
        return result.scalar_one_or_none()

    # =========================================================================
    # Consumption France Sync (national data)
    # =========================================================================

    async def sync_consumption_france(self, min_interval: timedelta | None = None) -> dict[str, Any]:
        """Sync French national consumption data from remote gateway

        Fetches consumption data (REALISED, ID, D-1, D-2) and stores them
        in the local PostgreSQL database.

        Args:
            min_interval: skip the call if the last sync attempt is more recent (scheduler startup)

        Returns:
            Dict with sync results (created, updated counts)
        """
        logger.info("[SYNC] Syncing Consumption France data from remote gateway...")
        result: dict[str, Any] = {
            "created": 0,
            "updated": 0,
            "errors": [],
        }

        if min_interval is not None and await self._synced_recently("consumption_france_client", min_interval):
            logger.info(f"[SYNC] consumption_france_client synchronisé il y a moins de {min_interval}, appel ignoré")
            result["skipped"] = True
            return result

        try:
            # Update sync tracker
            await self._update_sync_tracker("consumption_france_client")

            # Fetch consumption data from gateway
            response = await self.adapter.get_consumption_france()

            # Handle response format
            if response.get("success") and response.get("data"):
                data = response["data"]
            else:
                data = response

            short_term = data.get("short_term", [])
            if not short_term:
                logger.warning("[SYNC] No Consumption France data received from remote gateway")
                result["errors"].append("No Consumption France data received")
                return result

            logger.info(f"[SYNC] Received {len(short_term)} consumption types from remote gateway")

            # Import model
            from ..models.consumption_france import ConsumptionFrance

            for type_data in short_term:
                consumption_type = type_data.get("type")
                values = type_data.get("values", [])

                for value in values:
                    try:
                        start_date_str = value.get("start_date")
                        if not start_date_str:
                            continue

                        # Parse datetime
                        if isinstance(start_date_str, str):
                            start_date = datetime.fromisoformat(start_date_str.replace("Z", "+00:00"))
                        else:
                            start_date = start_date_str

                        end_date_str = value.get("end_date")
                        end_date = None
                        if end_date_str:
                            if isinstance(end_date_str, str):
                                end_date = datetime.fromisoformat(end_date_str.replace("Z", "+00:00"))
                            else:
                                end_date = end_date_str

                        updated_date_str = value.get("updated_date")
                        updated_date = None
                        if updated_date_str:
                            if isinstance(updated_date_str, str):
                                updated_date = datetime.fromisoformat(updated_date_str.replace("Z", "+00:00"))
                            else:
                                updated_date = updated_date_str

                        # Check if record exists
                        existing_result = await self.db.execute(
                            select(ConsumptionFrance).where(
                                ConsumptionFrance.type == consumption_type,
                                ConsumptionFrance.start_date == start_date,
                            )
                        )
                        existing = existing_result.scalar_one_or_none()

                        if existing:
                            # Update existing record
                            existing.end_date = end_date
                            existing.value = value.get("value", 0)
                            existing.updated_date = updated_date
                            result["updated"] += 1
                        else:
                            # Create new record
                            new_record = ConsumptionFrance(
                                type=consumption_type,
                                start_date=start_date,
                                end_date=end_date,
                                value=value.get("value", 0),
                                updated_date=updated_date,
                            )
                            self.db.add(new_record)
                            result["created"] += 1

                    except Exception as e:
                        logger.error(f"[SYNC] Error processing consumption record: {e}")
                        result["errors"].append(str(e))

            await self.db.commit()
            # MED-240 : la route locale /consumption-france ne sert plus l'ancienne réponse
            await invalidate_consumption_france_cache()
            logger.info(
                f"[SYNC] Consumption France sync complete: "
                f"{result['created']} created, {result['updated']} updated"
            )

        except Exception as e:
            logger.error(f"[SYNC] Failed to sync Consumption France: {e}")
            result["errors"].append(str(e))

        return result

    # =========================================================================
    # Generation Forecast Sync (renewable production)
    # =========================================================================

    async def sync_generation_forecast(self, min_interval: timedelta | None = None) -> dict[str, Any]:
        """Sync French renewable generation forecast from remote gateway

        Fetches solar and wind forecast data and stores them
        in the local PostgreSQL database.

        Args:
            min_interval: skip the call if the last sync attempt is more recent (scheduler startup)

        Returns:
            Dict with sync results (created, updated counts)
        """
        logger.info("[SYNC] Syncing Generation Forecast data from remote gateway...")
        result: dict[str, Any] = {
            "created": 0,
            "updated": 0,
            "errors": [],
        }

        if min_interval is not None and await self._synced_recently("generation_forecast_client", min_interval):
            logger.info(f"[SYNC] generation_forecast_client synchronisé il y a moins de {min_interval}, appel ignoré")
            result["skipped"] = True
            return result

        try:
            # Update sync tracker
            await self._update_sync_tracker("generation_forecast_client")

            # Fetch generation forecast from gateway
            response = await self.adapter.get_generation_forecast()

            # Handle response format
            if response.get("success") and response.get("data"):
                data = response["data"]
            else:
                data = response

            forecasts = data.get("forecasts", [])
            if not forecasts:
                logger.warning("[SYNC] No Generation Forecast data received from remote gateway")
                result["errors"].append("No Generation Forecast data received")
                return result

            logger.info(f"[SYNC] Received {len(forecasts)} forecast types from remote gateway")

            # Import model
            from ..models.generation_forecast import GenerationForecast

            # Structure: forecasts = [{production_type, forecast_type, values: [{start_date, end_date, value, updated_date}]}]
            for forecast_group in forecasts:
                production_type = forecast_group.get("production_type", "SOLAR")
                forecast_type = forecast_group.get("forecast_type", "CURRENT")
                values = forecast_group.get("values", [])

                for value_data in values:
                    try:
                        start_date_str = value_data.get("start_date")
                        if not start_date_str:
                            continue

                        # Parse datetime
                        if isinstance(start_date_str, str):
                            start_date = datetime.fromisoformat(start_date_str.replace("Z", "+00:00"))
                        else:
                            start_date = start_date_str

                        end_date_str = value_data.get("end_date")
                        end_date = None
                        if end_date_str:
                            if isinstance(end_date_str, str):
                                end_date = datetime.fromisoformat(end_date_str.replace("Z", "+00:00"))
                            else:
                                end_date = end_date_str

                        updated_date_str = value_data.get("updated_date")
                        updated_date = None
                        if updated_date_str:
                            if isinstance(updated_date_str, str):
                                updated_date = datetime.fromisoformat(updated_date_str.replace("Z", "+00:00"))
                            else:
                                updated_date = updated_date_str

                        # Check if record exists
                        existing_result = await self.db.execute(
                            select(GenerationForecast).where(
                                GenerationForecast.production_type == production_type,
                                GenerationForecast.forecast_type == forecast_type,
                                GenerationForecast.start_date == start_date,
                            )
                        )
                        existing = existing_result.scalar_one_or_none()

                        if existing:
                            # Update existing record
                            existing.end_date = end_date
                            existing.value = value_data.get("value", 0)
                            existing.updated_date = updated_date
                            result["updated"] += 1
                        else:
                            # Create new record
                            new_record = GenerationForecast(
                                production_type=production_type,
                                forecast_type=forecast_type,
                                start_date=start_date,
                                end_date=end_date,
                                value=value_data.get("value", 0),
                                updated_date=updated_date,
                            )
                            self.db.add(new_record)
                            result["created"] += 1

                    except Exception as e:
                        logger.error(f"[SYNC] Error processing generation forecast: {e}")
                        result["errors"].append(str(e))

            await self.db.commit()
            logger.info(
                f"[SYNC] Generation Forecast sync complete: "
                f"{result['created']} created, {result['updated']} updated"
            )

        except Exception as e:
            logger.error(f"[SYNC] Failed to sync Generation Forecast: {e}")
            result["errors"].append(str(e))

        return result

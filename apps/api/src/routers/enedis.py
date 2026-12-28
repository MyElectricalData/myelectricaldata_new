import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime, UTC, timedelta
from typing import Any, cast, Optional
import httpx
from fastapi import APIRouter, Depends, Query, Request, Path
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from ..models import User, Token, PDL
from ..models.database import get_db
from ..schemas import APIResponse, ErrorDetail, CacheDeleteResponse
from .format_negotiation import legacy_v5
from ..middleware import get_current_user, get_impersonation_context, get_encryption_key
from ..adapters import enedis_adapter
from ..adapters.demo_adapter import demo_adapter
from ..adapters.enedis_format import (
    address_v5_to_2026,
    as_point,
    build_measure,
    contract_v5_to_2026,
    customer_v5_to_2026,
    extract_points,
    measure_unit,
    v5_to_2026,
)
from ..services import cache_service, rate_limiter
from ..services import enedis_admission
from ..services.cache import MGET_BATCH
from ..services.enedis_quota import EnedisRateLimited
import logging


logger = logging.getLogger(__name__)

# Helper function for conditional logging based on user debug mode
def log_if_debug(user: User, level: str, message: str, pdl: str | None = None) -> None:
    """Log only if user has debug_mode enabled. Always uses WARNING level for easy filtering."""
    if user and user.debug_mode:
        if pdl:
            logger.warning(f"[{pdl}] {message}")
        else:
            logger.warning(message)

# Helper function to add PDL prefix to log messages
def log_with_pdl(level: str, pdl: str, message: str) -> None:
    """Add PDL prefix to log message: [XXXXXXXXXXXXXX] message"""
    prefixed_message = f"[{pdl}] {message}"
    if level == "info":
        logger.info(prefixed_message)
    elif level == "warning":
        logger.warning(prefixed_message)
    elif level == "error":
        logger.error(prefixed_message)
    elif level == "debug":
        logger.debug(prefixed_message)

# Blacklist helpers for failed dates
async def increment_date_fail_count(usage_point_id: str, date: str) -> int:
    """
    Increment fail counter for a specific date.
    Returns the new fail count.
    """
    key = f"enedis:fail:{usage_point_id}:{date}"
    redis_client = cache_service.redis_client

    if not redis_client:
        return 0

    # Increment counter
    count = await redis_client.incr(key)

    # Set expiry to 24 hours on first increment
    if count == 1:
        await redis_client.expire(key, 86400)  # 24 hours

    return cast(int, count)

async def is_date_blacklisted(usage_point_id: str, date: str) -> bool:
    """
    Check if a date is blacklisted (> 5 fails).
    """
    key = f"enedis:blacklist:{usage_point_id}:{date}"
    redis_client = cache_service.redis_client

    if not redis_client:
        return False

    result = await redis_client.get(key)
    return result is not None

async def blacklist_date(usage_point_id: str, date: str) -> None:
    """
    Blacklist a date for 24 hours.
    """
    key = f"enedis:blacklist:{usage_point_id}:{date}"
    redis_client = cache_service.redis_client

    if not redis_client:
        return

    await redis_client.setex(key, 86400, "1")  # 24 hours
    log_with_pdl("warning", usage_point_id, f"[BLACKLIST] Date {date} blacklisted after 5+ failures")

router = APIRouter(
    prefix="/enedis",
    tags=["Enedis Data"],
    responses={
        401: {"description": "Unauthorized - Invalid or missing authentication"},
        403: {"description": "Forbidden - PDL does not belong to user"},
        429: {"description": "Rate limit exceeded"},
    },
)


async def get_adapter_for_user(user: User) -> tuple:
    """
    Get the appropriate adapter (demo or enedis) based on user.
    Returns (adapter, is_demo) tuple.
    """
    is_demo = await demo_adapter.is_demo_user(user.email)
    if is_demo:
        logger.info(f"[DEMO MODE] Using demo adapter for user {user.email}")
        return demo_adapter, True
    return enedis_adapter, False


async def verify_pdl_ownership(usage_point_id: str, user: User, db: AsyncSession) -> bool:
    """Verify that the PDL belongs to the current user and is active"""
    # Une colonne et non la ligne entière (MED-280) : chaque route Enedis passe ici, l'objet n'était pas lu
    result = await db.execute(
        select(PDL.id).where(
            PDL.user_id == user.id,
            PDL.usage_point_id == usage_point_id,
            PDL.is_active == True  # noqa: E712
        )
    )
    return result.scalar_one_or_none() is not None


async def get_pdl_with_owner(
    usage_point_id: str,
    current_user: User,
    impersonated_user: User | None,
    db: AsyncSession
) -> tuple[PDL | None, User | None]:
    """
    Get PDL and its owner, supporting admin impersonation.

    Returns (pdl, owner) tuple where:
    - pdl: The PDL if found and accessible
    - owner: The user who owns the PDL (for getting client_secret)

    Access is granted if:
    1. PDL belongs to current_user, OR
    2. PDL belongs to impersonated_user (admin impersonation with data sharing enabled)
    """
    # First, try current user's PDL
    result = await db.execute(
        select(PDL).where(PDL.user_id == current_user.id, PDL.usage_point_id == usage_point_id)
    )
    pdl = result.scalar_one_or_none()
    if pdl:
        return pdl, current_user

    # If impersonating, try impersonated user's PDL
    if impersonated_user:
        result = await db.execute(
            select(PDL).where(PDL.user_id == impersonated_user.id, PDL.usage_point_id == usage_point_id)
        )
        pdl = result.scalar_one_or_none()
        if pdl:
            logger.info(f"[IMPERSONATION] Admin {current_user.email} accessing PDL {usage_point_id} of user {impersonated_user.email}")
            return pdl, impersonated_user

    return None, None


def paris_today() -> datetime:
    """Minuit du jour courant à Paris (naïf) : Enedis bascule à minuit heure de Paris."""
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo("Europe/Paris")).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)


def days_between(start: str, end: str) -> list[str]:
    """Jours (YYYY-MM-DD) de [start, end[ : la fin est exclue, comme dateFin Enedis."""
    current = datetime.strptime(start, "%Y-%m-%d")
    stop = datetime.strptime(end, "%Y-%m-%d")
    days = []
    while current < stop:
        days.append(current.strftime("%Y-%m-%d"))
        current += timedelta(days=1)
    return days


def missing_ranges(missing_dates: list[str]) -> list[tuple[str, str]]:
    """Regroupe des jours manquants en plages consécutives [début, dernier jour + 1[ à demander à Enedis."""
    ranges: list[tuple[str, str]] = []
    for day in sorted(missing_dates):
        next_day = (datetime.strptime(day, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
        if ranges and ranges[-1][1] == day:
            ranges[-1] = (ranges[-1][0], next_day)
        else:
            ranges.append((day, next_day))
    return ranges


# Plage maximale d'un appel quotidien regroupé (MED-131) : celle que le client local utilise déjà pour la
# puissance max ; Enedis accepte au moins un an par appel sur les mesures quotidiennes
MAX_DAILY_RANGE_DAYS = 365


def grouped_daily_ranges(
    missing_dates: list[str],
    barriers: set[str] | None = None,
    max_days: int = MAX_DAILY_RANGE_DAYS,
    newest_first: bool = False,
) -> list[tuple[str, str]]:
    """Plages [début, dernier jour + 1[ couvrant tous les jours manquants en un minimum d'appels (MED-131).

    Contrairement à missing_ranges, des jours déjà en cache peuvent tomber DANS une plage : un appel par trou
    vidait le quota horaire d'Enedis. Une plage ne dépasse pas `max_days` jours et ne franchit pas un jour de
    `barriers` (jour refusé en 400 : le redemander ferait refuser toute la plage).

    `newest_first` (MED-190) : plages regroupées depuis le jour le plus récent et rendues la plus récente d'abord.
    Au premier refus (budget de l'historique, quota), les jours récents sont déjà servis, et une seule plage
    couvre les jours récents : la suivante est entièrement historique.
    """
    ranges: list[tuple[str, str]] = []
    fences = sorted(barriers or ())
    for day in sorted(missing_dates, reverse=newest_first):
        current = datetime.strptime(day, "%Y-%m-%d")
        next_day = (current + timedelta(days=1)).strftime("%Y-%m-%d")
        if ranges:
            range_start, range_end = ranges[-1]
            if newest_first:
                span = (datetime.strptime(range_end, "%Y-%m-%d") - current).days
                fenced = any(day < fence < range_start for fence in fences)
            else:
                span = (current - datetime.strptime(range_start, "%Y-%m-%d")).days + 1
                fenced = any(range_end <= fence < day for fence in fences)
            if span <= max_days and not fenced:
                ranges[-1] = (day, range_end) if newest_first else (range_start, next_day)
                continue
        ranges.append((day, next_day))
    return ranges


def recent_first_week_chunks(missing_dates: list[str], max_days: int = 7) -> list[tuple[str, str]]:
    """Semaines [premier jour, dernier jour] (bornes INCLUSES) de jours manquants CONSÉCUTIFS, la plus récente
    d'abord (MED-190), découpées depuis le jour le plus récent : la première finit au dernier jour manquant.
    """
    chunks: list[tuple[str, str]] = []
    newest = previous = None
    size = 0
    for day in sorted(set(missing_dates), reverse=True):
        current = datetime.strptime(day, "%Y-%m-%d")
        if previous is not None and (previous - current).days == 1 and size < max_days:
            size += 1
        else:
            if newest is not None and previous is not None:
                chunks.append((previous.strftime("%Y-%m-%d"), newest))
            newest = day
            size = 1
        previous = current
    if newest is not None and previous is not None:
        chunks.append((previous.strftime("%Y-%m-%d"), newest))
    return chunks


def split_grouped_range(api_start: str, api_end: str, missing: set[str]) -> list[tuple[str, str]]:
    """Trous réels d'une plage regroupée que sa période a fait refuser (revue MED-131).

    Un trou avant la mise en service ou la limite d'historique fait refuser TOUTE la plage regroupée, y compris
    un trou valide plus récent que seul un appel séparé servait avant MED-131. Vide quand la plage ne couvre
    qu'un trou : rien à scinder, le refus vaut pour lui seul.
    """
    gaps = missing_ranges([day for day in days_between(api_start, api_end) if day in missing])
    return gaps if len(gaps) > 1 else []


def enedis_http_status(error: BaseException) -> int | None:
    """Statut HTTP de l'erreur Enedis levée telle quelle ou en cause du ValueError de l'adaptateur, None sinon."""
    current: BaseException | None = error
    while current is not None:
        if isinstance(current, httpx.HTTPStatusError):
            return current.response.status_code
        current = current.__cause__
    return None


def enedis_http_400(error: BaseException) -> bool:
    """Refus HTTP 400 d'Enedis, levé tel quel ou en cause du ValueError de l'adaptateur."""
    return enedis_http_status(error) == 400


def enedis_not_found(error: BaseException) -> bool:
    """404 d'Enedis (« Not Found : La sous-ressource demandée n'existe pas ») : aucune mesure dans la plage.

    Ce n'est pas un échec de l'appel : la réponse vaut un 200 sans point (issue #253, MED-191).
    """
    return enedis_http_status(error) == 404


RECENT_DAYS = 2  # J-1 et J-2
RECENT_TTL_SECONDS = 3 * 3600
EMPTY_DAY = {"empty": True}  # marqueur de cache : jour ancien sans mesure chez Enedis
REJECTED_DAY_TTL_SECONDS = 7 * 86400  # jour ancien refusé en 400 : redemandé une fois par semaine
# Jour ancien sans mesure (200 vide ou 404 d'Enedis) : un trou Enedis ne se comble presque jamais, il est
# revérifié une fois par semaine au lieu de chaque jour (issue #253, MED-191)
EMPTY_DAY_TTL_SECONDS = 7 * 86400
# Refus 400 qui disent qu'une période n'est pas disponible (et non que la demande est mal autorisée,
# comme ADAM-ERR0061) : aucun service souscrit pour la période, date de début avant la limite d'historique
PERIOD_REJECTION_CODES = {"ADAM-ERR0191", "ADAM-DC-0016"}
EXPECTED_READINGS = {"PT10M": 144, "PT15M": 96, "PT30M": 48, "PT60M": 24}  # points par jour selon le pas de la courbe

# Cache passerelle par défaut (MED-43) : un appelant qui n'envoie pas use_cache (conteneur local <= 2.1.x,
# script tiers) passe par le cache jour par jour et le quota avec cache, au lieu de rappeler Enedis à chaque fois
USE_CACHE_DESCRIPTION = (
    "Use the gateway cache (default). use_cache=false fetches fresh data from Enedis "
    "and counts against the daily no-cache limit"
)


def is_recent_day(day: str, today: datetime) -> bool:
    """J-1 ou J-2 (`today` = minuit à Paris) : Enedis peut encore publier ou corriger ce jour."""
    return (today - datetime.strptime(day, "%Y-%m-%d")).days <= RECENT_DAYS


def recent_cache_ttl(day: str, today: datetime, default_ttl: int) -> int:
    """Durée de cache (secondes) d'un jour publié par Enedis (puissance max, production).

    `day` est un jour déjà renvoyé par Enedis (YYYY-MM-DD), `today` minuit à Paris,
    `default_ttl` la durée de cache par défaut du serveur (CACHE_TTL_SECONDS, 24 h).
    """
    # J-1 et J-2 peuvent encore être corrigés par Enedis : cache court, la correction apparaît en 3 h au plus
    # au lieu de 24 h, pour un appel Enedis de 2 jours au plus par fenêtre de 3 h
    if is_recent_day(day, today):
        return min(RECENT_TTL_SECONDS, default_ttl)
    return default_ttl


def curve_day_complete(count: int, expected_count: int, day: str, today: datetime) -> bool:
    """Un jour de courbe en cache peut être servi sans rappeler Enedis.

    Complet à 90 % des points attendus (règle du batch : un point manquant chez Enedis ne force pas
    un rappel). Plus vieux que J-2, un jour partiel est gardé tel quel : Enedis ne le complétera plus.
    """
    return count >= int(expected_count * 0.9) or not is_recent_day(day, today)


def enedis_business_error(data: Any) -> str | None:
    """Erreur métier rendue en dict par l'adaptateur, sans exception (ADAM-ERR0123 : avant la mise en service).

    Elle porte sur toute la plage demandée : ses jours ne doivent pas être pris pour des jours sans mesure.
    """
    if isinstance(data, dict) and data.get("error"):
        return str(data["error"])
    return None


def enedis_rejected_range(error: BaseException, api_end: str, today: datetime) -> str | None:
    """Refus HTTP 400 d'Enedis pour la plage demandée (courbe de production sans historique, limite
    d'historique : MED-43), levé tel quel ou en cause du ValueError « code: description » de l'adaptateur.

    Une plage passée refusée en 400 ne fait que vieillir : la redemander ne peut pas réussir avant
    l'expiration du cache. Une plage qui finit sur J-1 ou J-2 (`api_end` exclue) peut être refusée pour
    une raison qui tombe au changement de jour (v5 : « end date must be earlier than the current date ») :
    jamais mémorisée, comme un 404 (J-1 pas encore publié), un 429 ou une erreur serveur.
    """
    last_day = (datetime.strptime(api_end, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    if is_recent_day(last_day, today):
        return None
    current: BaseException | None = error
    while current is not None:
        if isinstance(current, httpx.HTTPStatusError) and current.response.status_code == 400:
            return str(error)
        current = current.__cause__
    return None


def enedis_error_code(error: BaseException) -> str | None:
    """Code Enedis (`error` du corps JSON) du refus HTTP levé tel quel ou en cause du ValueError de l'adaptateur."""
    current: BaseException | None = error
    while current is not None:
        if isinstance(current, httpx.HTTPStatusError):
            try:
                body = current.response.json()
            except ValueError:
                return None
            return str(body["error"]) if isinstance(body, dict) and body.get("error") else None
        current = current.__cause__
    return None


# Refus d'accès ou de quota d'Enedis (MED-115) : ils visent le PDL ou le client_id partagé de la passerelle,
# pas une date. Insister semaine après semaine ne fait que consommer le quota commun.
ENEDIS_REFUSAL_STATUSES = frozenset({401, 403, 429})


def enedis_refusal_status(error: BaseException) -> int | None:
    """Statut 401, 403 ou 429 du refus Enedis levé tel quel ou en cause du ValueError de l'adaptateur, None sinon.

    Le refus local du plafond horaire (EnedisRateLimited, MED-131) compte comme un 429 : même effet, plus aucun
    appel de la requête ne passerait.
    """
    current: BaseException | None = error
    while current is not None:
        if isinstance(current, EnedisRateLimited):
            return 429
        if isinstance(current, httpx.HTTPStatusError):
            status = current.response.status_code
            return status if status in ENEDIS_REFUSAL_STATUSES else None
        current = current.__cause__
    return None


def enedis_refusal_retry_at(error: BaseException) -> datetime | None:
    """Heure de reprise d'un refus de quota : EnedisRateLimited, ou 429 d'Enedis annoté par l'adaptateur."""
    current: BaseException | None = error
    while current is not None:
        retry_at = getattr(current, "retry_at", None)
        if isinstance(retry_at, datetime):
            return retry_at
        current = current.__cause__
    return None


def enedis_refusal_reason(error: BaseException) -> str | None:
    """Raison d'un refus local (hourly_limit, history_budget, load_curve_budget, enedis_429, queue_full, user_inflight), None pour un refus venu d'Enedis."""
    current: BaseException | None = error
    while current is not None:
        if isinstance(current, EnedisRateLimited):
            return current.reason
        current = current.__cause__
    return None


def log_fetch_failure(level: str, pdl: str, message: str, error: BaseException) -> None:
    """Journalise l'échec d'un appel Enedis, sauf un refus de la passerelle elle-même (MED-280).

    Un refus local (plafond, budget, file pleine, pause) n'a pas atteint Enedis, est rendu au client avec sa raison
    et compté dans `[ENEDIS STATS]`. Une ligne par requête coûtait 10 % du CPU d'un refus, la moitié des requêtes
    d'une rafale, et chassait les vraies erreurs de la liste bornée de la page d'administration.
    """
    if enedis_refusal_reason(error) is None:
        log_with_pdl(level, pdl, message)


def enedis_refusal_error(
    status: int, cached_count: int = 0, retry_at: datetime | None = None, reason: str | None = None
) -> ErrorDetail:
    """Erreur rendue au client quand une requête s'arrête sur un refus Enedis (MED-115, MED-131).

    Sans aucune mesure : ENEDIS_RATE_LIMITED (429) ou ENEDIS_ACCESS_DENIED (401, 403), distincts de
    NO_DATA (rien avant la mise en service) et de RATE_LIMIT_EXCEEDED (quota de la passerelle). Avec des
    mesures en cache : PARTIAL_DATA, comme les autres réponses partielles. `retry_at` dit quand redemander
    (refus de quota seulement).
    """
    if status != 429:
        retry_at = None
        reason = None
    if cached_count:
        return ErrorDetail(
            code="PARTIAL_DATA",
            message=f"Enedis refused the request (HTTP {status}). Returning {cached_count} cached readings only.",
            retry_at=retry_at,
            reason=reason,
        )
    if status == 429:
        return ErrorDetail(
            code="ENEDIS_RATE_LIMITED",
            message="Enedis rate limit reached (HTTP 429). Try again later.",
            retry_at=retry_at,
            reason=reason,
        )
    return ErrorDetail(
        code="ENEDIS_ACCESS_DENIED", message=f"Enedis denied access to this usage point (HTTP {status})."
    )


def refusal_detail(refusal: BaseException, cached_count: int = 0) -> ErrorDetail:
    """enedis_refusal_error d'après l'exception qui a arrêté la requête (statut et heure de reprise)."""
    return enedis_refusal_error(
        enedis_refusal_status(refusal) or 429,
        cached_count,
        enedis_refusal_retry_at(refusal),
        enedis_refusal_reason(refusal),
    )


def range_error_key(key_prefix: str, usage_point_id: str, start: str, end: str) -> str:
    """Cache négatif d'une plage rejetée par Enedis (ADAM-ERR0123, refus 400), valable pour cette plage EXACTE.

    Un client qui resynchronise les mêmes fenêtres antérieures à la mise en service ne rappelle
    Enedis qu'une fois par durée de cache ; une autre plage, qui commencerait après la mise en
    service, est toujours demandée.
    """
    return f"{key_prefix}:{usage_point_id}:error:{start}:{end}"


def rejected_day_key(key_prefix: str, usage_point_id: str, day: str) -> str:
    """Cache négatif d'un jour ancien refusé en 400 par Enedis, quelle que soit la plage qui le contient."""
    return f"{key_prefix}:{usage_point_id}:rejected:{day}"


async def cached_days(
    key_prefix: str, usage_point_id: str, days: list[str], encryption_key: str
) -> AsyncIterator[tuple[str, Any]]:
    """Couples (jour, valeur en cache ou None) de `{key_prefix}:{pdl}:{jour}`, lus par paquets (MED-280).

    Un paquet est rendu à l'appelant avant la lecture du suivant : deux ans de courbes ne restent pas en mémoire d'un
    bloc, et leur conversion rend la main à la boucle entre deux paquets.
    """
    for offset in range(0, len(days), MGET_BATCH):
        batch = days[offset : offset + MGET_BATCH]
        values = await cache_service.get_many([f"{key_prefix}:{usage_point_id}:{day}" for day in batch], encryption_key)
        for pair in zip(batch, values, strict=True):
            yield pair


async def skip_rejected_days(
    key_prefix: str, usage_point_id: str, missing_dates: list[str], encryption_key: str
) -> tuple[list[str], list[str]]:
    """Retire des jours à demander ceux encore marqués refusés. Renvoie (jours à demander, erreurs par plage)."""
    still_missing: list[str] = []
    rejected: dict[str, str] = {}
    markers = await cache_service.get_many(
        [rejected_day_key(key_prefix, usage_point_id, day) for day in missing_dates], encryption_key
    )
    for day, cached in zip(missing_dates, markers, strict=True):
        if isinstance(cached, dict) and cached.get("error"):
            rejected[day] = str(cached["error"])
        else:
            still_missing.append(day)
    errors = [f"{rejected[start]} for {start} to {end}" for start, end in missing_ranges(list(rejected))]
    return still_missing, errors


async def remember_rejected_range(
    key_prefix: str,
    usage_point_id: str,
    api_start: str,
    api_end: str,
    error: BaseException,
    fetch: Callable[[str, str], Awaitable[Any]],
    encryption_key: str,
    only_days: set[str] | None = None,
) -> None:
    """Mémorise le refus 400 d'une plage ancienne (`error`, reconnu par enedis_rejected_range).

    Un conteneur local recalcule ses fenêtres chaque jour depuis J-731 : décalées d'un jour, elles ne
    retombent jamais sur la plage exacte de la veille. Les jours refusés sont donc marqués un par un.
    Mais le refus porte sur la plage entière, et une fenêtre à cheval sur la mise en service est refusée
    alors que ses derniers jours sont valides : le dernier jour est redemandé seul. Refusé lui aussi, le
    refus tient à une date de début trop ancienne et vaut pour tous les jours de la plage ; accepté (ou
    autre erreur), seule la plage exacte est mémorisée, sans masquer de jour valide. Un refus qui ne
    porte pas sur la période (PERIOD_REJECTION_CODES) n'est mémorisé que pour la plage exacte : il peut
    tomber dès que l'autorisation est corrigée. `only_days` borne les jours marqués aux jours réellement
    manquants d'une plage regroupée (MED-131) : un jour en cache couvert par la plage n'est pas marqué.
    """
    rejected = str(error)
    days = days_between(api_start, api_end)
    period_rejected = enedis_error_code(error) in PERIOD_REJECTION_CODES
    if period_rejected and len(days) > 1:
        try:
            await fetch(days[-1], api_end)
            period_rejected = False
        except Exception as e:
            period_rejected = (
                enedis_rejected_range(e, api_end, paris_today()) is not None
                and enedis_error_code(e) in PERIOD_REJECTION_CODES
            )
    if not period_rejected:
        error_key = range_error_key(key_prefix, usage_point_id, api_start, api_end)
        await cache_service.set(error_key, {"error": rejected}, encryption_key)
        return
    for day in days:
        if only_days is not None and day not in only_days:
            continue
        day_key = rejected_day_key(key_prefix, usage_point_id, day)
        await cache_service.set(day_key, {"error": rejected}, encryption_key, ttl=REJECTED_DAY_TTL_SECONDS)


async def cached_daily_points(
    usage_point_id: str,
    requested_dates: list[str],
    key_prefix: str,
    unit_cache_key: str,
    fetch: Callable[[str, str], Awaitable[dict[str, Any]]],
    encryption_key: str,
    short_recent_ttl: bool = True,
) -> tuple[list[dict[str, Any]], str | None, list[str], BaseException | None]:
    """Mesures quotidiennes (un point par jour) servies depuis le cache jour par jour `{key_prefix}:{pdl}:{jour}`.

    Seuls les jours absents partent chez Enedis (`fetch(début, fin exclue)`), regroupés en plages d'au plus
    MAX_DAILY_RANGE_DAYS jours (MED-131) : une plage peut couvrir des jours déjà en cache, qui ne sont ni
    resservis ni réécrits. Un jour récent sans point (pas encore publié) n'est pas mis en cache ; un jour
    ancien sans point (compteur coupé, trou Enedis), rendu en 200 vide ou en 404, l'est, avec un marqueur vide
    revérifié après EMPTY_DAY_TTL_SECONDS, pour ne pas le redemander (issue #253). `short_recent_ttl` à False
    garde le cache par défaut pour J-1 et J-2 (consommation quotidienne, comme avant MED-191).
    Le premier refus 401, 403 ou 429 arrête les appels de la requête (MED-131, comme MED-115 pour les batchs).
    Renvoie (points non triés, unité reçue d'Enedis ou None, erreurs d'appel, refus qui a arrêté les appels).
    """
    points: list[dict[str, Any]] = []
    missing_dates = []
    async for date_str, cached_point in cached_days(key_prefix, usage_point_id, requested_dates, encryption_key):
        if cached_point == EMPTY_DAY:
            continue
        if cached_point:
            points.append(as_point(cached_point))
        else:
            missing_dates.append(date_str)

    unit = None
    refusal: BaseException | None = None
    asked = set(missing_dates)
    missing_dates, api_errors = await skip_rejected_days(key_prefix, usage_point_id, missing_dates, encryption_key)
    rejected_days = asked - set(missing_dates)
    missing = set(missing_dates)
    today = paris_today()
    queue = grouped_daily_ranges(missing_dates, rejected_days, newest_first=True)
    while queue:
        api_start, api_end = queue.pop(0)
        error_key = range_error_key(key_prefix, usage_point_id, api_start, api_end)
        if cached_error := ((await cache_service.get(error_key, encryption_key)) or {}).get("error"):
            api_errors.append(f"{cached_error} for {api_start} to {api_end}")
            continue
        failure: BaseException | None = None
        try:
            data = await fetch(api_start, api_end)
        except Exception as e:
            failure = e
            data = {}
        if failure is not None and enedis_not_found(failure):
            # 404 : aucune mesure dans toute la plage, comme un 200 sans point (issue #253). Pas d'erreur rendue
            # au client, qui redemanderait le trou à chaque synchro : ses jours anciens sont marqués plus bas
            log_with_pdl("info", usage_point_id, f"[NO DATA] {key_prefix} {api_start} to {api_end}: Enedis 404")
        elif failure is not None:
            log_fetch_failure(
                "warning", usage_point_id, f"[API ERROR] {key_prefix} {api_start} to {api_end}: {failure}", failure
            )
            if enedis_http_400(failure) and (gaps := split_grouped_range(api_start, api_end, missing)):
                queue[0:0] = gaps[::-1]  # plage regroupée refusée : chaque trou est redemandé seul, comme avant MED-131
                continue
            api_errors.append(f"Failed to fetch {api_start} to {api_end}: {failure}")
            if enedis_refusal_status(failure) is not None:
                refusal = failure
                log_fetch_failure(
                    "warning", usage_point_id, f"[STOP] {key_prefix}: Enedis refused, no further call", failure
                )
                break
            if enedis_rejected_range(failure, api_end, today):
                await remember_rejected_range(
                    key_prefix, usage_point_id, api_start, api_end, failure, fetch, encryption_key, only_days=missing
                )
            continue
        if error := enedis_business_error(data):
            log_with_pdl("warning", usage_point_id, f"[ENEDIS ERROR] {key_prefix} {api_start} to {api_end}: {error}")
            if gaps := split_grouped_range(api_start, api_end, missing):
                queue[0:0] = gaps[::-1]
                continue
            api_errors.append(f"{error} for {api_start} to {api_end}")
            await cache_service.set(error_key, {"error": error}, encryption_key)
            continue
        if measure_unit(data):
            unit = measure_unit(data)
            await cache_service.set(unit_cache_key, {"unit": unit}, encryption_key)
        published = set()
        for point in extract_points(data):
            date_str = point.get("d", "")[:10]
            if date_str not in missing or date_str in published:
                continue
            points.append(point)
            published.add(date_str)
            ttl = recent_cache_ttl(date_str, today, cache_service.ttl) if short_recent_ttl else cache_service.ttl
            await cache_service.set(f"{key_prefix}:{usage_point_id}:{date_str}", point, encryption_key, ttl=ttl)
        # Seuls les jours MANQUANTS de la plage : un jour déjà en cache, couvert par le regroupement, garde sa valeur
        for date_str in days_between(api_start, api_end):
            if date_str in missing and date_str not in published and not is_recent_day(date_str, today):
                await cache_service.set(
                    f"{key_prefix}:{usage_point_id}:{date_str}", EMPTY_DAY, encryption_key, ttl=EMPTY_DAY_TTL_SECONDS
                )

    return points, unit, api_errors, refusal


def adjust_date_range(start: str, end: str) -> tuple[str, str]:
    """
    Adjust date range to ensure it's valid for Enedis API. The end date is EXCLUDED
    (like Enedis Data Connect dateFin): end=today serves data up to yesterday (J-1).
    1. Cap end date to today, since Enedis only provides data up to J-1
    2. If start >= end, move start to 1 day before end
    Returns (adjusted_start, adjusted_end) as strings (YYYY-MM-DD).
    """
    try:
        start_date = datetime.strptime(start, "%Y-%m-%d")
        end_date = datetime.strptime(end, "%Y-%m-%d")
        today = paris_today()

        # 1. Cap end date to today (excluded): nothing exists after J-1
        if end_date > today:
            logger.info(f"[DATE ADJUST] End date {end} is after today (end excluded), capping to {today.strftime('%Y-%m-%d')}")
            end_date = today

        # 2. If start >= end, move start to 1 day before end
        if start_date >= end_date:
            adjusted_start = end_date - timedelta(days=1)
            logger.info(f"[DATE ADJUST] Start date {start} is >= end date {end_date.strftime('%Y-%m-%d')}, moving start to 1 day before: {adjusted_start.strftime('%Y-%m-%d')}")
            start_date = adjusted_start

        return start_date.strftime("%Y-%m-%d"), end_date.strftime("%Y-%m-%d")
    except ValueError:
        # If date format is invalid, return as-is (will be caught by validate_date_range)
        return start, end


def validate_date_range(start: str, end: str, max_years: int, endpoint_type: str) -> tuple[bool, APIResponse | None]:
    """
    Validate that the date range is not too old.
    - /daily endpoint: max 3 years from yesterday (J-1)
    - /detail endpoint: max 2 years from yesterday (J-1)
    Returns (is_valid, error_response_or_none)

    Note: We use yesterday as reference because Enedis data is only available up to J-1
    """
    try:
        start_date = datetime.strptime(start, "%Y-%m-%d")
        end_date = datetime.strptime(end, "%Y-%m-%d")

        # Use TODAY as reference for max historical limit (today - max_years)
        # Calculate using Paris timezone since Enedis blocks data at midnight Paris time
        from zoneinfo import ZoneInfo
        paris_tz = ZoneInfo("Europe/Paris")
        today_paris = datetime.now(paris_tz).replace(hour=0, minute=0, second=0, microsecond=0)
        today = today_paris.replace(tzinfo=None)

        # Check if start date is too old - calculate from TODAY (not yesterday)
        oldest_allowed = today.replace(year=today.year - max_years)

        if start_date < oldest_allowed:
            error_response = APIResponse(
                success=False,
                error=ErrorDetail(
                    code="DATE_TOO_OLD",
                    message=f"Start date is too old. {endpoint_type} endpoint only supports data up to {max_years} years back. Oldest allowed date: {oldest_allowed.strftime('%Y-%m-%d')}"
                )
            )
            return False, error_response

        # Check if dates are in correct order
        if start_date > end_date:
            error_response = APIResponse(
                success=False,
                error=ErrorDetail(
                    code="INVALID_DATE_RANGE",
                    message="Start date must be before or equal to end date"
                )
            )
            return False, error_response

        return True, None
    except ValueError as e:
        error_response = APIResponse(
            success=False,
            error=ErrorDetail(
                code="INVALID_DATE_FORMAT",
                message=f"Invalid date format. Expected YYYY-MM-DD. Error: {str(e)}"
            )
        )
        return False, error_response


async def check_rate_limit(user_id: str, use_cache: bool, is_admin: bool = False, endpoint: str | None = None) -> tuple[bool, APIResponse | None]:
    """
    Check rate limit for user. Returns (is_allowed, error_response_or_none)

    Pose aussi l'utilisateur de la requête pour la file d'admission Enedis (MED-174) : ses appels Enedis
    comptent dans son plafond d'appels en vol. La variable de contexte vit avec la tâche de la requête.
    """
    enedis_admission.current_user.set(str(user_id))
    is_allowed, current_count, limit = await rate_limiter.increment_and_check(user_id, use_cache, is_admin, endpoint)
    if not is_allowed:
        error_response = APIResponse(
            success=False,
            error=ErrorDetail(
                code="RATE_LIMIT_EXCEEDED",
                message=f"Daily rate limit exceeded ({current_count}/{limit}). {'Use cache to increase limit.' if not use_cache else 'Try again tomorrow.'}"
            )
        )
        return False, error_response
    return True, None


class TokenError:
    """Classe pour distinguer les types d'erreur de token"""
    PDL_NOT_FOUND = "PDL_NOT_FOUND"
    ENEDIS_UNAVAILABLE = "ENEDIS_UNAVAILABLE"

    def __init__(self, error_type: str, refusal: BaseException | None = None) -> None:
        self.error_type = error_type
        # Refus de quota ou de file (MED-176) au renouvellement du jeton : rendu en ENEDIS_RATE_LIMITED + retry_at
        self.refusal = refusal

    def __eq__(self, other: object) -> bool:
        if isinstance(other, str):
            return self.error_type == other
        if isinstance(other, TokenError):
            return self.error_type == other.error_type
        return False


def make_token_error_response(error: TokenError) -> APIResponse:
    """Génère une réponse d'erreur appropriée selon le type d'erreur de token"""
    if error.refusal is not None:
        return APIResponse(success=False, error=refusal_detail(error.refusal))
    if error.error_type == TokenError.ENEDIS_UNAVAILABLE:
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="ENEDIS_UNAVAILABLE",
                message="L'API Enedis est temporairement indisponible. Veuillez réessayer dans quelques minutes."
            )
        )
    else:  # PDL_NOT_FOUND
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="ACCESS_DENIED",
                message="Accès refusé : PDL introuvable ou non associé à votre compte. Vérifiez que le PDL existe et que le consentement Enedis est valide."
            )
        )


async def get_valid_token(usage_point_id: str, user: User, db: AsyncSession) -> str | TokenError:
    """Get valid Client Credentials token for Enedis API. Returns access_token string or TokenError.

    Termine la transaction de lecture avant de rendre la main (MED-115) : les appelants enchaînent
    ensuite des appels Enedis de plusieurs minutes, pendant lesquels la connexion restait
    « idle in transaction » et immobilisait une place du pool PostgreSQL.
    """
    try:
        token = await _resolve_valid_token(usage_point_id, user, db)
    except Exception:
        if db.in_transaction():
            await db.rollback()
        raise
    if db.in_transaction():
        # Rien d'écrit à ce stade (le renouvellement a déjà commité) : commit plutôt que rollback,
        # qui expirerait les objets chargés (user) et forcerait un rechargement paresseux en async.
        await db.commit()
    return token


async def _resolve_valid_token(usage_point_id: str, user: User, db: AsyncSession) -> str | TokenError:
    """Vérifier le PDL puis lire, ou renouveler, le jeton client credentials global."""
    # Skip token validation for demo users
    if await demo_adapter.is_demo_user(user.email):
        logger.info(f"[DEMO MODE] Skipping token validation for demo user {user.email}")
        # Still verify PDL ownership
        if not await verify_pdl_ownership(usage_point_id, user, db):
            return TokenError(TokenError.PDL_NOT_FOUND)
        return "demo_token"  # Return dummy token for demo users

    # First, verify PDL ownership
    if not await verify_pdl_ownership(usage_point_id, user, db):
        return TokenError(TokenError.PDL_NOT_FOUND)

    return await _resolve_global_token(db)


async def get_global_client_token(db: AsyncSession) -> str | TokenError:
    """Jeton client credentials global, sans contrôle de propriété d'un PDL.

    Réservé aux appels d'administration qui sondent un PRM pas encore rattaché (MED-210). Même hygiène de
    transaction que get_valid_token (MED-115).
    """
    try:
        token = await _resolve_global_token(db)
    except Exception:
        if db.in_transaction():
            await db.rollback()
        raise
    if db.in_transaction():
        await db.commit()
    return token


# Renouvellement du jeton global en cours dans ce process (MED-240) : au :00/:30, les clients < 2.30 arrivent
# ensemble sur un jeton expiré ; un seul appel Enedis par process, les autres attendent son résultat.
_global_token_renewal: "asyncio.Task[dict[str, Any]] | None" = None
GLOBAL_TOKEN_REUSE_MARGIN = timedelta(seconds=60)


async def _fetch_global_token() -> dict[str, Any]:
    """Appel Enedis (file 5/s) ; l'échéance est fixée à la réponse, commune au meneur et aux requêtes en attente."""
    token_data = await enedis_adapter.get_client_credentials_token()
    expires_at = datetime.now(UTC) + timedelta(seconds=token_data.get("expires_in", 3600))
    return {**token_data, "expires_at": expires_at}


async def _renew_global_token(bind: Any) -> dict[str, Any]:
    """Renouveler PUIS écrire le jeton, dans la tâche partagée (MED-240, revue Codex).

    Écrire depuis la requête meneuse perdait le jeton quand elle était annulée pendant l'attente Enedis (client
    parti pendant la file 5/s) : le shield gardait l'appel, pas l'écriture. La tâche ouvre sa propre session sur
    le moteur de la requête, après la réponse d'Enedis seulement : aucune connexion tenue pendant l'attente.
    """
    token_data = await _fetch_global_token()
    try:
        async with AsyncSession(bind=bind, expire_on_commit=False) as session:
            # La ligne a pu changer pendant l'attente (autre process) : la relire avant d'écrire
            await _store_global_token(session, await _read_global_token(session), token_data)
    except Exception as e:
        # Jeton valide chez Enedis : servi depuis ce process (_renewal_in_progress), réécrit au prochain renouvellement
        # Type seul : le message d'une erreur SQLAlchemy cite les paramètres liés, donc le jeton
        logger.error(f"[TOKEN ERROR] Jeton global renouvelé mais non écrit en base : {type(e).__name__}")
    return token_data


async def _read_global_token(db: AsyncSession) -> Token | None:
    """Jeton client credentials global (user_id=None, usage_point_id='__global__'), relu depuis la base."""
    result = await db.execute(
        select(Token)
        .where(Token.user_id.is_(None), Token.usage_point_id == "__global__")
        .limit(1)
        # Relu après une attente : l'identity map rendrait sinon l'objet périmé déjà chargé
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


def _global_token_expired(expires_at: datetime) -> bool:
    expires = expires_at.replace(tzinfo=UTC) if expires_at.tzinfo is None else expires_at
    return expires <= datetime.now(UTC)


def _renewal_in_progress() -> "asyncio.Task[dict[str, Any]] | None":
    """Renouvellement partagé encore en cours sur la boucle courante (une tâche d'une autre boucle est ignorée)."""
    task = _global_token_renewal
    if task is None or task.get_loop() is not asyncio.get_running_loop():
        return None
    if task.done():
        if task.cancelled() or task.exception() is not None:
            return None
        # Un renouvellement réussi reste publié tant que son jeton vit : une requête qui a lu le jeton expiré
        # juste avant l'écriture du meneur le reprend au lieu d'en redemander un.
        if task.result()["expires_at"] <= datetime.now(UTC) + GLOBAL_TOKEN_REUSE_MARGIN:
            return None
    return task


def _forget_failed_renewal(task: "asyncio.Task[dict[str, Any]]") -> None:
    """Un échec n'est jamais mémorisé : la requête suivante relance un renouvellement."""
    global _global_token_renewal
    if (task.cancelled() or task.exception() is not None) and _global_token_renewal is task:
        _global_token_renewal = None  # exception() la marque aussi comme lue


async def _store_global_token(db: AsyncSession, token: Token | None, token_data: dict[str, Any]) -> Token | None:
    """Écrire le jeton renouvelé ; un autre process a pu le créer entre-temps (IntegrityError)."""
    from sqlalchemy.exc import IntegrityError

    expires_at = token_data["expires_at"]
    if token:
        token.access_token = token_data["access_token"]
        token.refresh_token = None
        token.token_type = "Bearer"
        token.expires_at = expires_at
        token.scope = token_data.get("scope")
        await db.commit()
        return token

    token = Token(
        user_id=None,  # Global token, not user-specific
        usage_point_id="__global__",
        access_token=token_data["access_token"],
        refresh_token=None,
        token_type="Bearer",
        expires_at=expires_at,
        scope=token_data.get("scope"),
    )
    db.add(token)
    try:
        await db.commit()
    except IntegrityError:
        # Race condition: another process created the token
        await db.rollback()
        token = await _read_global_token(db)
        if not token:
            logger.error("[TOKEN ERROR] Failed to fetch token after race condition")
    return token


async def _resolve_global_token(db: AsyncSession) -> str | TokenError:
    """Lire, ou renouveler, le jeton client credentials global.

    MED-240 : le renouvellement attend la file Enedis 5/s ; il se fait connexion PG rendue (commit avant l'attente)
    et une seule fois par process (futur partagé), les requêtes simultanées attendant le même résultat.
    """
    global _global_token_renewal

    # Deux colonnes et non l'objet (MED-280) : lu à chaque requête Enedis ; le renouvellement relit la ligne entière
    row = (
        await db.execute(
            select(Token.access_token, Token.expires_at)
            .where(Token.user_id.is_(None), Token.usage_point_id == "__global__")
            .limit(1)
        )
    ).one_or_none()
    if row is not None and not _global_token_expired(row.expires_at):
        return str(row.access_token)

    if db.in_transaction():
        await db.commit()  # rend la connexion avant toute attente Enedis

    renewal = _renewal_in_progress()
    leader = renewal is None
    if renewal is None:
        renewal = asyncio.ensure_future(_renew_global_token(db.bind))
        _global_token_renewal = renewal
        renewal.add_done_callback(_forget_failed_renewal)

    return await _await_global_token_renewal(renewal, leader)


async def _await_global_token_renewal(renewal: "asyncio.Task[dict[str, Any]]", leader: bool) -> str | TokenError:
    """Attendre le renouvellement partagé (écrit en base par la tâche) ; seul le meneur journalise un échec."""
    try:
        # shield : l'annulation d'une requête (client parti) n'annule pas le renouvellement attendu par les autres
        token_data = await asyncio.shield(renewal)
        access_token = token_data["access_token"]
    except asyncio.CancelledError:
        raise
    except Exception as e:
        if enedis_refusal_status(e) == 429:
            # File pleine, plafond horaire ou 429 d'Enedis (MED-176) : le client reçoit retry_at, sans trace
            if leader:
                logger.warning(f"[TOKEN] Renouvellement du jeton global refusé : {e}")
            return TokenError(TokenError.ENEDIS_UNAVAILABLE, refusal=e)
        if leader:
            logger.error(f"[TOKEN ERROR] Failed to get client credentials token: {str(e)}")
            import traceback

            traceback.print_exc()
        return TokenError(TokenError.ENEDIS_UNAVAILABLE)

    # Le jeton est écrit en base par la tâche partagée elle-même (_renew_global_token)
    return cast(str, access_token)


# Metering endpoints

def _load_curve(usage_point_id: str, start: str, end: str, points: list[dict], grandeur_metier: str) -> dict:
    """Courbe de charge 2026 (W) reconstruite depuis le cache et les appels Enedis, triée par horodatage"""
    points = sorted((as_point(p) for p in points), key=lambda p: p.get("d", ""))
    return build_measure(
        usage_point_id, start, end, points, grandeur_metier=grandeur_metier, grandeur_physique="PA", unite="W"
    )


def _fresh_then_cached(fresh: list[dict], cached: list[dict]) -> list[dict]:
    """Points frais d'Enedis, puis ceux du cache à un horodatage que la réponse fraîche n'a pas (MED-268).

    Un jour partiel du cache est relu ET redemandé : sans ce filtre, ses points en cache suivaient les
    frais au même horodatage (valeur périmée servie en double). Le jour du passage à l'heure d'hiver,
    02:xx est légitimement vécu deux fois : le front ne distingue plus alors « 02:00 d'été en double »
    de « 02:00 d'été puis d'hiver ». La passerelle, qui connaît encore la source, tranche ici.
    """
    fresh_dates = {point.get("d") for point in fresh}
    return [*fresh, *(point for point in cached if point.get("d") not in fresh_dates)]


def _normalize_cached(endpoint: str, data: Any) -> Any:
    """Réponse mise en cache par l'ancien code (JSON v5, TTL 24 h) convertie au format 2026.

    Convertir à la lecture évite d'invalider tout le cache au déploiement (rafale d'appels
    Enedis, quota de 1000/h). Une réponse déjà au format 2026 est rendue telle quelle.
    """
    if endpoint == "power":
        return v5_to_2026(data, grandeur_metier="CONS", grandeur_physique="PMA", pas="P1D")
    if endpoint == "production_daily":
        return v5_to_2026(data, grandeur_metier="PROD", grandeur_physique="EA", pas="P1D")
    if endpoint == "production_detail":
        return v5_to_2026(data, grandeur_metier="PROD", grandeur_physique="PA")
    if endpoint == "contract":
        return contract_v5_to_2026(data)
    if endpoint == "address":
        return address_v5_to_2026(data)
    if endpoint in ("customer", "contact"):
        return customer_v5_to_2026(data)
    return data


@router.get("/consumption/daily/{usage_point_id}", response_model=APIResponse)
@legacy_v5("measure")
async def get_consumption_daily(
    request: Request,
    usage_point_id: str = Path(
        ...,
        description="Point de livraison (14 chiffres). 💡 **Astuce**: Utilisez d'abord `GET /pdl/` pour lister vos PDL disponibles.",
        openapi_examples={
            "standard_pdl": {
                "summary": "PDL Standard",
                "description": "Un identifiant PDL typique à 14 chiffres",
                "value": "12345678901234"
            },
            "test_pdl": {
                "summary": "PDL Test",
                "description": "PDL de test pour le développement",
                "value": "00000000000000"
            }
        }
    ),
    start: str = Query(
        ...,
        description="Start date (YYYY-MM-DD)",
        openapi_examples={
            "current_year": {
                "summary": "Start of 2024",
                "value": "2024-01-01"
            },
            "recent_month": {
                "summary": "Start of current month",
                "value": "2024-10-01"
            }
        }
    ),
    end: str = Query(
        ...,
        description="End date (YYYY-MM-DD), EXCLUDED like Enedis dateFin: end=today returns data up to yesterday (J-1)",
        openapi_examples={
            "current_year": {
                "summary": "Whole 2024 (end excluded)",
                "value": "2025-01-01"
            },
            "recent_month": {
                "summary": "Whole October 2024 (end excluded)",
                "value": "2024-11-01"
            }
        }
    ),
    use_cache: bool = Query(
        True,
        description=USE_CACHE_DESCRIPTION,
        openapi_examples={
            "with_cache": {
                "summary": "Use cache",
                "description": "Retrieve from cache if available (recommended)",
                "value": True
            },
            "without_cache": {
                "summary": "Fresh data",
                "description": "Fetch fresh data from Enedis API",
                "value": False
            }
        }
    ),
    current_user: User = Depends(get_current_user),
    impersonated_user: Optional[User] = Depends(get_impersonation_context),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Get daily consumption data (max 3 years history)"""

    # Get the encryption key (impersonated user's key if admin is viewing shared data)
    encryption_key = get_encryption_key(current_user, impersonated_user)
    # Get the effective user for PDL ownership check
    effective_user = impersonated_user or current_user

    # Adjust date range: cap end date to today and ensure start is before end
    start, end = adjust_date_range(start, end)

    # Check if date range is within allowed period (3 years for daily endpoint)
    is_valid, error_response = validate_date_range(start, end, max_years=3, endpoint_type="Daily")
    dates_too_old = not is_valid and error_response is not None and error_response.error is not None and error_response.error.code == "DATE_TOO_OLD"

    # If dates are too old, we can only serve from cache
    if dates_too_old and error_response:
        # Try to serve from cache only
        cache_key = f"consumption:daily:{usage_point_id}:{start}:{end}"
        cached_data = await cache_service.get(cache_key, encryption_key)

        if cached_data:
            log_with_pdl("info", usage_point_id, f"[CACHE] Serving old data from cache for ({start} to {end})")
            return APIResponse(
                success=True,
                data=v5_to_2026(cached_data, grandeur_metier="CONS", grandeur_physique="EA", pas="P1D"),
            )
        else:
            # No cache available for old data
            return error_response

    # Check if user is demo - skip token validation for demo users
    _, is_demo = await get_adapter_for_user(effective_user)
    access_token = None

    if not is_demo:
        token_result = await get_valid_token(usage_point_id, effective_user, db)
        if isinstance(token_result, str):
            access_token = token_result
        else:
            return make_token_error_response(token_result)

    # Check rate limit - use route path template instead of actual path
    route = request.scope.get("route")
    endpoint_path = route.path if route else request.url.path
    is_allowed, error_response = await check_rate_limit(current_user.id, use_cache, current_user.is_admin, endpoint_path)
    if not is_allowed:
        assert error_response is not None
        return error_response

    if use_cache:
        # Cache jour par jour partagé avec la puissance max et la production (MED-191) : marqueurs des jours
        # anciens sans mesure (200 vide ou 404 d'Enedis, issue #253), refus mémorisés, plages regroupées
        adapter, is_demo = await get_adapter_for_user(effective_user)
        secret = encryption_key if is_demo else access_token
        unit_cache_key = f"consumption:reading_type:{usage_point_id}"
        points, unit, api_errors, cached_refusal = await cached_daily_points(
            usage_point_id,
            days_between(start, end),
            "consumption:daily",
            unit_cache_key,
            lambda api_start, api_end: adapter.get_consumption_daily(usage_point_id, api_start, api_end, secret),
            encryption_key,
            short_recent_ttl=False,
        )
        if cached_refusal is not None and not points:
            return APIResponse(success=False, error=refusal_detail(cached_refusal))
        if api_errors and not points:
            return APIResponse(success=False, error=ErrorDetail(code="ENEDIS_ERROR", message="; ".join(api_errors)))
        if unit is None:
            unit = ((await cache_service.get(unit_cache_key, encryption_key)) or {}).get("unit") or "Wh"
        points.sort(key=lambda p: p.get("d", ""))
        return APIResponse(
            success=True,
            data=build_measure(
                usage_point_id, start, end, points, grandeur_metier="CONS", grandeur_physique="EA", unite=unit, pas="P1D"
            ),
            error=refusal_detail(cached_refusal, len(points)) if cached_refusal is not None else None,
        )

    all_readings: list[dict[str, Any]] = []
    # Sans cache (use_cache=false) : toute la plage est redemandée, rien n'est mémorisé
    missing_dates = days_between(start, end)

    # Fetch missing data from Enedis only if there are missing dates
    reading_type = None
    refusal: BaseException | None = None
    if missing_dates:
        # Un appel pour tous les trous (MED-131), plage plafonnée : un appel par trou vidait le quota horaire
        date_ranges = grouped_daily_ranges(missing_dates, newest_first=True)
        missing = set(missing_dates)

        log_if_debug(effective_user, "info", f"[API CALL] Fetching {len(missing_dates)} missing dates in {len(date_ranges)} API call(s)", pdl=usage_point_id)

        # Fetch each range from Enedis
        api_errors = []
        queue = list(date_ranges)
        while queue:
            api_start, api_end = queue.pop(0)
            try:
                log_if_debug(effective_user, "info", f"[API CALL] Fetching data from {api_start} to {api_end}", pdl=usage_point_id)

                # Use appropriate adapter based on user type
                adapter, is_demo = await get_adapter_for_user(effective_user)
                if is_demo:
                    # Demo adapter uses client_secret instead of access_token
                    data = await adapter.get_consumption_daily(usage_point_id, api_start, api_end, encryption_key)
                else:
                    data = await adapter.get_consumption_daily(usage_point_id, api_start, api_end, access_token)

                # Erreur métier rendue en dict (avant la mise en service) : elle vaut pour toute la plage regroupée
                if enedis_business_error(data) and (gaps := split_grouped_range(api_start, api_end, missing)):
                    queue[0:0] = gaps[::-1]
                    continue

                # Points (format 2026) et unité de la réponse
                fetched_readings = extract_points(data)
                if measure_unit(data):
                    reading_type = {"unit": measure_unit(data)}

                # Seuls les jours demandés (filtre par missing_dates)
                for reading in fetched_readings:
                    date_str = reading.get("d", "")[:10]
                    if date_str in missing:
                        all_readings.append(reading)

            except Exception as e:
                error_msg = f"Failed to fetch {api_start} to {api_end}: {str(e)}"
                log_fetch_failure("warning", usage_point_id, f"[API ERROR] {error_msg}", e)
                if enedis_http_400(e) and (gaps := split_grouped_range(api_start, api_end, missing)):
                    queue[0:0] = gaps[::-1]  # plage regroupée refusée : chaque trou est redemandé seul (MED-131)
                    continue
                api_errors.append(error_msg)
                # Refus d'accès ou de quota (MED-131) : il vaut pour toutes les plages restantes
                if enedis_refusal_status(e) is not None:
                    refusal = e
                    break
                # Continue with next range instead of failing completely

        # If all API calls failed and we have no cached data, return error
        if refusal is not None and not all_readings:
            return APIResponse(success=False, error=refusal_detail(refusal))
        if api_errors and not all_readings:
            return APIResponse(success=False, error=ErrorDetail(code="ENEDIS_ERROR", message="; ".join(api_errors)))

    # Sort readings by date to ensure chronological order
    all_readings.sort(key=lambda x: x.get("d", ""))

    return APIResponse(
        success=True,
        data=build_measure(
            usage_point_id,
            start,
            end,
            all_readings,
            grandeur_metier="CONS",
            grandeur_physique="EA",
            unite=(reading_type or {}).get("unit") or "Wh",
            pas="P1D",
        ),
        error=refusal_detail(refusal, len(all_readings)) if refusal is not None else None,
    )


@router.get("/consumption/detail/{usage_point_id}", response_model=APIResponse)
@legacy_v5("measure")
async def get_consumption_detail(
    request: Request,
    usage_point_id: str = Path(
        ...,
        description="Point de livraison (14 chiffres). 💡 **Astuce**: Utilisez d'abord `GET /pdl/` pour lister vos PDL disponibles.",
        openapi_examples={
            "standard_pdl": {"summary": "Standard PDL", "value": "12345678901234"},
            "test_pdl": {"summary": "Test PDL", "value": "00000000000000"}
        }
    ),
    start: str = Query(
        ...,
        description="Start date (YYYY-MM-DD)",
        openapi_examples={
            "current_year": {"summary": "Start of 2024", "value": "2024-01-01"},
            "recent_week": {"summary": "Week start", "value": "2024-10-01"}
        }
    ),
    end: str = Query(
        ...,
        description="End date (YYYY-MM-DD), EXCLUDED like Enedis dateFin: end=today returns data up to yesterday (J-1)",
        openapi_examples={
            "current_year": {"summary": "Whole 2024 (end excluded)", "value": "2025-01-01"},
            "recent_week": {"summary": "Week end", "value": "2024-10-07"}
        }
    ),
    use_cache: bool = Query(
        True,
        description=USE_CACHE_DESCRIPTION,
        openapi_examples={
            "with_cache": {"summary": "Use cache", "value": True},
            "without_cache": {"summary": "Fresh data", "value": False}
        }
    ),
    current_user: User = Depends(get_current_user),
    impersonated_user: Optional[User] = Depends(get_impersonation_context),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Get detailed consumption data (load curve) (max 2 years history)

    New cache strategy: Data is cached per individual day instead of per date range.
    This allows cache reuse across different date ranges.
    """
    # Get encryption key and effective user for impersonation support
    encryption_key = get_encryption_key(current_user, impersonated_user)
    effective_user = impersonated_user or current_user

    # Adjust date range: cap end date to today and ensure start is before end
    start, end = adjust_date_range(start, end)

    # Check if date range is within allowed period (2 years for detail endpoint)
    is_valid, error_response = validate_date_range(start, end, max_years=2, endpoint_type="Detail")
    dates_too_old = not is_valid and error_response is not None and error_response.error is not None and error_response.error.code == "DATE_TOO_OLD"

    # All dates in range: [start, end[ (end excluded)
    date_list = days_between(start, end)

    token_result = await get_valid_token(usage_point_id, effective_user, db)
    if isinstance(token_result, str):
        access_token = token_result
    else:
        return make_token_error_response(token_result)

    # Check rate limit - use route path template instead of actual path
    route = request.scope.get("route")
    endpoint_path = route.path if route else request.url.path

    # Cache jour par jour partagé avec /consumption/detail/batch : consumption:detail:daily:{pdl}:{jour}
    # = {readings, expected_count, interval_length, count}. Le nombre de points attendus suit le pas réel du
    # compteur (PT10M : 144, PT15M : 96) : l'ancien cache par horodatage ne cherchait que 48 demi-heures et
    # tronquait ces courbes, puis doublait un jour partiel complété chez Enedis (MED-43)
    today = paris_today()
    cached_readings: list[dict[str, Any]] = []
    missing_dates = []
    partial_days: dict[str, list[dict[str, Any]]] = {}  # jours récents incomplets, servis si Enedis échoue

    if use_cache:
        async for date_str, cached_day in cached_days(
            "consumption:detail:daily", usage_point_id, date_list, encryption_key
        ):
            if isinstance(cached_day, dict) and cached_day.get("readings"):
                readings = [as_point(r) for r in cached_day["readings"]]
                if curve_day_complete(len(readings), cached_day.get("expected_count", 48), date_str, today):
                    cached_readings.extend(readings)
                    continue
                partial_days[date_str] = readings
            missing_dates.append(date_str)
        log_if_debug(effective_user, "debug", f"[CACHE] {len(date_list) - len(missing_dates)}/{len(date_list)} days served from cache", pdl=usage_point_id)
    else:
        missing_dates = date_list

    # If we need to fetch missing dates
    all_readings = []
    api_errors: list[str] = []
    refusal: BaseException | None = None  # MED-131 : refus 401/403/429 qui arrête les plages restantes
    if missing_dates:
        # Only check rate limit if we need to fetch from Enedis
        is_allowed, error_response = await check_rate_limit(current_user.id, use_cache, current_user.is_admin, endpoint_path)
        if not is_allowed:
            # If rate limited and we have some cached data, return what we have
            if cached_readings and dates_too_old:
                log_with_pdl("warning", usage_point_id, "[RATE LIMITED] Returning partial cached data")
                return APIResponse(success=True, data=_load_curve(usage_point_id, start, end, cached_readings, "CONS"))
            assert error_response is not None
            return error_response

        adapter, is_demo = await get_adapter_for_user(effective_user)
        secret = encryption_key if is_demo else access_token

        # Jours anciens refusés en 400 (courbe de charge non souscrite, ADAM-ERR0191 : MED-122) : mémorisés
        # 7 jours comme pour la production, et rendus au client au lieu d'un NO_DATA qui ne dit pas pourquoi.
        # Sans cache, l'appel reste frais : ni lecture ni écriture du cache négatif
        if use_cache:
            missing_dates, api_errors = await skip_rejected_days(
                "consumption:detail:daily", usage_point_id, missing_dates, encryption_key
            )

        # Group consecutive missing dates into ranges [first, last + 1[ to minimize API calls
        date_ranges = missing_ranges(missing_dates)

        # Du plus récent au plus ancien (MED-228), comme le quotidien et le batch : le premier refus de quota
        # arrête les plages restantes, et en heures de pointe l'historique est toujours refusé ; un vieux trou
        # demandé d'abord masquerait J-1. Les points sont triés à la sortie (_load_curve)
        for range_start, range_end in reversed(date_ranges):
            error_key = range_error_key("consumption:detail:daily", usage_point_id, range_start, range_end)
            if use_cache and (cached_error := ((await cache_service.get(error_key, encryption_key)) or {}).get("error")):
                api_errors.append(f"{cached_error} for {range_start} to {range_end}")
                for date_str in days_between(range_start, range_end):
                    all_readings.extend(partial_days.get(date_str, []))
                continue
            try:
                log_with_pdl("info", usage_point_id, f"[FETCH] {range_start} to {range_end} (end excluded)")
                data = await adapter.get_consumption_detail(usage_point_id, range_start, range_end, secret)

                # Check for Enedis error ADAM-ERR0123 (data older than meter activation)
                if isinstance(data, dict) and "error" in data and data["error"] == "ADAM-ERR0123":
                    log_with_pdl("warning", usage_point_id, f"[ENEDIS ERROR] {range_start} to {range_end}: Data anterior to meter activation date")

                    # Save the oldest available date in PDL to avoid future requests
                    from datetime import datetime as dt
                    oldest_date = dt.strptime(range_start, "%Y-%m-%d").date()

                    # Get the PDL and update the oldest_available_data_date
                    pdl_query = await db.execute(
                        select(PDL).where(PDL.usage_point_id == usage_point_id, PDL.user_id == effective_user.id)
                    )
                    pdl = pdl_query.scalar_one_or_none()

                    if pdl:
                        pdl.oldest_available_data_date = oldest_date
                        await db.commit()
                        log_with_pdl("info", usage_point_id, f"[PDL UPDATE] Set oldest_available_data_date to {oldest_date}")

                    # Return error to stop further fetching
                    return APIResponse(
                        success=False,
                        error=ErrorDetail(
                            code="ADAM-ERR0123",
                            message=f"The requested period ({range_start}) cannot be anterior to the meter's last activation date"
                        )
                    )

                # Extract readings (points 2026)
                readings = extract_points(data)
                readings_by_date: dict[str, list[dict[str, Any]]] = {}
                for reading in readings:
                    readings_by_date.setdefault(reading.get("d", "")[:10], []).append(reading)

                if use_cache:
                    for date_str, day_readings in readings_by_date.items():
                        interval_length = day_readings[0].get("p") or "PT30M"
                        cache_data = {
                            "readings": day_readings,
                            "expected_count": EXPECTED_READINGS.get(interval_length, 48),
                            "interval_length": interval_length,
                            "count": len(day_readings),
                        }
                        ttl = recent_cache_ttl(date_str, today, cache_service.ttl)
                        await cache_service.set(f"consumption:detail:daily:{usage_point_id}:{date_str}", cache_data, encryption_key, ttl=ttl)
                    log_with_pdl("info", usage_point_id, f"[CACHE SET] {range_start} to {range_end} ({len(readings)} readings in {len(readings_by_date)} days)")

                all_readings.extend(readings)
                # Jour récent partiel absent de la réponse (Enedis sans erreur mais sans point) : servir le cache
                for date_str in days_between(range_start, range_end):
                    if date_str not in readings_by_date:
                        all_readings.extend(partial_days.get(date_str, []))

            except Exception as e:
                log_fetch_failure("error", usage_point_id, f"[ERROR] Failed to fetch {range_start}-{range_end}: {e}", e)
                api_errors.append(f"Failed to fetch {range_start} to {range_end}: {e}")
                if use_cache and enedis_rejected_range(e, range_end, today):
                    await remember_rejected_range(
                        "consumption:detail:daily",
                        usage_point_id,
                        range_start,
                        range_end,
                        e,
                        lambda probe_start, probe_end: adapter.get_consumption_detail(
                            usage_point_id, probe_start, probe_end, secret
                        ),
                        encryption_key,
                    )
                # Continue with other ranges even if one fails, serving what the cache had for them
                for date_str in days_between(range_start, range_end):
                    all_readings.extend(partial_days.get(date_str, []))
                if enedis_refusal_status(e) is not None:
                    refusal = e
                    break

    # Combine cached readings with newly fetched readings
    all_readings.extend(cached_readings)

    if refusal is not None:
        # Refus d'accès ou de quota : code distinct (et heure de reprise) pour que le client suspende
        if not all_readings:
            return APIResponse(success=False, error=refusal_detail(refusal))
        return APIResponse(
            success=True,
            data=_load_curve(usage_point_id, start, end, all_readings, "CONS"),
            error=refusal_detail(refusal, len(all_readings)),
        )

    if not all_readings:
        if api_errors:
            # Le client local (services/sync.py) lit le code Enedis (ADAM-ERR0191) dans ce message
            return APIResponse(success=False, error=ErrorDetail(code="ENEDIS_ERROR", message="; ".join(api_errors)))
        return APIResponse(success=False, error=ErrorDetail(code="NO_DATA", message="No consumption data available for this period"))

    # Return aggregated result
    return APIResponse(success=True, data=_load_curve(usage_point_id, start, end, all_readings, "CONS"))


@router.get("/consumption/detail/batch/{usage_point_id}", response_model=APIResponse)
async def get_consumption_detail_batch(
    request: Request,
    usage_point_id: str = Path(
        ...,
        description="Point de livraison (14 chiffres). 💡 **Astuce**: Utilisez d'abord `GET /pdl/` pour lister vos PDL disponibles.",
        openapi_examples={
            "standard_pdl": {"summary": "Standard PDL", "value": "12345678901234"},
            "test_pdl": {"summary": "Test PDL", "value": "00000000000000"}
        }
    ),
    start: str = Query(
        ...,
        description="Start date (YYYY-MM-DD) - Can be up to 2 years in the past",
        openapi_examples={
            "two_years": {"summary": "2 years back", "value": "2023-01-01"},
            "recent_month": {"summary": "Recent month", "value": "2024-10-01"}
        }
    ),
    end: str = Query(
        ...,
        description="End date (YYYY-MM-DD), EXCLUDED like Enedis dateFin: end=today returns data up to yesterday (J-1)",
        openapi_examples={
            "today": {"summary": "Today", "value": "2024-12-31"},
            "recent_month": {"summary": "Whole October 2024 (end excluded)", "value": "2024-11-01"}
        }
    ),
    use_cache: bool = Query(
        True,
        description=USE_CACHE_DESCRIPTION,
        openapi_examples={
            "with_cache": {"summary": "Use cache", "value": True},
            "without_cache": {"summary": "Fresh data", "value": False}
        }
    ),
    current_user: User = Depends(get_current_user),
    impersonated_user: Optional[User] = Depends(get_impersonation_context),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """
    Get detailed consumption data (load curve) for a large date range (max 2 years).

    This endpoint automatically splits large date ranges into weekly chunks (7 days max per Enedis API call)
    and returns all data aggregated. This eliminates the need for the frontend to make multiple requests.

    Features:
    - Automatic chunking into 7-day periods (Enedis API limit)
    - Granular day-by-day caching
    - ADAM-ERR0123 error handling with progressive retry
    - Returns all data in a single response
    """
    # Get encryption key and effective user for impersonation support
    encryption_key = get_encryption_key(current_user, impersonated_user)
    effective_user = impersonated_user or current_user

    # Adjust date range: cap end date to today (end excluded) and ensure start is before end
    start, end = adjust_date_range(start, end)

    # IMPORTANT: Enforce 2-year limit from TODAY (not yesterday)
    # Use Paris timezone since Enedis blocks data at midnight Paris time
    from zoneinfo import ZoneInfo
    paris_tz = ZoneInfo("Europe/Paris")
    today_paris = datetime.now(paris_tz).replace(hour=0, minute=0, second=0, microsecond=0)
    # Convert to naive datetime for comparison (remove timezone info)
    today = today_paris.replace(tzinfo=None)
    yesterday = today - timedelta(days=1)
    # Oldest allowed = today - 2 years (exact)
    oldest_allowed = today.replace(year=today.year - 2)

    logger.info(f"[BATCH DATE LIMIT] Today Paris: {today_paris.strftime('%Y-%m-%d %H:%M:%S %Z')}, Yesterday: {yesterday.strftime('%Y-%m-%d')}, Oldest allowed (today - 2 years): {oldest_allowed.strftime('%Y-%m-%d')}")

    # Cap start date to oldest_allowed (2 years from yesterday)
    start_date_obj = datetime.strptime(start, "%Y-%m-%d")
    if start_date_obj < oldest_allowed:
        start = oldest_allowed.strftime("%Y-%m-%d")
        log_with_pdl("warning", usage_point_id, f"[BATCH] Start date adjusted from {start_date_obj.strftime('%Y-%m-%d')} to {start} (2-year limit)")

    # Cap end date to today (end excluded): data only available up to J-1
    end_date_obj = datetime.strptime(end, "%Y-%m-%d")
    if end_date_obj > today:
        end = today.strftime("%Y-%m-%d")
        log_with_pdl("warning", usage_point_id, f"[BATCH] End date adjusted from {end_date_obj.strftime('%Y-%m-%d')} to {end} (end excluded, data only available up to J-1)")

    # Enforce maximum 729 days (today - 2 years to yesterday)
    # This prevents excessive date ranges
    start_date_obj = datetime.strptime(start, "%Y-%m-%d")
    end_date_obj = datetime.strptime(end, "%Y-%m-%d")
    date_range_days = (end_date_obj - start_date_obj).days  # end excluded

    if date_range_days > 729:
        # Adjust start date to be exactly 729 days before end date
        start_date_obj = end_date_obj - timedelta(days=729)  # [start, end[ = 729 days
        start = start_date_obj.strftime("%Y-%m-%d")
        log_with_pdl("warning", usage_point_id, f"[BATCH] Date range exceeded 729 days, adjusted start to {start} (729 days from {end})")

    # Check if date range is within allowed period (2 years for detail endpoint)
    is_valid, error_response = validate_date_range(start, end, max_years=2, endpoint_type="Detail (Batch)")
    if not is_valid:
        assert error_response is not None
        return error_response

    # Get adapter for user (demo or real)
    adapter, is_demo = await get_adapter_for_user(effective_user)

    # Get valid token
    access_token = None
    if not is_demo:
        token_result = await get_valid_token(usage_point_id, effective_user, db)
        if isinstance(token_result, str):
            access_token = token_result
        else:
            return make_token_error_response(token_result)

    # All dates in range: [start, end[ (end excluded)
    all_dates = days_between(start, end)

    log_if_debug(effective_user, "info", f"[BATCH] Requested {len(all_dates)} days from {start} to {end}", pdl=usage_point_id)

    # Check cache for each day using OPTIMIZED per-day cache keys
    # OLD format (slow): consumption:detail:{pdl}:{date}T{hour}:{minute} = single reading (312 queries/day)
    # NEW format (fast): consumption:detail:daily:{pdl}:{date} = all readings for day (1 query/day)
    cached_readings = []
    missing_dates = []
    cache_hit_count = 0
    cache_miss_count = 0
    cache_partial_count = 0

    if use_cache:
        # NEW per-day cache format, read by batches of days (MED-280)
        async for date_str, daily_cached in cached_days(
            "consumption:detail:daily", usage_point_id, all_dates, encryption_key
        ):
            if daily_cached and isinstance(daily_cached, dict) and "readings" in daily_cached:
                day_readings = [as_point(r) for r in daily_cached["readings"]]
                expected_count = daily_cached.get("expected_count", 48)
                min_required = int(expected_count * 0.9)

                if len(day_readings) >= min_required:
                    cached_readings.extend(day_readings)
                    cache_hit_count += 1
                elif len(day_readings) > 0:
                    cached_readings.extend(day_readings)
                    cache_partial_count += 1
                    missing_dates.append(date_str)
                else:
                    cache_miss_count += 1
                    missing_dates.append(date_str)
            else:
                # Cache miss with new format
                cache_miss_count += 1
                missing_dates.append(date_str)
    else:
        missing_dates = all_dates

    # Filter out dates that are too old (> 2 years from yesterday)
    # This can happen if cache contains old data from before the 2-year limit was enforced
    # Reuse the oldest_allowed variable calculated at the beginning of the function (line 797)
    original_missing_count = len(missing_dates)
    missing_dates = [d for d in missing_dates if datetime.strptime(d, "%Y-%m-%d") >= oldest_allowed]

    if original_missing_count > len(missing_dates):
        log_with_pdl("warning", usage_point_id, f"[BATCH] Filtered out {original_missing_count - len(missing_dates)} dates that are too old (> 2 years from yesterday: {oldest_allowed.strftime('%Y-%m-%d')})")

    # Filter out blacklisted dates (dates that have failed > 5 times)
    blacklisted_dates = []
    if missing_dates:
        non_blacklisted_dates = []
        for date in missing_dates:
            if await is_date_blacklisted(usage_point_id, date):
                blacklisted_dates.append(date)
            else:
                non_blacklisted_dates.append(date)

        missing_dates = non_blacklisted_dates

    # Log cache summary report with clear formatting
    log_if_debug(effective_user, "info", "[BATCH CACHE REPORT] ═══════════════════════════════════════════════════════════", pdl=usage_point_id)
    log_if_debug(effective_user, "info", f"[BATCH CACHE REPORT] Period: {start} → {end} ({len(all_dates)} days)", pdl=usage_point_id)
    log_if_debug(effective_user, "info", "[BATCH CACHE REPORT] ───────────────────────────────────────────────────────────", pdl=usage_point_id)
    log_if_debug(effective_user, "info", f"[BATCH CACHE REPORT] ✓ CACHE HIT:     {cache_hit_count:4d} days ({cache_hit_count*100//len(all_dates) if len(all_dates) > 0 else 0:3d}%)", pdl=usage_point_id)
    log_if_debug(effective_user, "info", f"[BATCH CACHE REPORT] ◐ CACHE PARTIAL: {cache_partial_count:4d} days ({cache_partial_count*100//len(all_dates) if len(all_dates) > 0 else 0:3d}%)", pdl=usage_point_id)
    log_if_debug(effective_user, "info", f"[BATCH CACHE REPORT] ✗ CACHE MISS:    {cache_miss_count:4d} days ({cache_miss_count*100//len(all_dates) if len(all_dates) > 0 else 0:3d}%)", pdl=usage_point_id)
    log_if_debug(effective_user, "info", f"[BATCH CACHE REPORT] ⊗ BLACKLISTED:   {len(blacklisted_dates):4d} days ({len(blacklisted_dates)*100//len(all_dates) if len(all_dates) > 0 else 0:3d}%)", pdl=usage_point_id)
    log_if_debug(effective_user, "info", "[BATCH CACHE REPORT] ───────────────────────────────────────────────────────────", pdl=usage_point_id)
    log_if_debug(effective_user, "info", f"[BATCH CACHE REPORT] → TO FETCH:      {len(missing_dates):4d} days (after filtering blacklisted)", pdl=usage_point_id)

    if blacklisted_dates:
        log_if_debug(effective_user, "info", "[BATCH CACHE REPORT] ───────────────────────────────────────────────────────────", pdl=usage_point_id)
        if len(blacklisted_dates) <= 10:
            log_if_debug(effective_user, "info", f"[BATCH CACHE REPORT] Blacklisted dates: {', '.join(blacklisted_dates)}", pdl=usage_point_id)
        else:
            log_if_debug(effective_user, "info", f"[BATCH CACHE REPORT] Blacklisted dates (first 5): {', '.join(blacklisted_dates[:5])}", pdl=usage_point_id)
            log_if_debug(effective_user, "info", f"[BATCH CACHE REPORT] Blacklisted dates (last 5):  {', '.join(blacklisted_dates[-5:])}", pdl=usage_point_id)

    log_if_debug(effective_user, "info", "[BATCH CACHE REPORT] ═══════════════════════════════════════════════════════════", pdl=usage_point_id)

    # Debug: Log first and last missing dates
    if missing_dates:
        log_if_debug(effective_user, "info", f"[BATCH DEBUG] First missing: {missing_dates[0]}, Last missing: {missing_dates[-1]}, Total: {len(missing_dates)}", pdl=usage_point_id)

    # If we have all data from cache, return it immediately
    if not missing_dates:
        log_if_debug(effective_user, "info", "[BATCH] All data served from cache", pdl=usage_point_id)
        return APIResponse(success=True, data=_load_curve(usage_point_id, start, end, cached_readings, "CONS"))

    # Check rate limit only if we need to fetch from Enedis
    route = request.scope.get("route")
    endpoint_path = route.path if route else request.url.path
    is_allowed, error_response = await check_rate_limit(current_user.id, use_cache, current_user.is_admin, endpoint_path)
    if not is_allowed:
        # If rate limited and we have some cached data, return what we have
        if cached_readings:
            log_with_pdl("warning", usage_point_id, "[BATCH RATE LIMITED] Returning partial cached data")
            return APIResponse(
                success=True,
                data=_load_curve(usage_point_id, start, end, cached_readings, "CONS"),
                error=ErrorDetail(code="PARTIAL_DATA", message="Rate limit exceeded. Returning cached data only.")
            )
        assert error_response is not None
        return error_response

    # Split missing dates into weekly chunks (max 7 days per Enedis API call)
    # IMPORTANT: Group only CONSECUTIVE dates together
    # Du plus récent au plus ancien (MED-190) : au premier refus (budget de l'historique, quota), les jours récents
    # sont déjà là
    week_chunks = recent_first_week_chunks(missing_dates)

    total_chunks = len(week_chunks)
    log_if_debug(effective_user, "info", f"[BATCH] Split into {total_chunks} chunks from {len(missing_dates)} missing dates", pdl=usage_point_id)

    # Fetch each chunk from Enedis with retry logic for ADAM-ERR0123
    all_readings = []
    fetched_count = 0
    error_encountered = False
    enedis_refusal: int | None = None  # MED-115 : statut du refus Enedis qui arrête tout le batch
    enedis_retry_at: datetime | None = None  # MED-131 : heure de reprise du refus de quota
    enedis_reason: str | None = None  # MED-131 : refus local (plafond, budget courbes) ou 429 d'Enedis

    for chunk_idx, (chunk_start, chunk_end) in enumerate(week_chunks):
        try:
            # Target end date for this chunk
            chunk_end_date = datetime.strptime(chunk_end, "%Y-%m-%d")

            # Calculate chunk size for logging
            chunk_start_date = datetime.strptime(chunk_start, "%Y-%m-%d")
            chunk_size = (chunk_end_date - chunk_start_date).days + 1
            log_if_debug(effective_user, "info", f"[BATCH FETCH {chunk_idx+1}/{len(week_chunks)}] {chunk_start} to {chunk_end} ({chunk_size} days)", pdl=usage_point_id)

            # Fetch with retry logic for ADAM-ERR0123
            current_start = datetime.strptime(chunk_start, "%Y-%m-%d")
            retry_count = 0
            max_retries = 7
            chunk_data = None

            while current_start <= chunk_end_date and retry_count < max_retries:
                current_start_str = current_start.strftime("%Y-%m-%d")

                # IMPORTANT: Calculate fetch_end for each attempt
                # Add 1 day to get the 23:30 reading of the last day, but respect 7-day Enedis limit
                days_in_period = (chunk_end_date - current_start).days
                if days_in_period > 6:  # More than 7 days (0-6 = 7 days)
                    # Limit to 7 days from current_start
                    fetch_end_date = current_start + timedelta(days=7)
                else:
                    # Use chunk_end + 1 day to get last 23:30 reading
                    fetch_end_date = chunk_end_date + timedelta(days=1)

                # CRITICAL: Never request data beyond today (Enedis returns J-1 data when end=today)
                # We use TODAY (not yesterday) as the cap because Enedis API requires end > start
                # and returns data up to J-1 of the end date
                if fetch_end_date > today:
                    fetch_end_date = today

                fetch_end = fetch_end_date.strftime("%Y-%m-%d")

                # CRITICAL: Enedis requires at least 2 days (start != end)
                # If we would skip, extend start backwards to ensure we have a valid range
                if current_start_str == fetch_end:
                    # Extend start 1 day backwards to get a 2-day range
                    extended_start = current_start - timedelta(days=1)
                    current_start_str = extended_start.strftime("%Y-%m-%d")
                    log_with_pdl("info", usage_point_id, f"[BATCH EXTEND] Extended start from {current_start.strftime('%Y-%m-%d')} to {current_start_str} to ensure min 2-day range")

                try:
                    if is_demo:
                        chunk_data = await adapter.get_consumption_detail(usage_point_id, current_start_str, fetch_end, encryption_key)
                    else:
                        chunk_data = await adapter.get_consumption_detail(usage_point_id, current_start_str, fetch_end, access_token)

                    # Check for errors that should trigger immediate blacklist
                    if isinstance(chunk_data, dict) and "error" in chunk_data:
                        error_code = chunk_data.get("error", "")

                        # no_data_found: Blacklist the entire week immediately
                        if error_code == "no_data_found":
                            log_with_pdl("warning", usage_point_id, f"[BATCH BLACKLIST] no_data_found for {current_start_str} to {fetch_end}, blacklisting entire period")

                            # Blacklist all dates in the requested range
                            current_date = datetime.strptime(current_start_str, "%Y-%m-%d")
                            end_date = datetime.strptime(fetch_end, "%Y-%m-%d")
                            while current_date < end_date:
                                date_str = current_date.strftime("%Y-%m-%d")
                                await blacklist_date(usage_point_id, date_str)
                                current_date += timedelta(days=1)

                            # Skip this entire chunk
                            break

                        # ADAM-ERR0123: Retry with next day
                        elif error_code == "ADAM-ERR0123":
                            log_with_pdl("warning", usage_point_id, f"[BATCH RETRY] ADAM-ERR0123 for {current_start_str}, trying next day...")

                            # Increment fail counter for this date
                            fail_count = await increment_date_fail_count(usage_point_id, current_start_str)
                            log_if_debug(effective_user, "debug", f"[BATCH FAIL COUNT] {current_start_str} now has {fail_count} failures", pdl=usage_point_id)

                            # Blacklist if > 5 failures
                            if fail_count > 5:
                                await blacklist_date(usage_point_id, current_start_str)

                            current_start += timedelta(days=1)
                            retry_count += 1
                            continue

                    # Success! Break out of retry loop
                    break

                except Exception as e:
                    error_msg = str(e)
                    log_fetch_failure("error", usage_point_id, f"[BATCH ERROR] Failed to fetch {current_start_str} to {fetch_end}: {e}", e)

                    # Refus d'accès ou de quota (MED-115) : il vaut pour toutes les semaines restantes,
                    # sans rapport avec la date demandée, donc ni compteur d'échec ni blacklist.
                    refusal = enedis_refusal_status(e)
                    if refusal is not None:
                        enedis_refusal = refusal
                        enedis_retry_at = enedis_refusal_retry_at(e)
                        enedis_reason = enedis_refusal_reason(e)
                        break

                    # Check if this is a no_data_found error - blacklist entire period immediately
                    if "no_data_found" in error_msg:
                        log_with_pdl("warning", usage_point_id, f"[BATCH BLACKLIST] no_data_found for {current_start_str} to {fetch_end}, blacklisting entire period")

                        # Blacklist all dates in the requested range
                        current_date = datetime.strptime(current_start_str, "%Y-%m-%d")
                        end_date = datetime.strptime(fetch_end, "%Y-%m-%d")
                        while current_date < end_date:
                            date_str = current_date.strftime("%Y-%m-%d")
                            await blacklist_date(usage_point_id, date_str)
                            current_date += timedelta(days=1)

                        # Skip this entire chunk
                        break

                    # For other errors: increment fail counter and retry
                    fail_count = await increment_date_fail_count(usage_point_id, current_start_str)
                    log_if_debug(effective_user, "debug", f"[BATCH FAIL COUNT] {current_start_str} now has {fail_count} failures", pdl=usage_point_id)

                    # Blacklist if > 5 failures
                    if fail_count > 5:
                        await blacklist_date(usage_point_id, current_start_str)

                    # Try next day
                    current_start += timedelta(days=1)
                    retry_count += 1

            if enedis_refusal is not None:
                if enedis_reason is None:  # refus local : voir log_fetch_failure
                    log_with_pdl(
                        "warning",
                        usage_point_id,
                        f"[BATCH STOP] Enedis refused (HTTP {enedis_refusal}): batch stopped, "
                        f"{len(week_chunks) - chunk_idx - 1} remaining chunk(s) not requested",
                    )
                error_encountered = True
                break

            # If we exhausted all retries, log and continue to next chunk
            if retry_count >= max_retries:
                log_with_pdl("warning", usage_point_id, f"[BATCH SKIP] Skipped chunk {chunk_start} to {chunk_end} after {retry_count} retries")
                error_encountered = True
                continue

            # Extract readings from chunk_data
            readings = extract_points(chunk_data)

            # Cache readings grouped by day (OPTIMIZED: 1 cache entry per day instead of per timestamp)
            if use_cache and readings:
                # Group readings by date
                readings_by_date: dict[str, list] = {}
                interval_length = "PT30M"  # Default

                for reading in readings:
                    timestamp = reading.get("d", "")
                    if timestamp:
                        # Extract date part (YYYY-MM-DD)
                        date_part = timestamp.replace("T", " ").split(" ")[0]
                        if date_part not in readings_by_date:
                            readings_by_date[date_part] = []
                        readings_by_date[date_part].append(reading)

                        # Detect interval length from first reading
                        if reading.get("p"):
                            interval_length = reading["p"]

                # Determine expected count based on interval
                expected_count = 48  # Default PT30M
                if interval_length == "PT10M":
                    expected_count = 144
                elif interval_length == "PT15M":
                    expected_count = 96
                elif interval_length == "PT30M":
                    expected_count = 48
                elif interval_length == "PT60M":
                    expected_count = 24

                # Store each day's readings as a single cache entry
                for date_str, day_readings in readings_by_date.items():
                    daily_cache_key = f"consumption:detail:daily:{usage_point_id}:{date_str}"
                    cache_data = {
                        "readings": day_readings,
                        "expected_count": expected_count,
                        "interval_length": interval_length,
                        "count": len(day_readings)
                    }
                    await cache_service.set(daily_cache_key, cache_data, encryption_key)

                log_if_debug(effective_user, "debug", f"[BATCH CACHE SET] {chunk_start} to {chunk_end} ({len(readings)} readings in {len(readings_by_date)} days)", pdl=usage_point_id)

            all_readings.extend(readings)
            fetched_count += 1

        except Exception as e:
            log_with_pdl("error", usage_point_id, f"[BATCH ERROR] Failed chunk {chunk_start} to {chunk_end}: {e}")
            error_encountered = True
            # Continue with next chunk

    # Points frais, puis ceux du cache qu'Enedis n'a pas rendus de nouveau (jour partiel redemandé, MED-268)
    all_readings = _fresh_then_cached(all_readings, cached_readings)

    # Sort by timestamp
    all_readings.sort(key=lambda x: x.get("d", ""))

    log_if_debug(effective_user, "info", f"[BATCH COMPLETE] Total readings: {len(all_readings)}, Fetched chunks: {fetched_count}/{len(week_chunks)}", pdl=usage_point_id)

    if enedis_refusal is not None:
        if not all_readings:
            return APIResponse(success=False, error=enedis_refusal_error(enedis_refusal, retry_at=enedis_retry_at, reason=enedis_reason))
        return APIResponse(
            success=True,
            data=_load_curve(usage_point_id, start, end, all_readings, "CONS"),
            error=enedis_refusal_error(enedis_refusal, len(all_readings), enedis_retry_at, enedis_reason),
        )

    if not all_readings:
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="NO_DATA",
                message="No consumption data available for this period. This may be before the meter activation date."
            )
        )

    # Return success with optional warning if some chunks failed
    response_data = _load_curve(usage_point_id, start, end, all_readings, "CONS")

    if error_encountered:
        return APIResponse(
            success=True,
            data=response_data,
            error=ErrorDetail(
                code="PARTIAL_DATA",
                message=f"Some data could not be fetched (possibly before activation date). Returning {len(all_readings)} readings."
            )
        )

    return APIResponse(success=True, data=response_data)


@router.get("/power/{usage_point_id}", response_model=APIResponse)
@legacy_v5("measure")
async def get_max_power(
    request: Request,
    usage_point_id: str = Path(..., description="Point de livraison (14 chiffres). 💡 **Astuce**: Utilisez d'abord `GET /pdl/` pour lister vos PDL disponibles.", openapi_examples={"standard_pdl": {"summary": "Standard PDL", "value": "12345678901234"}, "test_pdl": {"summary": "Test PDL", "value": "00000000000000"}}),
    start: str = Query(..., description="Start date (YYYY-MM-DD)", openapi_examples={"current_year": {"summary": "Start of 2024", "value": "2024-01-01"}, "recent_month": {"summary": "Month start", "value": "2024-10-01"}}),
    end: str = Query(..., description="End date (YYYY-MM-DD), EXCLUDED like Enedis dateFin: end=today returns data up to yesterday (J-1)", openapi_examples={"current_year": {"summary": "Whole 2024 (end excluded)", "value": "2025-01-01"}, "recent_month": {"summary": "Whole October 2024 (end excluded)", "value": "2024-11-01"}}),
    use_cache: bool = Query(True, description=USE_CACHE_DESCRIPTION, openapi_examples={"with_cache": {"summary": "Use cache", "value": True}, "without_cache": {"summary": "Fresh data", "value": False}}),
    current_user: User = Depends(get_current_user),
    impersonated_user: Optional[User] = Depends(get_impersonation_context),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Get maximum power data"""
    # Get encryption key and effective user for impersonation support
    encryption_key = get_encryption_key(current_user, impersonated_user)
    effective_user = impersonated_user or current_user

    # Adjust date range: cap end date to today (end excluded) and ensure start is before end
    start, end = adjust_date_range(start, end)

    token_result = await get_valid_token(usage_point_id, effective_user, db)
    if isinstance(token_result, str):
        access_token = token_result
    else:
        return make_token_error_response(token_result)

    # Check rate limit - use route path template instead of actual path
    route = request.scope.get("route")
    endpoint_path = route.path if route else request.url.path
    is_allowed, error_response = await check_rate_limit(current_user.id, use_cache, current_user.is_admin, endpoint_path)
    if not is_allowed:
        assert error_response is not None
        return error_response

    try:
        requested_dates = days_between(start, end)
    except ValueError as e:
        return APIResponse(
            success=False,
            error=ErrorDetail(code="INVALID_DATE_FORMAT", message=f"Invalid date format. Expected YYYY-MM-DD. Error: {e}"),
        )

    adapter, is_demo = await get_adapter_for_user(effective_user)
    secret = encryption_key if is_demo else access_token

    if not use_cache:
        try:
            data = await adapter.get_max_power(usage_point_id, start, end, secret)
            return APIResponse(success=True, data=data)
        except Exception as e:
            if enedis_refusal_status(e) is not None:
                return APIResponse(success=False, error=refusal_detail(e))
            return APIResponse(success=False, error=ErrorDetail(code="ENEDIS_ERROR", message=str(e)))

    unit_cache_key = f"consumption:max_power_unit:{usage_point_id}"
    points, unit, api_errors, refusal = await cached_daily_points(
        usage_point_id,
        requested_dates,
        "consumption:max_power",
        unit_cache_key,
        lambda api_start, api_end: adapter.get_max_power(usage_point_id, api_start, api_end, secret),
        encryption_key,
    )

    if refusal is not None and not points:
        return APIResponse(success=False, error=refusal_detail(refusal))
    if api_errors and not points:
        return APIResponse(success=False, error=ErrorDetail(code="ENEDIS_ERROR", message="; ".join(api_errors)))

    if unit is None:
        unit = ((await cache_service.get(unit_cache_key, encryption_key)) or {}).get("unit") or "VA"

    points.sort(key=lambda p: p.get("d", ""))
    return APIResponse(
        success=True,
        data=build_measure(usage_point_id, start, end, points, grandeur_metier="CONS", grandeur_physique="PMA", unite=unit, pas="P1D"),
        error=refusal_detail(refusal, len(points)) if refusal is not None else None,
    )


@router.get("/production/daily/{usage_point_id}", response_model=APIResponse)
@legacy_v5("measure")
async def get_production_daily(
    request: Request,
    usage_point_id: str = Path(..., description="Point de livraison (14 chiffres). 💡 **Astuce**: Utilisez d'abord `GET /pdl/` pour lister vos PDL disponibles.", openapi_examples={"standard_pdl": {"summary": "Standard PDL", "value": "12345678901234"}, "test_pdl": {"summary": "Test PDL", "value": "00000000000000"}}),
    start: str = Query(..., description="Start date (YYYY-MM-DD)", openapi_examples={"current_year": {"summary": "Start of 2024", "value": "2024-01-01"}, "recent_month": {"summary": "Month start", "value": "2024-10-01"}}),
    end: str = Query(..., description="End date (YYYY-MM-DD), EXCLUDED like Enedis dateFin: end=today returns data up to yesterday (J-1)", openapi_examples={"current_year": {"summary": "Whole 2024 (end excluded)", "value": "2025-01-01"}, "recent_month": {"summary": "Whole October 2024 (end excluded)", "value": "2024-11-01"}}),
    use_cache: bool = Query(True, description=USE_CACHE_DESCRIPTION, openapi_examples={"with_cache": {"summary": "Use cache", "value": True}, "without_cache": {"summary": "Fresh data", "value": False}}),
    current_user: User = Depends(get_current_user),
    impersonated_user: Optional[User] = Depends(get_impersonation_context),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Get daily production data"""
    # Get encryption key and effective user for impersonation support
    encryption_key = get_encryption_key(current_user, impersonated_user)
    effective_user = impersonated_user or current_user

    # Adjust date range: cap end date to today (end excluded) and ensure start is before end
    start, end = adjust_date_range(start, end)

    token_result = await get_valid_token(usage_point_id, effective_user, db)
    if isinstance(token_result, str):
        access_token = token_result
    else:
        return make_token_error_response(token_result)

    # Check rate limit - use route path template instead of actual path
    route = request.scope.get("route")
    endpoint_path = route.path if route else request.url.path
    is_allowed, error_response = await check_rate_limit(current_user.id, use_cache, current_user.is_admin, endpoint_path)
    if not is_allowed:
        assert error_response is not None
        return error_response

    try:
        requested_dates = days_between(start, end)
    except ValueError as e:
        return APIResponse(
            success=False,
            error=ErrorDetail(code="INVALID_DATE_FORMAT", message=f"Invalid date format. Expected YYYY-MM-DD. Error: {e}"),
        )

    adapter, is_demo = await get_adapter_for_user(effective_user)
    secret = encryption_key if is_demo else access_token

    if not use_cache:
        try:
            data = await adapter.get_production_daily(usage_point_id, start, end, secret)
            return APIResponse(success=True, data=data)
        except Exception as e:
            if enedis_refusal_status(e) is not None:
                return APIResponse(success=False, error=refusal_detail(e))
            return APIResponse(success=False, error=ErrorDetail(code="ENEDIS_ERROR", message=str(e)))

    # Cache jour par jour, comme la puissance max : une fenêtre glissante ne redemande que ses nouveaux jours
    unit_cache_key = f"production:reading_type:{usage_point_id}"
    points, unit, api_errors, refusal = await cached_daily_points(
        usage_point_id,
        requested_dates,
        "production:daily",
        unit_cache_key,
        lambda api_start, api_end: adapter.get_production_daily(usage_point_id, api_start, api_end, secret),
        encryption_key,
    )

    if refusal is not None and not points:
        return APIResponse(success=False, error=refusal_detail(refusal))
    if api_errors and not points:
        return APIResponse(success=False, error=ErrorDetail(code="ENEDIS_ERROR", message="; ".join(api_errors)))

    if unit is None:
        unit = ((await cache_service.get(unit_cache_key, encryption_key)) or {}).get("unit") or "Wh"

    points.sort(key=lambda p: p.get("d", ""))
    return APIResponse(
        success=True,
        data=build_measure(usage_point_id, start, end, points, grandeur_metier="PROD", grandeur_physique="EA", unite=unit, pas="P1D"),
        error=refusal_detail(refusal, len(points)) if refusal is not None else None,
    )


@router.get("/production/detail/{usage_point_id}", response_model=APIResponse)
@legacy_v5("measure")
async def get_production_detail(
    request: Request,
    usage_point_id: str = Path(..., description="Point de livraison (14 chiffres). 💡 **Astuce**: Utilisez d'abord `GET /pdl/` pour lister vos PDL disponibles.", openapi_examples={"standard_pdl": {"summary": "Standard PDL", "value": "12345678901234"}, "test_pdl": {"summary": "Test PDL", "value": "00000000000000"}}),
    start: str = Query(..., description="Start date (YYYY-MM-DD)", openapi_examples={"current_year": {"summary": "Start of 2024", "value": "2024-01-01"}, "recent_week": {"summary": "Week start", "value": "2024-10-01"}}),
    end: str = Query(..., description="End date (YYYY-MM-DD), EXCLUDED like Enedis dateFin: end=today returns data up to yesterday (J-1)", openapi_examples={"current_year": {"summary": "Whole 2024 (end excluded)", "value": "2025-01-01"}, "recent_week": {"summary": "Week end", "value": "2024-10-07"}}),
    use_cache: bool = Query(True, description=USE_CACHE_DESCRIPTION, openapi_examples={"with_cache": {"summary": "Use cache", "value": True}, "without_cache": {"summary": "Fresh data", "value": False}}),
    current_user: User = Depends(get_current_user),
    impersonated_user: Optional[User] = Depends(get_impersonation_context),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Get detailed production data"""
    # Get encryption key and effective user for impersonation support
    encryption_key = get_encryption_key(current_user, impersonated_user)
    effective_user = impersonated_user or current_user

    # Adjust date range: cap end date to today (end excluded) and ensure start is before end
    start, end = adjust_date_range(start, end)

    token_result = await get_valid_token(usage_point_id, effective_user, db)
    if isinstance(token_result, str):
        access_token = token_result
    else:
        return make_token_error_response(token_result)

    # Check rate limit - use route path template instead of actual path
    route = request.scope.get("route")
    endpoint_path = route.path if route else request.url.path
    is_allowed, error_response = await check_rate_limit(current_user.id, use_cache, current_user.is_admin, endpoint_path)
    if not is_allowed:
        assert error_response is not None
        return error_response

    try:
        requested_dates = days_between(start, end)
    except ValueError as e:
        return APIResponse(
            success=False,
            error=ErrorDetail(code="INVALID_DATE_FORMAT", message=f"Invalid date format. Expected YYYY-MM-DD. Error: {e}"),
        )

    adapter, is_demo = await get_adapter_for_user(effective_user)
    secret = encryption_key if is_demo else access_token

    if not use_cache:
        try:
            data = await adapter.get_production_detail(usage_point_id, start, end, secret)
            return APIResponse(success=True, data=data)
        except Exception as e:
            if enedis_refusal_status(e) is not None:
                return APIResponse(success=False, error=refusal_detail(e))
            return APIResponse(success=False, error=ErrorDetail(code="ENEDIS_ERROR", message=str(e)))

    # Cache jour par jour partagé avec /production/detail/batch : production:detail:daily:{pdl}:{jour}
    # = {readings, expected_count, interval_length, count}. Mêmes règles que la puissance max pour les
    # jours absents (récent : redemandé, ancien : marqueur vide) et pour la durée de cache de J-1 et J-2
    today = paris_today()
    points: list[dict[str, Any]] = []
    missing_dates = []
    partial_days: dict[str, list[dict[str, Any]]] = {}  # jours récents incomplets, servis si Enedis échoue
    async for date_str, cached_day in cached_days(
        "production:detail:daily", usage_point_id, requested_dates, encryption_key
    ):
        if cached_day == EMPTY_DAY:
            continue
        if isinstance(cached_day, dict) and cached_day.get("readings"):
            readings = [as_point(r) for r in cached_day["readings"]]
            if curve_day_complete(len(readings), cached_day.get("expected_count", 48), date_str, today):
                points.extend(readings)
                continue
            partial_days[date_str] = readings
        missing_dates.append(date_str)

    missing_dates, api_errors = await skip_rejected_days(
        "production:detail:daily", usage_point_id, missing_dates, encryption_key
    )
    refusal: BaseException | None = None  # MED-131 : refus 401/403/429 qui arrête les plages restantes
    # Du plus récent au plus ancien (MED-228) : un vieux trou refusé en heures de pointe ne masque plus J-1
    for api_start, api_end in reversed(missing_ranges(missing_dates)):
        if refusal is not None:
            break
        error_key = range_error_key("production:detail:daily", usage_point_id, api_start, api_end)
        error = ((await cache_service.get(error_key, encryption_key)) or {}).get("error")
        if not error:
            try:
                data = await adapter.get_production_detail(usage_point_id, api_start, api_end, secret)
                if error := enedis_business_error(data):
                    await cache_service.set(error_key, {"error": error}, encryption_key)
            except Exception as e:
                error = str(e)
                if enedis_refusal_status(e) is not None:
                    refusal = e
                elif enedis_rejected_range(e, api_end, today):
                    await remember_rejected_range(
                        "production:detail:daily",
                        usage_point_id,
                        api_start,
                        api_end,
                        e,
                        lambda probe_start, probe_end: adapter.get_production_detail(
                            usage_point_id, probe_start, probe_end, secret
                        ),
                        encryption_key,
                    )
        if error:
            if refusal is None or enedis_refusal_reason(refusal) is None:  # refus local : voir log_fetch_failure
                log_with_pdl(
                    "warning", usage_point_id, f"[API ERROR] Production detail {api_start} to {api_end}: {error}"
                )
            api_errors.append(f"Failed to fetch {api_start} to {api_end}: {error}")
            for date_str in days_between(api_start, api_end):
                points.extend(partial_days.get(date_str, []))
            continue
        readings_by_date: dict[str, list[dict[str, Any]]] = {}
        for reading in extract_points(data):
            readings_by_date.setdefault(reading.get("d", "")[:10], []).append(reading)
        for date_str in days_between(api_start, api_end):
            day_readings = readings_by_date.get(date_str, [])
            cache_key = f"production:detail:daily:{usage_point_id}:{date_str}"
            if day_readings:
                interval_length = day_readings[0].get("p") or "PT30M"
                cache_data = {
                    "readings": day_readings,
                    "expected_count": EXPECTED_READINGS.get(interval_length, 48),
                    "interval_length": interval_length,
                    "count": len(day_readings),
                }
                ttl = recent_cache_ttl(date_str, today, cache_service.ttl)
                await cache_service.set(cache_key, cache_data, encryption_key, ttl=ttl)
                points.extend(day_readings)
            elif not is_recent_day(date_str, today):
                await cache_service.set(cache_key, EMPTY_DAY, encryption_key)
            else:
                points.extend(partial_days.get(date_str, []))  # jour récent sans point : garder le partiel en cache

    if refusal is not None and not points:
        return APIResponse(success=False, error=refusal_detail(refusal))
    if api_errors and not points:
        return APIResponse(success=False, error=ErrorDetail(code="ENEDIS_ERROR", message="; ".join(api_errors)))

    return APIResponse(
        success=True,
        data=_load_curve(usage_point_id, start, end, points, "PROD"),
        error=refusal_detail(refusal, len(points)) if refusal is not None else None,
    )


@router.get("/production/detail/batch/{usage_point_id}", response_model=APIResponse)
async def get_production_detail_batch(
    request: Request,
    usage_point_id: str = Path(
        ...,
        description="Point de livraison (14 chiffres). 💡 **Astuce**: Utilisez d'abord `GET /pdl/` pour lister vos PDL disponibles.",
        openapi_examples={
            "standard_pdl": {"summary": "Standard PDL", "value": "12345678901234"},
            "test_pdl": {"summary": "Test PDL", "value": "00000000000000"}
        }
    ),
    start: str = Query(
        ...,
        description="Start date (YYYY-MM-DD) - Can be up to 2 years in the past",
        openapi_examples={
            "two_years": {"summary": "2 years back", "value": "2023-01-01"},
            "recent_month": {"summary": "Recent month", "value": "2024-10-01"}
        }
    ),
    end: str = Query(
        ...,
        description="End date (YYYY-MM-DD), EXCLUDED like Enedis dateFin: end=today returns data up to yesterday (J-1)",
        openapi_examples={
            "today": {"summary": "Today", "value": "2024-12-31"},
            "recent_month": {"summary": "Whole October 2024 (end excluded)", "value": "2024-11-01"}
        }
    ),
    use_cache: bool = Query(
        True,
        description=USE_CACHE_DESCRIPTION,
        openapi_examples={
            "with_cache": {"summary": "Use cache", "value": True},
            "without_cache": {"summary": "Fresh data", "value": False}
        }
    ),
    current_user: User = Depends(get_current_user),
    impersonated_user: Optional[User] = Depends(get_impersonation_context),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """
    Get detailed production data (load curve) for a large date range (max 2 years).

    This endpoint automatically splits large date ranges into weekly chunks (7 days max per Enedis API call)
    and returns all data aggregated. This eliminates the need for the frontend to make multiple requests.

    Features:
    - Automatic chunking into 7-day periods (Enedis API limit)
    - Granular day-by-day caching
    - ADAM-ERR0123 error handling with progressive retry
    - Returns all data in a single response
    """
    # Get encryption key and effective user for impersonation support
    encryption_key = get_encryption_key(current_user, impersonated_user)
    effective_user = impersonated_user or current_user

    # Adjust date range: cap end date to today (end excluded) and ensure start is before end
    start, end = adjust_date_range(start, end)

    # IMPORTANT: Enforce 2-year limit from TODAY (not yesterday)
    # Use Paris timezone since Enedis blocks data at midnight Paris time
    from zoneinfo import ZoneInfo
    paris_tz = ZoneInfo("Europe/Paris")
    today_paris = datetime.now(paris_tz).replace(hour=0, minute=0, second=0, microsecond=0)
    # Convert to naive datetime for comparison (remove timezone info)
    today = today_paris.replace(tzinfo=None)
    yesterday = today - timedelta(days=1)
    # Oldest allowed = today - 2 years (exact)
    oldest_allowed = today.replace(year=today.year - 2)

    logger.info(f"[BATCH PRODUCTION DATE LIMIT] Today Paris: {today_paris.strftime('%Y-%m-%d %H:%M:%S %Z')}, Yesterday: {yesterday.strftime('%Y-%m-%d')}, Oldest allowed (today - 2 years): {oldest_allowed.strftime('%Y-%m-%d')}")

    # Cap start date to oldest_allowed (2 years from yesterday)
    start_date_obj = datetime.strptime(start, "%Y-%m-%d")
    if start_date_obj < oldest_allowed:
        start = oldest_allowed.strftime("%Y-%m-%d")
        log_with_pdl("warning", usage_point_id, f"[BATCH PRODUCTION] Start date adjusted from {start_date_obj.strftime('%Y-%m-%d')} to {start} (2-year limit)")

    # Cap end date to today (end excluded): data only available up to J-1
    end_date_obj = datetime.strptime(end, "%Y-%m-%d")
    if end_date_obj > today:
        end = today.strftime("%Y-%m-%d")
        log_with_pdl("warning", usage_point_id, f"[BATCH PRODUCTION] End date adjusted from {end_date_obj.strftime('%Y-%m-%d')} to {end} (end excluded, data only available up to J-1)")

    # Enforce maximum 729 days (today - 2 years to yesterday)
    # This prevents excessive date ranges
    start_date_obj = datetime.strptime(start, "%Y-%m-%d")
    end_date_obj = datetime.strptime(end, "%Y-%m-%d")
    date_range_days = (end_date_obj - start_date_obj).days  # end excluded

    if date_range_days > 729:
        # Adjust start date to be exactly 729 days before end date
        start_date_obj = end_date_obj - timedelta(days=729)  # [start, end[ = 729 days
        start = start_date_obj.strftime("%Y-%m-%d")
        log_with_pdl("warning", usage_point_id, f"[BATCH PRODUCTION] Date range exceeded 729 days, adjusted start to {start} (729 days from {end})")

    # Check if date range is within allowed period (2 years for detail endpoint)
    is_valid, error_response = validate_date_range(start, end, max_years=2, endpoint_type="Production Detail (Batch)")
    if not is_valid:
        assert error_response is not None
        return error_response

    # Get adapter for user (demo or real) - use effective_user for impersonation
    adapter, is_demo = await get_adapter_for_user(effective_user)

    # Get valid token
    access_token = None
    if not is_demo:
        token_result = await get_valid_token(usage_point_id, effective_user, db)
        if isinstance(token_result, str):
            access_token = token_result
        else:
            return make_token_error_response(token_result)

    # All dates in range: [start, end[ (end excluded)
    all_dates = days_between(start, end)

    log_if_debug(effective_user, "info", f"[BATCH PRODUCTION] Requested {len(all_dates)} days from {start} to {end}", pdl=usage_point_id)

    # Check cache for each day using OPTIMIZED per-day cache keys
    # OLD format (slow): production:detail:{pdl}:{date}T{hour}:{minute} = single reading (312 queries/day)
    # NEW format (fast): production:detail:daily:{pdl}:{date} = all readings for day (1 query/day)
    cached_readings = []
    missing_dates = []
    cache_hit_count = 0
    cache_miss_count = 0
    cache_partial_count = 0

    if use_cache:
        # NEW per-day cache format, read by batches of days (MED-280)
        async for date_str, daily_cached in cached_days(
            "production:detail:daily", usage_point_id, all_dates, encryption_key
        ):
            if daily_cached == EMPTY_DAY:
                # Jour ancien sans mesure, marqué par /production/detail : rien à redemander
                cache_hit_count += 1
            elif daily_cached and isinstance(daily_cached, dict) and "readings" in daily_cached:
                day_readings = [as_point(r) for r in daily_cached["readings"]]
                expected_count = daily_cached.get("expected_count", 48)

                if curve_day_complete(len(day_readings), expected_count, date_str, today):
                    cached_readings.extend(day_readings)
                    cache_hit_count += 1
                elif len(day_readings) > 0:
                    cached_readings.extend(day_readings)
                    cache_partial_count += 1
                    missing_dates.append(date_str)
                else:
                    cache_miss_count += 1
                    missing_dates.append(date_str)
            else:
                # Cache miss with new format
                cache_miss_count += 1
                missing_dates.append(date_str)
    else:
        missing_dates = all_dates

    # Filter out dates that are too old (> 2 years from yesterday)
    # This can happen if cache contains old data from before the 2-year limit was enforced
    # Reuse the oldest_allowed variable calculated at the beginning of the function
    original_missing_count = len(missing_dates)
    missing_dates = [d for d in missing_dates if datetime.strptime(d, "%Y-%m-%d") >= oldest_allowed]

    if original_missing_count > len(missing_dates):
        log_with_pdl("warning", usage_point_id, f"[BATCH PRODUCTION] Filtered out {original_missing_count - len(missing_dates)} dates that are too old (> 2 years from yesterday: {oldest_allowed.strftime('%Y-%m-%d')})")

    # Filter out blacklisted dates (dates that have failed > 5 times)
    blacklisted_dates = []
    if missing_dates:
        non_blacklisted_dates = []
        for date in missing_dates:
            if await is_date_blacklisted(usage_point_id, date):
                blacklisted_dates.append(date)
            else:
                non_blacklisted_dates.append(date)

        missing_dates = non_blacklisted_dates

    # Log cache summary report with clear formatting
    log_if_debug(effective_user, "info", "[BATCH PRODUCTION CACHE REPORT] ═══════════════════════════════════════════════════════════", pdl=usage_point_id)
    log_if_debug(effective_user, "info", f"[BATCH PRODUCTION CACHE REPORT] Period: {start} → {end} ({len(all_dates)} days)", pdl=usage_point_id)
    log_if_debug(effective_user, "info", "[BATCH PRODUCTION CACHE REPORT] ───────────────────────────────────────────────────────────", pdl=usage_point_id)
    log_if_debug(effective_user, "info", f"[BATCH PRODUCTION CACHE REPORT] ✓ CACHE HIT:     {cache_hit_count:4d} days ({cache_hit_count*100//len(all_dates) if len(all_dates) > 0 else 0:3d}%)", pdl=usage_point_id)
    log_if_debug(effective_user, "info", f"[BATCH PRODUCTION CACHE REPORT] ◐ CACHE PARTIAL: {cache_partial_count:4d} days ({cache_partial_count*100//len(all_dates) if len(all_dates) > 0 else 0:3d}%)", pdl=usage_point_id)
    log_if_debug(effective_user, "info", f"[BATCH PRODUCTION CACHE REPORT] ✗ CACHE MISS:    {cache_miss_count:4d} days ({cache_miss_count*100//len(all_dates) if len(all_dates) > 0 else 0:3d}%)", pdl=usage_point_id)
    log_if_debug(effective_user, "info", f"[BATCH PRODUCTION CACHE REPORT] ⊗ BLACKLISTED:   {len(blacklisted_dates):4d} days ({len(blacklisted_dates)*100//len(all_dates) if len(all_dates) > 0 else 0:3d}%)", pdl=usage_point_id)
    log_if_debug(effective_user, "info", "[BATCH PRODUCTION CACHE REPORT] ───────────────────────────────────────────────────────────", pdl=usage_point_id)
    log_if_debug(effective_user, "info", f"[BATCH PRODUCTION CACHE REPORT] → TO FETCH:      {len(missing_dates):4d} days (after filtering blacklisted)", pdl=usage_point_id)

    if blacklisted_dates:
        log_if_debug(effective_user, "info", "[BATCH PRODUCTION CACHE REPORT] ───────────────────────────────────────────────────────────", pdl=usage_point_id)
        if len(blacklisted_dates) <= 10:
            log_if_debug(effective_user, "info", f"[BATCH PRODUCTION CACHE REPORT] Blacklisted dates: {', '.join(blacklisted_dates)}", pdl=usage_point_id)
        else:
            log_if_debug(effective_user, "info", f"[BATCH PRODUCTION CACHE REPORT] Blacklisted dates (first 5): {', '.join(blacklisted_dates[:5])}", pdl=usage_point_id)
            log_if_debug(effective_user, "info", f"[BATCH PRODUCTION CACHE REPORT] Blacklisted dates (last 5):  {', '.join(blacklisted_dates[-5:])}", pdl=usage_point_id)

    log_if_debug(effective_user, "info", "[BATCH PRODUCTION CACHE REPORT] ═══════════════════════════════════════════════════════════", pdl=usage_point_id) # Empty line with PDL for better readability

    # If we have all data from cache, return it immediately
    if not missing_dates:
        log_if_debug(effective_user, "info", "[BATCH PRODUCTION] All data served from cache", pdl=usage_point_id)
        return APIResponse(success=True, data=_load_curve(usage_point_id, start, end, cached_readings, "PROD"))

    # Check rate limit only if we need to fetch from Enedis
    route = request.scope.get("route")
    endpoint_path = route.path if route else request.url.path
    is_allowed, error_response = await check_rate_limit(current_user.id, use_cache, current_user.is_admin, endpoint_path)
    if not is_allowed:
        # If rate limited and we have some cached data, return what we have
        if cached_readings:
            log_with_pdl("warning", usage_point_id, "[BATCH PRODUCTION RATE LIMITED] Returning partial cached data")
            return APIResponse(
                success=True,
                data=_load_curve(usage_point_id, start, end, cached_readings, "PROD"),
                error=ErrorDetail(code="PARTIAL_DATA", message="Rate limit exceeded. Returning cached data only.")
            )
        assert error_response is not None
        return error_response

    # Split missing dates into weekly chunks (max 7 days per Enedis API call)
    # IMPORTANT: Group only CONSECUTIVE dates together
    # Du plus récent au plus ancien (MED-190) : au premier refus (budget de l'historique, quota), les jours récents
    # sont déjà là
    week_chunks = recent_first_week_chunks(missing_dates)

    total_chunks = len(week_chunks)
    log_if_debug(effective_user, "info", f"[BATCH PRODUCTION] Split into {total_chunks} chunks from {len(missing_dates)} missing dates", pdl=usage_point_id)

    # Fetch each chunk from Enedis with retry logic for ADAM-ERR0123
    all_readings = []
    fetched_count = 0
    error_encountered = False
    enedis_refusal: int | None = None  # MED-115 : statut du refus Enedis qui arrête tout le batch
    enedis_retry_at: datetime | None = None  # MED-131 : heure de reprise du refus de quota
    enedis_reason: str | None = None  # MED-131 : refus local (plafond, budget courbes) ou 429 d'Enedis

    for chunk_idx, (chunk_start, chunk_end) in enumerate(week_chunks):
        try:
            # Target end date for this chunk
            chunk_end_date = datetime.strptime(chunk_end, "%Y-%m-%d")

            # Calculate chunk size for logging
            chunk_start_date = datetime.strptime(chunk_start, "%Y-%m-%d")
            chunk_size = (chunk_end_date - chunk_start_date).days + 1
            log_if_debug(effective_user, "info", f"[BATCH PRODUCTION FETCH {chunk_idx+1}/{len(week_chunks)}] {chunk_start} to {chunk_end} ({chunk_size} days)", pdl=usage_point_id)

            # Fetch with retry logic for ADAM-ERR0123
            current_start = datetime.strptime(chunk_start, "%Y-%m-%d")
            retry_count = 0
            max_retries = 7
            chunk_data = None

            while current_start <= chunk_end_date and retry_count < max_retries:
                current_start_str = current_start.strftime("%Y-%m-%d")

                # IMPORTANT: Calculate fetch_end for each attempt
                # Add 1 day to get the 23:30 reading of the last day, but respect 7-day Enedis limit
                days_in_period = (chunk_end_date - current_start).days
                if days_in_period > 6:  # More than 7 days (0-6 = 7 days)
                    # Limit to 7 days from current_start
                    fetch_end_date = current_start + timedelta(days=7)
                else:
                    # Use chunk_end + 1 day to get last 23:30 reading
                    fetch_end_date = chunk_end_date + timedelta(days=1)

                # CRITICAL: Never request data beyond today (Enedis returns J-1 data when end=today)
                # We use TODAY (not yesterday) as the cap because Enedis API requires end > start
                # and returns data up to J-1 of the end date
                if fetch_end_date > today:
                    fetch_end_date = today

                fetch_end = fetch_end_date.strftime("%Y-%m-%d")

                # CRITICAL: Enedis requires at least 2 days (start != end)
                # If we would skip, extend start backwards to ensure we have a valid range
                if current_start_str == fetch_end:
                    # Extend start 1 day backwards to get a 2-day range
                    extended_start = current_start - timedelta(days=1)
                    current_start_str = extended_start.strftime("%Y-%m-%d")
                    log_with_pdl("info", usage_point_id, f"[BATCH PRODUCTION EXTEND] Extended start from {current_start.strftime('%Y-%m-%d')} to {current_start_str} to ensure min 2-day range")

                try:
                    if is_demo:
                        chunk_data = await adapter.get_production_detail(usage_point_id, current_start_str, fetch_end, encryption_key)
                    else:
                        chunk_data = await adapter.get_production_detail(usage_point_id, current_start_str, fetch_end, access_token)

                    # Check for errors that should trigger immediate blacklist
                    if isinstance(chunk_data, dict) and "error" in chunk_data:
                        error_code = chunk_data.get("error", "")

                        # no_data_found: Blacklist the entire week immediately
                        if error_code == "no_data_found":
                            log_with_pdl("warning", usage_point_id, f"[BATCH PRODUCTION BLACKLIST] no_data_found for {current_start_str} to {fetch_end}, blacklisting entire period")

                            # Blacklist all dates in the requested range
                            current_date = datetime.strptime(current_start_str, "%Y-%m-%d")
                            end_date = datetime.strptime(fetch_end, "%Y-%m-%d")
                            while current_date < end_date:
                                date_str = current_date.strftime("%Y-%m-%d")
                                await blacklist_date(usage_point_id, date_str)
                                current_date += timedelta(days=1)

                            # Skip this entire chunk
                            break

                        # ADAM-ERR0123: Retry with next day
                        elif error_code == "ADAM-ERR0123":
                            log_with_pdl("warning", usage_point_id, f"[BATCH PRODUCTION RETRY] ADAM-ERR0123 for {current_start_str}, trying next day...")

                            # Increment fail counter for this date
                            fail_count = await increment_date_fail_count(usage_point_id, current_start_str)
                            log_if_debug(effective_user, "debug", f"[BATCH PRODUCTION FAIL COUNT] {current_start_str} now has {fail_count} failures", pdl=usage_point_id)

                            # Blacklist if > 5 failures
                            if fail_count > 5:
                                await blacklist_date(usage_point_id, current_start_str)

                            current_start += timedelta(days=1)
                            retry_count += 1
                            continue

                    # Success! Break out of retry loop
                    break

                except Exception as e:
                    error_msg = str(e)
                    log_fetch_failure("error", usage_point_id, f"[BATCH PRODUCTION ERROR] Failed to fetch {current_start_str} to {fetch_end}: {e}", e)

                    # Refus d'accès ou de quota (MED-115) : il vaut pour toutes les semaines restantes,
                    # sans rapport avec la date demandée, donc ni compteur d'échec ni blacklist.
                    refusal = enedis_refusal_status(e)
                    if refusal is not None:
                        enedis_refusal = refusal
                        enedis_retry_at = enedis_refusal_retry_at(e)
                        enedis_reason = enedis_refusal_reason(e)
                        break

                    # Check if this is a no_data_found error - blacklist entire period immediately
                    if "no_data_found" in error_msg:
                        log_with_pdl("warning", usage_point_id, f"[BATCH PRODUCTION BLACKLIST] no_data_found for {current_start_str} to {fetch_end}, blacklisting entire period")

                        # Blacklist all dates in the requested range
                        current_date = datetime.strptime(current_start_str, "%Y-%m-%d")
                        end_date = datetime.strptime(fetch_end, "%Y-%m-%d")
                        while current_date < end_date:
                            date_str = current_date.strftime("%Y-%m-%d")
                            await blacklist_date(usage_point_id, date_str)
                            current_date += timedelta(days=1)

                        # Skip this entire chunk
                        break

                    # For other errors: increment fail counter and retry
                    fail_count = await increment_date_fail_count(usage_point_id, current_start_str)
                    log_if_debug(effective_user, "debug", f"[BATCH PRODUCTION FAIL COUNT] {current_start_str} now has {fail_count} failures", pdl=usage_point_id)

                    # Blacklist if > 5 failures
                    if fail_count > 5:
                        await blacklist_date(usage_point_id, current_start_str)

                    # Try next day
                    current_start += timedelta(days=1)
                    retry_count += 1

            if enedis_refusal is not None:
                if enedis_reason is None:  # refus local : voir log_fetch_failure
                    log_with_pdl(
                        "warning",
                        usage_point_id,
                        f"[BATCH STOP] Enedis refused (HTTP {enedis_refusal}): batch stopped, "
                        f"{len(week_chunks) - chunk_idx - 1} remaining chunk(s) not requested",
                    )
                error_encountered = True
                break

            # If we exhausted all retries, log and continue to next chunk
            if retry_count >= max_retries:
                log_with_pdl("warning", usage_point_id, f"[BATCH PRODUCTION SKIP] Skipped chunk {chunk_start} to {chunk_end} after {retry_count} retries")
                error_encountered = True
                continue

            # Extract readings from chunk_data
            readings = extract_points(chunk_data)

            # Cache readings grouped by day (OPTIMIZED: 1 cache entry per day instead of per timestamp)
            if use_cache and readings:
                # Group readings by date
                readings_by_date: dict[str, list] = {}
                interval_length = "PT30M"  # Default

                for reading in readings:
                    timestamp = reading.get("d", "")
                    if timestamp:
                        # Extract date part (YYYY-MM-DD)
                        date_part = timestamp.replace("T", " ").split(" ")[0]
                        if date_part not in readings_by_date:
                            readings_by_date[date_part] = []
                        readings_by_date[date_part].append(reading)

                        # Detect interval length from first reading
                        if reading.get("p"):
                            interval_length = reading["p"]

                # Determine expected count based on interval
                expected_count = 48  # Default PT30M
                if interval_length == "PT10M":
                    expected_count = 144
                elif interval_length == "PT15M":
                    expected_count = 96
                elif interval_length == "PT30M":
                    expected_count = 48
                elif interval_length == "PT60M":
                    expected_count = 24

                # Store each day's readings as a single cache entry
                for date_str, day_readings in readings_by_date.items():
                    daily_cache_key = f"production:detail:daily:{usage_point_id}:{date_str}"
                    cache_data = {
                        "readings": day_readings,
                        "expected_count": expected_count,
                        "interval_length": interval_length,
                        "count": len(day_readings)
                    }
                    ttl = recent_cache_ttl(date_str, today, cache_service.ttl)  # J-1 et J-2 : 3 h, comme /production/detail
                    await cache_service.set(daily_cache_key, cache_data, encryption_key, ttl=ttl)

                log_if_debug(effective_user, "debug", f"[BATCH PRODUCTION CACHE SET] {chunk_start} to {chunk_end} ({len(readings)} readings in {len(readings_by_date)} days)", pdl=usage_point_id)

            all_readings.extend(readings)
            fetched_count += 1

        except Exception as e:
            log_with_pdl("error", usage_point_id, f"[BATCH PRODUCTION ERROR] Failed chunk {chunk_start} to {chunk_end}: {e}")
            error_encountered = True
            # Continue with next chunk

    # Points frais, puis ceux du cache qu'Enedis n'a pas rendus de nouveau (jour partiel redemandé, MED-268)
    all_readings = _fresh_then_cached(all_readings, cached_readings)

    # Sort by timestamp
    all_readings.sort(key=lambda x: x.get("d", ""))

    log_if_debug(effective_user, "info", f"[BATCH PRODUCTION COMPLETE] Total readings: {len(all_readings)}, Fetched chunks: {fetched_count}/{len(week_chunks)}", pdl=usage_point_id)

    if enedis_refusal is not None:
        if not all_readings:
            return APIResponse(success=False, error=enedis_refusal_error(enedis_refusal, retry_at=enedis_retry_at, reason=enedis_reason))
        return APIResponse(
            success=True,
            data=_load_curve(usage_point_id, start, end, all_readings, "PROD"),
            error=enedis_refusal_error(enedis_refusal, len(all_readings), enedis_retry_at, enedis_reason),
        )

    if not all_readings:
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="NO_DATA",
                message="No production data available for this period. This may be before the meter activation date."
            )
        )

    # Return success with optional warning if some chunks failed
    response_data = _load_curve(usage_point_id, start, end, all_readings, "PROD")

    if error_encountered:
        return APIResponse(
            success=True,
            data=response_data,
            error=ErrorDetail(
                code="PARTIAL_DATA",
                message=f"Some data could not be fetched (possibly before activation date). Returning {len(all_readings)} readings."
            )
        )

    return APIResponse(success=True, data=response_data)


# Customer data endpoints
@router.get("/contract/{usage_point_id}", response_model=APIResponse)
@legacy_v5("contract")
async def get_contract(
    request: Request,
    usage_point_id: str = Path(..., description="Point de livraison (14 chiffres). 💡 **Astuce**: Utilisez d'abord `GET /pdl/` pour lister vos PDL disponibles.", openapi_examples={"standard_pdl": {"summary": "Standard PDL", "value": "12345678901234"}, "test_pdl": {"summary": "Test PDL", "value": "00000000000000"}}),
    use_cache: bool = Query(True, description=USE_CACHE_DESCRIPTION, openapi_examples={"with_cache": {"summary": "Use cache", "value": True}, "without_cache": {"summary": "Fresh data", "value": False}}),
    current_user: User = Depends(get_current_user),
    impersonated_user: Optional[User] = Depends(get_impersonation_context),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Get contract data"""
    # Get encryption key and effective user for impersonation support
    encryption_key = get_encryption_key(current_user, impersonated_user)
    effective_user = impersonated_user or current_user

    token_result = await get_valid_token(usage_point_id, effective_user, db)
    if isinstance(token_result, str):
        access_token = token_result
    else:
        return make_token_error_response(token_result)

    # Check rate limit - use route path template instead of actual path
    route = request.scope.get("route")
    endpoint_path = route.path if route else request.url.path
    is_allowed, error_response = await check_rate_limit(current_user.id, use_cache, current_user.is_admin, endpoint_path)
    if not is_allowed:
        assert error_response is not None
        return error_response

    # Check cache
    if use_cache:
        cache_key = cache_service.make_cache_key(usage_point_id, "contract")
        cached_data = await cache_service.get(cache_key, encryption_key)
        if cached_data:
            return APIResponse(success=True, data=_normalize_cached("contract", cached_data))

    try:
        log_with_pdl("info", usage_point_id, f"[ENEDIS CONTRACT] Fetching contract (use_cache={use_cache})")

        # Use appropriate adapter based on user type
        adapter, is_demo = await get_adapter_for_user(effective_user)
        if is_demo:
            data = await adapter.get_contract(usage_point_id, encryption_key)
        else:
            data = await adapter.get_contract(usage_point_id, access_token)

        log_with_pdl("info", usage_point_id, "[ENEDIS CONTRACT] Successfully fetched contract data")

        # Cache result
        if use_cache:
            await cache_service.set(cache_key, data, encryption_key)

        return APIResponse(success=True, data=data)
    except Exception as e:
        if enedis_refusal_status(e) == 429:
            # File pleine, plafond horaire ou 429 d'Enedis (MED-176) : ENEDIS_RATE_LIMITED + retry_at, sans trace
            return APIResponse(success=False, error=refusal_detail(e))
        log_with_pdl("error", usage_point_id, f"[ENEDIS CONTRACT ERROR] Error fetching contract: {type(e).__name__}: {str(e)}")
        import traceback
        traceback.print_exc()
        return APIResponse(success=False, error=ErrorDetail(code="ENEDIS_ERROR", message=str(e)))


@router.get("/address/{usage_point_id}", response_model=APIResponse)
@legacy_v5("address")
async def get_address(
    request: Request,
    usage_point_id: str = Path(..., description="Point de livraison (14 chiffres). 💡 **Astuce**: Utilisez d'abord `GET /pdl/` pour lister vos PDL disponibles.", openapi_examples={"standard_pdl": {"summary": "Standard PDL", "value": "12345678901234"}, "test_pdl": {"summary": "Test PDL", "value": "00000000000000"}}),
    use_cache: bool = Query(True, description=USE_CACHE_DESCRIPTION, openapi_examples={"with_cache": {"summary": "Use cache", "value": True}, "without_cache": {"summary": "Fresh data", "value": False}}),
    current_user: User = Depends(get_current_user),
    impersonated_user: Optional[User] = Depends(get_impersonation_context),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Get address data"""
    # Get encryption key and effective user for impersonation support
    encryption_key = get_encryption_key(current_user, impersonated_user)
    effective_user = impersonated_user or current_user

    token_result = await get_valid_token(usage_point_id, effective_user, db)
    if isinstance(token_result, str):
        access_token = token_result
    else:
        return make_token_error_response(token_result)

    # Check rate limit - use route path template instead of actual path
    route = request.scope.get("route")
    endpoint_path = route.path if route else request.url.path
    is_allowed, error_response = await check_rate_limit(current_user.id, use_cache, current_user.is_admin, endpoint_path)
    if not is_allowed:
        assert error_response is not None
        return error_response

    # Check cache
    if use_cache:
        cache_key = cache_service.make_cache_key(usage_point_id, "address")
        cached_data = await cache_service.get(cache_key, encryption_key)
        if cached_data:
            return APIResponse(success=True, data=_normalize_cached("address", cached_data))

    try:
        # Use appropriate adapter based on user type
        adapter, is_demo = await get_adapter_for_user(effective_user)
        if is_demo:
            data = await adapter.get_address(usage_point_id, encryption_key)
        else:
            data = await adapter.get_address(usage_point_id, access_token)

        # Cache result
        if use_cache:
            await cache_service.set(cache_key, data, encryption_key)

        return APIResponse(success=True, data=data)
    except Exception as e:
        if enedis_refusal_status(e) == 429:
            # File pleine, plafond horaire ou 429 d'Enedis (MED-176) : ENEDIS_RATE_LIMITED + retry_at
            return APIResponse(success=False, error=refusal_detail(e))
        return APIResponse(success=False, error=ErrorDetail(code="ENEDIS_ERROR", message=str(e)))


@router.get("/customer/{usage_point_id}", response_model=APIResponse)
async def get_customer(
    request: Request,
    usage_point_id: str = Path(..., description="Point de livraison (14 chiffres). 💡 **Astuce**: Utilisez d'abord `GET /pdl/` pour lister vos PDL disponibles.", openapi_examples={"standard_pdl": {"summary": "Standard PDL", "value": "12345678901234"}, "test_pdl": {"summary": "Test PDL", "value": "00000000000000"}}),
    use_cache: bool = Query(True, description=USE_CACHE_DESCRIPTION, openapi_examples={"with_cache": {"summary": "Use cache", "value": True}, "without_cache": {"summary": "Fresh data", "value": False}}),
    current_user: User = Depends(get_current_user),
    impersonated_user: Optional[User] = Depends(get_impersonation_context),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Get customer identity data"""
    # Get encryption key and effective user for impersonation support
    encryption_key = get_encryption_key(current_user, impersonated_user)
    effective_user = impersonated_user or current_user

    token_result = await get_valid_token(usage_point_id, effective_user, db)
    if isinstance(token_result, str):
        access_token = token_result
    else:
        return make_token_error_response(token_result)

    # Check rate limit - use route path template instead of actual path
    route = request.scope.get("route")
    endpoint_path = route.path if route else request.url.path
    is_allowed, error_response = await check_rate_limit(current_user.id, use_cache, current_user.is_admin, endpoint_path)
    if not is_allowed:
        assert error_response is not None
        return error_response

    # Check cache
    if use_cache:
        cache_key = cache_service.make_cache_key(usage_point_id, "customer")
        cached_data = await cache_service.get(cache_key, encryption_key)
        if cached_data:
            return APIResponse(success=True, data=_normalize_cached("customer", cached_data))

    try:
        # Use appropriate adapter based on user type
        adapter, is_demo = await get_adapter_for_user(effective_user)
        if is_demo:
            data = await adapter.get_customer(usage_point_id, encryption_key)
        else:
            data = await adapter.get_customer(usage_point_id, access_token)

        # Cache result
        if use_cache:
            await cache_service.set(cache_key, data, encryption_key)

        return APIResponse(success=True, data=data)
    except Exception as e:
        if enedis_refusal_status(e) == 429:
            # File pleine, plafond horaire ou 429 d'Enedis (MED-176) : ENEDIS_RATE_LIMITED + retry_at
            return APIResponse(success=False, error=refusal_detail(e))
        return APIResponse(success=False, error=ErrorDetail(code="ENEDIS_ERROR", message=str(e)))


@router.get("/contact/{usage_point_id}", response_model=APIResponse)
async def get_contact(
    request: Request,
    usage_point_id: str = Path(..., description="Point de livraison (14 chiffres). 💡 **Astuce**: Utilisez d'abord `GET /pdl/` pour lister vos PDL disponibles.", openapi_examples={"standard_pdl": {"summary": "Standard PDL", "value": "12345678901234"}, "test_pdl": {"summary": "Test PDL", "value": "00000000000000"}}),
    use_cache: bool = Query(True, description=USE_CACHE_DESCRIPTION, openapi_examples={"with_cache": {"summary": "Use cache", "value": True}, "without_cache": {"summary": "Fresh data", "value": False}}),
    current_user: User = Depends(get_current_user),
    impersonated_user: Optional[User] = Depends(get_impersonation_context),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Get customer contact data"""
    # Get encryption key and effective user for impersonation support
    encryption_key = get_encryption_key(current_user, impersonated_user)
    effective_user = impersonated_user or current_user

    token_result = await get_valid_token(usage_point_id, effective_user, db)
    if isinstance(token_result, str):
        access_token = token_result
    else:
        return make_token_error_response(token_result)

    # Check rate limit - use route path template instead of actual path
    route = request.scope.get("route")
    endpoint_path = route.path if route else request.url.path
    is_allowed, error_response = await check_rate_limit(current_user.id, use_cache, current_user.is_admin, endpoint_path)
    if not is_allowed:
        assert error_response is not None
        return error_response

    # Check cache
    if use_cache:
        cache_key = cache_service.make_cache_key(usage_point_id, "contact")
        cached_data = await cache_service.get(cache_key, encryption_key)
        if cached_data:
            return APIResponse(success=True, data=_normalize_cached("contact", cached_data))

    try:
        # Use appropriate adapter based on user type
        adapter, is_demo = await get_adapter_for_user(effective_user)
        if is_demo:
            data = await adapter.get_contact(usage_point_id, encryption_key)
        else:
            data = await adapter.get_contact(usage_point_id, access_token)

        # Cache result
        if use_cache:
            await cache_service.set(cache_key, data, encryption_key)

        return APIResponse(success=True, data=data)
    except Exception as e:
        if enedis_refusal_status(e) == 429:
            # File pleine, plafond horaire ou 429 d'Enedis (MED-176) : ENEDIS_RATE_LIMITED + retry_at
            return APIResponse(success=False, error=refusal_detail(e))
        return APIResponse(success=False, error=ErrorDetail(code="ENEDIS_ERROR", message=str(e)))


# Cache management
@router.delete("/cache/{usage_point_id}", response_model=APIResponse)
async def delete_cache(
    usage_point_id: str = Path(..., description="Point de livraison (14 chiffres). 💡 **Astuce**: Utilisez d'abord `GET /pdl/` pour lister vos PDL disponibles.", openapi_examples={"standard_pdl": {"summary": "Standard PDL", "value": "12345678901234"}, "test_pdl": {"summary": "Test PDL", "value": "00000000000000"}}),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Delete all cached data for a usage point"""
    # Verify PDL ownership
    if not await verify_pdl_ownership(usage_point_id, current_user, db):
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="ACCESS_DENIED",
                message="Access denied: You do not own this PDL."
            )
        )
    # Termine la transaction de lecture AVANT le SCAN Valkey (MED-258) : sinon la session reste « idle in
    # transaction » pendant tout le parcours du keyspace (des dizaines de secondes en prod, MED-141).
    await db.commit()

    # Delete all consumption cache keys for this PDL
    # Cache keys format: consumption:detail:{usage_point_id}:{date}
    # Mesures (par jour, par point, unité) et réponses entières (make_cache_key : "{pdl}:<endpoint>...")
    patterns = [f"consumption:*:{usage_point_id}*", f"production:*:{usage_point_id}*", f"{usage_point_id}:*"]
    # Un seul parcours du keyspace pour les trois motifs (MED-141 : un SCAN par motif = 3 x 65 s)
    deleted_keys = await cache_service.delete_patterns(patterns)

    response = CacheDeleteResponse(
        success=True, deleted_keys=deleted_keys, message=f"Deleted {deleted_keys} cached entries"
    )

    return APIResponse(success=True, data=response.model_dump())

"""Plafond horaire des appels Enedis de la passerelle (MED-131).

Enedis limite chaque API à 5 appels/s ET 1000 appels/h pour TOUT le client_id de la passerelle. Le 5/s
est tenu par `RateLimiter` (adapters/enedis.py) ; ce module tient l'heure :

- un compteur par API et par heure UTC, partagé par tous les processus dans Valkey (repli en mémoire si
  Valkey est absent ou en panne : une panne Valkey ne coupe jamais le service), consulté AVANT l'appel ;
- une part du plafond réservée aux courbes de charge, pour qu'un premier import ne vide pas l'heure ;
- une pause après un 429 d'Enedis : jusqu'à l'heure annoncée (en-tête Retry-After, ou « Call threshold
  allowed on HH:MM:SS » dans le corps, heure de Paris), sinon ENEDIS_429_PAUSE_SECONDS ;
- une mesure durable : synthèse de l'heure écoulée (`[ENEDIS STATS]`) et corps du premier 429 de l'heure
  (`[ENEDIS 429]`), les logs de prod tournant en moins de 2 h 30.

Un refus local lève `EnedisRateLimited` (statut 429, `retry_at`) sans appeler Enedis ni consommer le quota.
"""

import logging
import math
import os
import re
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx
from redis.exceptions import RedisError

from ..config import settings

logger = logging.getLogger(__name__)

PARIS = ZoneInfo("Europe/Paris")
KEY_PREFIX = "enedis:quota"
COUNTER_TTL_SECONDS = 2 * 3600
# Une heure de reprise lue chez Enedis au-delà de cette durée est tenue pour suspecte : le quota est horaire
MAX_PAUSE = timedelta(hours=2)
_THRESHOLD = re.compile(r"allowed on\s+(\d{1,2}):(\d{2})(?::(\d{2}))?", re.IGNORECASE)
# Pannes Valkey qui font retomber sur la mémoire locale. ConnectionError builtin hérite d'OSError ;
# une commande inconnue (AttributeError) reste une erreur de programmation et remonte
_STORE_ERRORS = (RedisError, OSError)


def now() -> datetime:
    """Horloge UTC du module (remplacée dans les tests)."""
    return datetime.now(UTC)


class EnedisRateLimited(Exception):
    """Appel Enedis refusé localement : plafond horaire, budget des courbes ou pause après un 429."""

    status = 429

    def __init__(self, retry_at: datetime, reason: str = "hourly_limit") -> None:
        super().__init__(f"Enedis call withheld by the gateway ({reason}) until {retry_at.isoformat()}")
        self.retry_at = retry_at
        self.reason = reason


# État local du processus : repli des compteurs et des pauses, et statistiques de l'heure courante
_counts: dict[str, int] = {}
_pauses: dict[str, int] = {}
_stats: dict[str, dict[str, int]] = {}
_stats_hour: datetime | None = None
_logged_429_hour: datetime | None = None


def reset() -> None:
    """Vide l'état local (tests, redémarrage à chaud)."""
    global _stats_hour, _logged_429_hour
    _counts.clear()
    _pauses.clear()
    _stats.clear()
    _stats_hour = None
    _logged_429_hour = None


def api_of(url: str) -> str | None:
    """API Enedis d'une URL (premier segment du chemin), None pour l'OAuth qui n'est pas plafonné."""
    first = urlparse(url).path.strip("/").split("/", 1)[0]
    if not first or first.startswith("oauth"):
        return None
    return first


def is_load_curve(url: str) -> bool:
    path = urlparse(url).path
    return "courbe_de_charge" in path or "load_curve" in path


def _hour_start(instant: datetime) -> datetime:
    return instant.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def _counter_key(hour: datetime, api: str) -> str:
    return f"{KEY_PREFIX}:{hour:%Y%m%d%H}:{api}"


def _pause_key(api: str) -> str:
    return f"{KEY_PREFIX}:pause:{api}"


def _store() -> Any:
    from .cache import cache_service

    return cache_service.redis_client


def _store_failed(action: str, error: BaseException) -> None:
    logger.warning(f"[ENEDIS QUOTA] Valkey indisponible ({action}) : repli en mémoire locale ({error})")


async def _get_int(key: str, local: dict[str, int]) -> int:
    client = _store()
    if client is not None:
        try:
            value = await client.get(key)
            return int(value) if value is not None else 0
        except _STORE_ERRORS as e:
            _store_failed("lecture", e)
    return local.get(key, 0)


async def _incr(key: str) -> int:
    """Incrémente et rend la nouvelle valeur : atomique dans Valkey, entre coroutines comme entre processus."""
    client = _store()
    if client is not None:
        try:
            value = int(await client.incr(key))
            await client.expire(key, COUNTER_TTL_SECONDS)
            return value
        except _STORE_ERRORS as e:
            _store_failed("compteur", e)
    _counts[key] = _counts.get(key, 0) + 1
    return _counts[key]


async def _pause_until(api: str, current: datetime) -> datetime | None:
    key = _pause_key(api)
    epoch = await _get_int(key, _pauses)
    if epoch and epoch > current.timestamp():
        return datetime.fromtimestamp(epoch, UTC)
    return None


async def _set_pause(api: str, until: datetime, current: datetime) -> None:
    key = _pause_key(api)
    epoch = math.ceil(until.timestamp())
    seconds = max(1, math.ceil(epoch - current.timestamp()))
    client = _store()
    if client is not None:
        try:
            await client.set(key, epoch, ex=seconds)
            return
        except _STORE_ERRORS as e:
            _store_failed("pause", e)
    _pauses[key] = epoch


def _stat(api: str, bucket: str) -> None:
    family = _stats.setdefault(api, {})
    family[bucket] = family.get(bucket, 0) + 1


async def _roll_hour(current: datetime) -> None:
    """Au changement d'heure, journalise la synthèse de l'heure écoulée (une ligne) et repart à zéro."""
    global _stats_hour
    hour = _hour_start(current)
    if _stats_hour is None:
        _stats_hour = hour
        return
    if hour == _stats_hour:
        return
    if _stats:
        families = []
        for api, buckets in sorted(_stats.items()):
            detail = " ".join(f"{bucket}={count}" for bucket, count in sorted(buckets.items()))
            total = await _get_int(_counter_key(_stats_hour, api), _counts)
            families.append(f"{api} {detail} gateway_total={total}")
        # WARNING et non INFO : la liste INFO des logs dans Valkey (MED-89) garde 1000 lignes et tourne en moins
        # de 2 h 30 en prod, celle des WARNING en garde 5000 ; une ligne par heure, c'est la preuve durable
        logger.warning(f"[ENEDIS STATS] {_stats_hour:%Y-%m-%d %H:%M} UTC pid={os.getpid()} " + " ; ".join(families))
    _stats.clear()
    for key in [k for k in _counts if not k.startswith(_counter_key(hour, ""))]:
        del _counts[key]
    _stats_hour = hour


def _load_curve_budget(limit: int) -> int | None:
    share = settings.ENEDIS_LOAD_CURVE_HOURLY_SHARE
    if not 0 < share < 1:
        return None  # 0 ou 1 : pas de budget séparé, les courbes partagent tout le plafond
    return max(1, int(limit * share + 1e-9))


async def acquire(url: str) -> str | None:
    """Autorise un appel Enedis ou lève EnedisRateLimited. Renvoie l'API comptée (None : appel non plafonné).

    Compteurs incrémentés D'ABORD puis comparés (pas de course lecture/écriture entre processus). Un refus
    local ne consomme rien d'utile : il ne gonfle qu'un compteur déjà épuisé pour l'heure (budget des
    courbes refusé : le total n'est pas touché, les autres mesures gardent leur part).
    """
    api = api_of(url)
    if api is None:
        return None
    current = now()
    await _roll_hour(current)

    pause = await _pause_until(api, current)
    if pause is not None:
        _stat(api, "short_circuit")
        raise EnedisRateLimited(pause, reason="enedis_429")

    limit = settings.ENEDIS_HOURLY_LIMIT
    if limit > 0:
        hour = _hour_start(current)
        next_hour = hour + timedelta(hours=1)
        key = _counter_key(hour, api)
        budget = _load_curve_budget(limit) if is_load_curve(url) else None
        if budget is not None and await _incr(f"{key}:load_curve") > budget:
            _stat(api, "short_circuit")
            raise EnedisRateLimited(next_hour, reason="load_curve_budget")
        if await _incr(key) > limit:
            _stat(api, "short_circuit")
            raise EnedisRateLimited(next_hour, reason="hourly_limit")
    return api


def retry_at_of(response: httpx.Response, current: datetime) -> datetime:
    """Heure de reprise annoncée par un 429 d'Enedis, sinon pause courte (ENEDIS_429_PAUSE_SECONDS)."""
    retry_at: datetime | None = None
    header = (response.headers.get("Retry-After") or "").strip()
    if header.isdigit():
        retry_at = current + timedelta(seconds=int(header))
    elif header:
        try:
            parsed = parsedate_to_datetime(header)
            retry_at = (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).astimezone(UTC)
        except (TypeError, ValueError):
            retry_at = None
    if retry_at is None:
        try:
            body = response.text or ""
        except Exception:  # corps illisible (flux non lu) : pause courte
            body = ""
        if match := _THRESHOLD.search(body):
            local = current.astimezone(PARIS)
            candidate = local.replace(
                hour=int(match.group(1)), minute=int(match.group(2)), second=int(match.group(3) or 0), microsecond=0
            )
            if candidate <= local:
                candidate += timedelta(days=1)
            retry_at = candidate.astimezone(UTC)
    if retry_at is None or retry_at <= current or retry_at - current > MAX_PAUSE:
        retry_at = current + timedelta(seconds=settings.ENEDIS_429_PAUSE_SECONDS)
    return retry_at


async def record(api: str, url: str, response: httpx.Response) -> datetime | None:
    """Compte la réponse d'Enedis ; sur un 429, arme la pause et renvoie l'heure de reprise."""
    global _logged_429_hour
    _stat(api, str(response.status_code))
    if response.status_code != 429:
        return None
    current = now()
    retry_at = retry_at_of(response, current)
    await _set_pause(api, retry_at, current)
    hour = _hour_start(current)
    if _logged_429_hour != hour:
        _logged_429_hour = hour
        try:
            body = (response.text or "")[:1000]
        except Exception:
            body = "<illisible>"
        # En-têtes de la RÉPONSE seulement : ceux de la requête portent le jeton
        logger.warning(
            f"[ENEDIS 429] {urlparse(url).path} pause jusqu'à {retry_at.isoformat()} "
            f"headers={dict(response.headers)} body={body!r}"
        )
    else:
        logger.info(f"[ENEDIS 429] {urlparse(url).path} pause jusqu'à {retry_at.isoformat()}")
    return retry_at


def record_error(api: str) -> None:
    """Appel parti sans réponse HTTP (réseau, délai) : compté à part dans la synthèse."""
    _stat(api, "network_error")


async def snapshot() -> dict[str, dict[str, int]]:
    """Compteurs de l'heure courante par API (statut HTTP, « short_circuit »), pour ce processus."""
    await _roll_hour(now())
    return {api: dict(buckets) for api, buckets in _stats.items()}

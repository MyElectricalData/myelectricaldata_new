"""Admission des appels Enedis partagée par tous les processus de la passerelle (MED-174).

Enedis plafonne le client_id de la passerelle à 5 appels/s : avec plusieurs pods, un limiteur en mémoire par
processus laisserait partir 5/s x N. Ce module tient le plafond pour TOUTE la passerelle :

- **un seul seau global** dans Valkey (choix du 2026-12-07 : débit inchangé, toutes API confondues ; le
  plafond 1000/h reste compté par API dans `enedis_quota`). Algorithme de fenêtre glissante par créneaux :
  chaque appel réserve `max(maintenant, créneau d'il y a N appels + 1 s)`, soit au plus N appels dans
  n'importe quelle fenêtre d'une seconde, comme l'ancien `RateLimiter`. Le script Lua réserve atomiquement,
  sur l'horloge de Valkey (commune aux pods) ;
- **la borne de file de MED-176** (`ENEDIS_QUEUE_MAX_WAIT`, budget de requête, gigue) s'applique aussi au créneau
  partagé : un appel qui devrait attendre plus est refusé tout de suite (`EnedisRateLimited`, raison
  `queue_full`, `retry_at`), sans réserver de créneau, donc sans repousser les suivants ;
- **un plafond d'appels en vol par utilisateur** (`ENEDIS_USER_MAX_INFLIGHT`, par processus) : un compte ne
  peut pas occuper toute la file. Au-delà : refus `user_inflight`, même contrat que le refus horaire ;
- **un repli local prudent** si Valkey est absent ou en panne (`ENEDIS_FALLBACK_RATE` par processus, à
  régler sous 5 / nombre de pods) : la panne ne coupe pas le service et ne dépasse pas le plafond. Chaque
  admission retente Valkey (pas de coupe-circuit) ;
- **le partage des appels identiques en cours** (`coalesce`) : N demandes simultanées de la même donnée
  font UN appel Enedis. Rien n'est gardé après la fin de l'appel (pas un cache).
"""

import asyncio
import logging
import random
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from typing import Any, TypeVar

from redis.exceptions import RedisError

from ..config import settings
from .enedis_quota import EnedisRateLimited

logger = logging.getLogger(__name__)

T = TypeVar("T")

KEY = "enedis:admission:slots"
PERIOD_MS = 1000
# Valeur de ENEDIS_QUEUE_MAX_WAIT = 0 (file sans borne) et des appels `bounded=False` : une heure, jamais un refus
UNBOUNDED_WAIT_SECONDS = 3600.0
# Refus propres à l'admission et à la file, inconnus des compteurs d'enedis_quota (MED-280)
REFUSAL_REASONS = frozenset({"queue_full", "user_inflight"})
# Une ligne « Valkey indisponible » à l'entrée dans chaque sorte de panne, puis une par minute (avec le nombre d'admissions tues)
FALLBACK_LOG_INTERVAL_SECONDS = 60.0
_STORE_ERRORS = (RedisError, OSError)

# Utilisateur de la requête en cours, posé par le routeur (check_rate_limit) : None = appel sans compte
current_user: ContextVar[str | None] = ContextVar("enedis_current_user", default=None)

# Contrat : eval rend UN entier, l'attente en ms avant l'admission (0 = tout de suite) ; un entier NÉGATIF est
# un refus (file pleine), sa valeur absolue l'attente estimée, et aucun créneau n'est réservé.
# Liste KEYS[1] = les N derniers créneaux réservés (ms, horloge Valkey), croissants.
ADMISSION_LUA = """
if redis.replicate_commands then pcall(redis.replicate_commands) end
local key = KEYS[1]
local limit = tonumber(ARGV[1])
local period = tonumber(ARGV[2])
local max_wait = tonumber(ARGV[3])
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local n = redis.call('LLEN', key)
local slot = now
if n >= limit then
  local ref = tonumber(redis.call('LINDEX', key, n - limit))
  if ref + period > slot then slot = ref + period end
end
if n > 0 then
  local last = tonumber(redis.call('LINDEX', key, -1))
  if last > slot then slot = last end
end
local wait = slot - now
if wait > max_wait then
  if wait < 1 then wait = 1 end
  return -wait
end
redis.call('RPUSH', key, slot)
redis.call('LTRIM', key, -limit, -1)
redis.call('PEXPIRE', key, wait + period + 1000)
return wait
"""


class _LocalWindow:
    """Même fenêtre glissante, en mémoire du processus (repli sans Valkey)."""

    def __init__(self) -> None:
        self.slots: list[float] = []

    def reserve(self, limit: int, max_wait: float, period: float = PERIOD_MS / 1000) -> float:
        """Rend l'attente en secondes (négative = refus, rien réservé). Sans await : atomique dans la boucle."""
        now = time.monotonic()
        slot = now
        if len(self.slots) >= limit:
            slot = max(slot, self.slots[-limit] + period)
        if self.slots:
            slot = max(slot, self.slots[-1])
        wait = slot - now
        if wait > max_wait:
            return -max(wait, 0.001)
        self.slots.append(slot)
        del self.slots[:-limit]
        return wait


_local = _LocalWindow()
_inflight: dict[str, int] = {}
_fallback_logged: dict[str, tuple[float, int]] = {}
_fallback_kind: str | None = None  # sorte de panne en cours (None : Valkey répondait au dernier appel)
class _Shared:
    """Appel commun en cours et nombre de demandeurs qui l'attendent."""

    def __init__(self, task: "asyncio.Task[Any]") -> None:
        self.task = task
        self.waiters = 0
        self.abandoned = False  # le dernier demandeur est parti et a annulé l'appel : plus personne ne peut le rejoindre


_pending: dict[str, _Shared] = {}


def reset() -> None:
    """Vide l'état local (tests)."""
    _local.slots.clear()
    _inflight.clear()
    _fallback_logged.clear()
    _pending.clear()
    global _fallback_kind
    _fallback_kind = None


def _store() -> Any:
    from .cache import cache_service

    return cache_service.redis_client


def _log_fallback(kind: str, error: BaseException | None) -> None:
    """Une ligne à chaque entrée dans une sorte de panne, puis au plus une par minute tant qu'elle dure."""
    global _fallback_kind
    now = time.monotonic()
    last, suppressed = _fallback_logged.get(kind, (None, 0))
    if kind == _fallback_kind and last is not None and now - last < FALLBACK_LOG_INTERVAL_SECONDS:
        _fallback_logged[kind] = (last, suppressed + 1)
        return
    _fallback_kind = kind
    _fallback_logged[kind] = (now, 0)
    detail = f" ({type(error).__name__}: {error})" if error is not None else ""
    tus = f", {suppressed} admission(s) tue(s) depuis" if suppressed else ""
    logger.warning(
        f"[ENEDIS ADMISSION] Valkey indisponible{detail} : repli local à "
        f"{settings.ENEDIS_FALLBACK_RATE} appel(s)/s pour ce processus{tus}"
    )


async def _reserve(max_wait: float, limit: int | None = None, period_ms: int = PERIOD_MS) -> float:
    """Réserve un créneau et rend l'attente en secondes ; négative = refus (file pleine), rien réservé."""
    global _fallback_kind
    client = _store()
    error: BaseException | None = None
    if client is not None:
        try:
            wait_ms = int(
                await client.eval(ADMISSION_LUA, 1, KEY, limit or settings.ENEDIS_RATE_LIMIT, period_ms, int(max_wait * 1000))
            )
            _fallback_kind = None  # Valkey répond : la prochaine panne aura sa ligne
            return wait_ms / 1000
        except _STORE_ERRORS as e:
            error = e
    _log_fallback("absent" if client is None else type(error).__name__, error)
    return _local.reserve(max(1, min(limit or settings.ENEDIS_RATE_LIMIT, settings.ENEDIS_FALLBACK_RATE)), max_wait, period_ms / 1000)


def _refusal(wait_seconds: float, reason: str, jitter: float = 0.0) -> EnedisRateLimited:
    seconds = max(wait_seconds, 1.0) + (random.uniform(0, jitter) if jitter > 0 else 0.0)
    return EnedisRateLimited(datetime.now(UTC) + timedelta(seconds=seconds), reason=reason)


def configured_max_wait() -> float:
    """Attente maximale de MED-176 (ENEDIS_QUEUE_MAX_WAIT) ; 0 = sans borne, comme dans le RateLimiter."""
    configured = settings.ENEDIS_QUEUE_MAX_WAIT
    return configured if configured > 0 else UNBOUNDED_WAIT_SECONDS


async def reserve_slot(max_wait: float | None = None, limit: int | None = None, period: float | None = None) -> float:
    """Réserve un créneau du seau global et rend l'attente en secondes (à dormir par l'appelant).

    Refus (`queue_full`, retry_at avec la gigue de MED-176) si l'attente dépasse `max_wait`, sans rien réserver.
    `max_wait=None` lit ENEDIS_QUEUE_MAX_WAIT ; 0 est une vraie valeur (refus dès qu'il faut attendre).
    `period=None` lit ENEDIS_RATE_WINDOW : tous les appelants partagent la même fenêtre sur la clé Valkey.
    """
    bound = configured_max_wait() if max_wait is None else max_wait
    window = settings.ENEDIS_RATE_WINDOW if period is None else period
    wait = await _reserve(bound, limit, int(window * 1000))
    if wait < 0:
        raise _refusal(-wait, "queue_full", settings.ENEDIS_QUEUE_RETRY_JITTER)
    return wait


@asynccontextmanager
async def user_slot(user: str | None) -> AsyncIterator[None]:
    """Place « en vol » d'un utilisateur (ENEDIS_USER_MAX_INFLIGHT par processus), rendue à la sortie du bloc.

    Contrôle et prise de la place sans await entre les deux : pas de course entre coroutines. Rendue même sur
    exception ou annulation. Au-delà du plafond : refus immédiat `user_inflight`.
    """
    cap = settings.ENEDIS_USER_MAX_INFLIGHT
    if user is None or cap <= 0:
        yield
        return
    if _inflight.get(user, 0) >= cap:
        raise _refusal(1.0, "user_inflight", settings.ENEDIS_QUEUE_RETRY_JITTER)
    _inflight[user] = _inflight.get(user, 0) + 1
    try:
        yield
    finally:
        remaining = _inflight.get(user, 1) - 1
        if remaining > 0:
            _inflight[user] = remaining
        else:
            _inflight.pop(user, None)


@asynccontextmanager
async def slot(user: str | None, max_wait: float | None = None) -> AsyncIterator[None]:
    """Plafond par utilisateur, puis attente de son créneau global, tenus jusqu'à la sortie du bloc."""
    async with user_slot(user):
        wait = await reserve_slot(max_wait)
        if wait > 0:
            await asyncio.sleep(wait)
        yield


async def coalesce(key: str, operation: Callable[[], Awaitable[T]]) -> T:
    """Partage l'appel en cours de même clé : un seul `operation()` pour les demandes simultanées.

    Tous reçoivent le même résultat (ou la même exception). Un demandeur annulé (client parti, 499) n'arrête pas
    l'appel pour les autres ; quand le DERNIER s'en va, l'appel est annulé à son tour et libère sa place dans la
    file (MED-176). La clé est oubliée dès la fin de l'appel : rien n'est gardé, ce n'est pas un cache.
    """
    entry = _pending.get(key)
    # Un appel annulé par le départ de son dernier demandeur reste dans _pending jusqu'au callback de fin : un
    # arrivant ne le rejoint pas (il recevrait un CancelledError alors qu'il n'est pas annulé), il fait le sien
    if entry is None or entry.abandoned:
        task = asyncio.ensure_future(operation())
        entry = _Shared(task)
        _pending[key] = entry

        def forget(done: "asyncio.Task[Any]") -> None:
            if _pending.get(key) is entry:
                del _pending[key]
            if not done.cancelled():
                done.exception()  # marquée lue : pas de « Task exception was never retrieved »

        task.add_done_callback(forget)
    entry.waiters += 1
    try:
        return await asyncio.shield(entry.task)  # type: ignore[no-any-return]
    except asyncio.CancelledError:
        if entry.waiters == 1 and not entry.task.done():
            entry.abandoned = True
            entry.task.cancel()
        raise
    finally:
        entry.waiters -= 1

"""Admission des appels Enedis partagée par tous les processus de la passerelle (MED-174).

Enedis plafonne le client_id de la passerelle à 5 appels/s : avec plusieurs pods, un limiteur en mémoire par
processus laisserait partir 5/s x N. Ce module tient le plafond pour TOUTE la passerelle :

- **un seul seau global** dans Valkey (choix du 2026-12-07 : débit inchangé, toutes API confondues ; le
  plafond 1000/h reste compté par API dans `enedis_quota`). Algorithme de fenêtre glissante par créneaux :
  chaque appel réserve `max(maintenant, créneau d'il y a N appels + 1 s)`, soit au plus N appels dans
  n'importe quelle fenêtre d'une seconde, comme l'ancien `RateLimiter`. Le script Lua réserve atomiquement,
  sur l'horloge de Valkey (commune aux pods) ;
- **une file bornée** : un appel qui devrait attendre plus de `ENEDIS_QUEUE_MAX_WAIT_SECONDS` est refusé
  tout de suite (`EnedisRateLimited`, raison `queue_full`, `retry_at`), sans réserver de créneau, donc sans
  repousser les suivants. Le délai reste sous les 60 s du client 2.15.x et de l'Ingress ;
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

    def reserve(self, limit: int, max_wait: float) -> float:
        """Rend l'attente en secondes (négative = refus, rien réservé). Sans await : atomique dans la boucle."""
        now = time.monotonic()
        slot = now
        if len(self.slots) >= limit:
            slot = max(slot, self.slots[-limit] + PERIOD_MS / 1000)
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
_pending: dict[str, "asyncio.Task[Any]"] = {}


def reset() -> None:
    """Vide l'état local (tests)."""
    _local.slots.clear()
    _inflight.clear()
    _fallback_logged.clear()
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


async def _reserve(max_wait: float) -> float:
    """Réserve un créneau et rend l'attente en secondes ; négative = refus (file pleine), rien réservé."""
    global _fallback_kind
    client = _store()
    error: BaseException | None = None
    if client is not None:
        try:
            wait_ms = int(
                await client.eval(ADMISSION_LUA, 1, KEY, settings.ENEDIS_RATE_LIMIT, PERIOD_MS, int(max_wait * 1000))
            )
            _fallback_kind = None  # Valkey répond : la prochaine panne aura sa ligne
            return wait_ms / 1000
        except _STORE_ERRORS as e:
            error = e
    _log_fallback("absent" if client is None else type(error).__name__, error)
    return _local.reserve(max(1, settings.ENEDIS_FALLBACK_RATE), max_wait)


def _refusal(wait_seconds: float, reason: str) -> EnedisRateLimited:
    return EnedisRateLimited(datetime.now(UTC) + timedelta(seconds=max(wait_seconds, 1.0)), reason=reason)


@asynccontextmanager
async def slot(user: str | None, max_wait: float | None = None) -> AsyncIterator[None]:
    """Attend son créneau d'appel Enedis (au plus `max_wait` s) puis le tient jusqu'à la sortie du bloc.

    `max_wait=None` lit ENEDIS_QUEUE_MAX_WAIT_SECONDS ; 0 est une vraie valeur (refus dès qu'il faut attendre).
    La place « en vol » de l'utilisateur est rendue à la sortie, même sur exception ou annulation.
    """
    limit = settings.ENEDIS_QUEUE_MAX_WAIT_SECONDS if max_wait is None else max_wait
    cap = settings.ENEDIS_USER_MAX_INFLIGHT
    # Contrôle et prise de la place sans await entre les deux : pas de course entre coroutines
    if user is not None and cap > 0:
        if _inflight.get(user, 0) >= cap:
            raise _refusal(1.0, "user_inflight")
        _inflight[user] = _inflight.get(user, 0) + 1
    try:
        wait = await _reserve(limit)
        if wait < 0:
            raise _refusal(-wait, "queue_full")
        if wait > 0:
            await asyncio.sleep(wait)
        yield
    finally:
        if user is not None and cap > 0:
            remaining = _inflight.get(user, 1) - 1
            if remaining > 0:
                _inflight[user] = remaining
            else:
                _inflight.pop(user, None)


async def coalesce(key: str, operation: Callable[[], Awaitable[T]]) -> T:
    """Partage l'appel en cours de même clé : un seul `operation()` pour les demandes simultanées.

    Tous reçoivent le même résultat (ou la même exception). L'appel commun tourne dans sa propre tâche : un
    demandeur annulé ne l'arrête pas pour les autres. La clé est oubliée dès la fin de l'appel.
    """
    task = _pending.get(key)
    if task is None:
        async def run() -> T:
            return await operation()

        task = asyncio.ensure_future(run())
        _pending[key] = task

        def forget(done: "asyncio.Task[Any]") -> None:
            if _pending.get(key) is done:
                del _pending[key]
            if not done.cancelled():
                done.exception()  # marquée lue : pas de « Task exception was never retrieved »

        task.add_done_callback(forget)
    return await asyncio.shield(task)

"""Short in-process cache of the API-key (client_secret) authentication (MED-216).

At the clients' synchronized bursts every request authenticates with its client_secret: one SQL
lookup per request, with a PostgreSQL connection held meanwhile, on a process already saturated.
This cache keeps the authenticated user a few seconds in the memory of the process.

- Key: SHA-256 of the secret, never the secret itself.
- Short TTL (AUTH_CACHE_TTL_SECONDS): a change missed by the invalidation lives that long at most.
- Immediate invalidation across processes and pods: each mutation that changes who a secret
  authenticates (secret regenerated, account deactivated or deleted, role changed) increments a
  per-user epoch in Valkey (`auth:epoch:<user id>`) after its commit; a cache hit compares the epoch
  it was stored with to the current one (one Valkey GET, far cheaper than the SQL lookup).
- Race of a miss with a mutation: the lookup reads a global epoch (`auth:epoch`) BEFORE its SQL query
  and again after reading the user's epoch; a mutation increments the global epoch first, then the
  user's. A row read before the commit of a mutation is therefore never cached (see remember_user).
- Valkey unavailable (no client, error): no cache at all, the lookup goes to PostgreSQL. A valid
  secret is never refused because of the cache.
"""

import hashlib
import logging
import time
from dataclasses import dataclass

from sqlalchemy.orm import make_transient_to_detached

from ..models import User
from .cache import cache_service

logger = logging.getLogger(__name__)

AUTH_CACHE_TTL_SECONDS = 5.0
AUTH_CACHE_MAX_ENTRIES = 10_000


@dataclass
class _Entry:
    expires_at: float
    epoch: int
    user: User  # detached copy of the columns, never attached to a session


# sha256(secret) -> entry ; one dict per process (each uvicorn worker has its own)
auth_cache: dict[str, _Entry] = {}


def _now() -> float:
    return time.monotonic()


def auth_cache_key(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


GLOBAL_EPOCH_KEY = "auth:epoch"


def _epoch_key(user_id: str) -> str:
    return f"auth:epoch:{user_id}"


async def current_global_epoch() -> int | None:
    """Global epoch, to read BEFORE the SQL lookup of a miss (None: Valkey cannot answer, no cache)."""
    return await _read_epoch(GLOBAL_EPOCH_KEY)


async def _current_epoch(user_id: str) -> int | None:
    """Shared epoch of this user, or None when Valkey cannot answer (then: no cache)."""
    return await _read_epoch(_epoch_key(user_id))


async def _read_epoch(key: str) -> int | None:
    client = cache_service.redis_client
    if client is None:
        return None
    try:
        raw = await client.get(key)
    except Exception as exc:  # Valkey down or slow: fall back to PostgreSQL, never refuse
        logger.debug(f"[AUTH_CACHE] epoch unreadable, cache bypassed: {type(exc).__name__}")
        return None
    return int(raw) if raw else 0


async def get_cached_user(key: str) -> User | None:
    """Detached copy of the user cached under this key, if still fresh and not invalidated."""
    entry = auth_cache.get(key)
    if entry is None:
        return None
    if entry.expires_at <= _now():
        auth_cache.pop(key, None)
        return None
    epoch = await _current_epoch(entry.user.id)
    if epoch is None or epoch != entry.epoch:
        auth_cache.pop(key, None)
        return None
    return entry.user


async def remember_user(key: str, user: User, global_epoch: int | None) -> None:
    """Cache a detached copy of an authenticated user read by a SQL lookup.

    `global_epoch` is the global epoch read BEFORE that lookup. invalidate_user_auth increments the
    global epoch before the user's: if the user's epoch read here already includes a mutation the row
    predates, the global epoch has moved since the lookup, and nothing is cached. Skipped as well
    when Valkey cannot answer.
    """
    if global_epoch is None:
        return
    epoch = await _current_epoch(user.id)
    if epoch is None or await current_global_epoch() != global_epoch:
        return
    if len(auth_cache) >= AUTH_CACHE_MAX_ENTRIES:
        now = _now()
        for stale in [k for k, e in auth_cache.items() if e.expires_at <= now]:
            del auth_cache[stale]
        if len(auth_cache) >= AUTH_CACHE_MAX_ENTRIES:
            auth_cache.clear()
    copy = User(**{column.key: getattr(user, column.key) for column in User.__table__.columns})
    make_transient_to_detached(copy)
    auth_cache[key] = _Entry(expires_at=_now() + AUTH_CACHE_TTL_SECONDS, epoch=epoch, user=copy)


async def invalidate_user_auth(user_id: str) -> None:
    """Revoke every cached authentication of this user, in all processes and pods.

    To call AFTER the commit of the mutation (a reader in between would cache the old row under
    the new epoch). A Valkey failure is logged and swallowed: the other processes then keep their
    entry until the TTL (AUTH_CACHE_TTL_SECONDS) at most.
    """
    for key in [k for k, e in auth_cache.items() if e.user.id == user_id]:
        auth_cache.pop(key, None)
    client = cache_service.redis_client
    if client is None:
        return
    try:
        # Global first (blocks the caching of lookups in flight), then the user's (revokes the hits)
        await client.incr(GLOBAL_EPOCH_KEY)
        await client.incr(_epoch_key(user_id))
    except Exception as exc:
        logger.warning(f"[AUTH_CACHE] epoch of user {user_id} not incremented ({type(exc).__name__}): "
                       f"other processes keep it up to {AUTH_CACHE_TTL_SECONDS:.0f} s")

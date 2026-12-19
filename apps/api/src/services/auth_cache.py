"""Two-level cache of the API-key (client_secret) authentication (MED-216, MED-240).

At the clients' synchronized bursts every request authenticates with its client_secret: one SQL
lookup per request, with a PostgreSQL connection held meanwhile, on a process already saturated.

- Level 1 (MED-216): the authenticated user kept AUTH_CACHE_TTL_SECONDS (5 s) in the memory of the
  process, keyed by the SHA-256 of the secret, never the secret itself.
- Level 2 (MED-240): a copy shared by every worker and pod in Valkey, `auth:user:<HMAC-SHA256(SECRET_KEY,
  secret)>`, kept settings.AUTH_CACHE_SHARED_TTL_SECONDS (2100 s: longer than the 30 min between two
  bursts), extended by each valid hit. The value is a JSON profile encrypted by Fernet with a key derived from the secret; neither
  the secret, nor its SHA-256, nor the password hash is ever written. A shared hit rebuilds the user
  with client_secret taken from the token and hashed_password left unloaded.
- Reads only (GET, HEAD): writes always read the row (see middleware.auth).
- Immediate invalidation across processes and pods: each mutation that changes who a secret
  authenticates (secret regenerated, account deactivated or deleted, role changed) increments a
  per-user epoch in Valkey (`auth:epoch:<user id>`) after its commit; a cache hit compares the epoch
  it was stored with to the current one (one Valkey GET, far cheaper than the SQL lookup). A missing
  epoch key (never written, or evicted under allkeys-lru) is recreated with a fresh seed, never 0: an
  eviction can only cause misses, never revive a revoked copy (see _epoch_seed).
- Race of a miss with a mutation: the lookup reads a global epoch (`auth:epoch`) BEFORE its SQL query
  and again after reading the user's epoch; a mutation increments the global epoch first, then the
  user's. A row read before the commit of a mutation is therefore never cached (see remember_user).
- Valkey unavailable (no client, error): no cache at all, the lookup goes to PostgreSQL. A valid
  secret is never refused because of the cache.
"""

import hashlib
import hmac
import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import make_transient_to_detached

from ..config import settings
from ..models import User
from ..models.base import TZDateTime
from .auth_cache_stats import set_miss_cause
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


def _epoch_seed() -> int:
    """Value given to a missing epoch key (never written yet, or evicted: production runs allkeys-lru).

    Never equal to an epoch a cached copy was stored with: read as 0, an evicted epoch would make the
    copy published at 0 valid again after a revocation, for up to AUTH_CACHE_SHARED_TTL_SECONDS. Epochs
    are only compared for equality, so a missing key can now only cause misses.
    """
    return time.time_ns()


async def _seed_epoch(client, key: str) -> None:
    # NX: the processes that find the key missing at the same time converge on the first seed
    await client.set(key, _epoch_seed(), nx=True)


async def _read_epoch(key: str) -> int | None:
    client = cache_service.redis_client
    if client is None:
        return None
    try:
        raw = await client.get(key)
        if raw is None:
            await _seed_epoch(client, key)
            raw = await client.get(key)
        return None if raw is None else int(raw)
    except Exception as exc:  # Valkey down or slow: fall back to PostgreSQL, never refuse
        logger.debug(f"[AUTH_CACHE] epoch unreadable, cache bypassed: {type(exc).__name__}")
        return None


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
    copy = User(**{col.key: vars(user)[col.key] for col in User.__table__.columns if col.key in vars(user)})
    make_transient_to_detached(copy)
    _remember_local(key, copy, epoch)
    await publish_shared_user(user.client_secret, copy, epoch)


def _remember_local(key: str, copy: User, epoch: int) -> None:
    if len(auth_cache) >= AUTH_CACHE_MAX_ENTRIES:
        now = _now()
        for stale in [k for k, e in auth_cache.items() if e.expires_at <= now]:
            del auth_cache[stale]
        if len(auth_cache) >= AUTH_CACHE_MAX_ENTRIES:
            auth_cache.clear()
    auth_cache[key] = _Entry(expires_at=_now() + AUTH_CACHE_TTL_SECONDS, epoch=epoch, user=copy)


_SHARED_COLUMNS = tuple(col for col in User.__table__.columns if col.key not in {"client_secret", "hashed_password"})


def _shared_key(secret: str) -> str:
    digest = hmac.new(settings.SECRET_KEY.encode(), secret.encode(), hashlib.sha256).hexdigest()
    return f"auth:user:{digest}"


async def publish_shared_user(secret: str, user: User, epoch: int) -> None:
    client = cache_service.redis_client
    if client is None:
        return
    try:
        profile = {col.key: vars(user)[col.key] for col in _SHARED_COLUMNS}
        payload = json.dumps({"epoch": epoch, "user": profile}, default=datetime.isoformat)
        encrypted = cache_service._get_cipher(secret).encrypt(payload.encode())
        await client.setex(_shared_key(secret), settings.AUTH_CACHE_SHARED_TTL_SECONDS, encrypted)
    except Exception as exc:
        logger.debug("[AUTH_CACHE] shared write failed: %s", type(exc).__name__)


async def get_shared_user(secret: str) -> tuple[User | None, bool]:
    """Copy of the user shared in Valkey under this secret, if still valid; and whether Valkey answered.

    `False` (Valkey down, or its pool saturated up to REDIS_POOL_TIMEOUT_SECONDS): the caller goes
    straight to PostgreSQL without caching, instead of waiting for Valkey a second time on the global
    epoch. A valid hit slides the TTL of the copy: clients that only send GET every 30 min would
    otherwise reread their account at one burst out of two (copy read at the next burst, then expired).
    """
    client = cache_service.redis_client
    if client is None:
        set_miss_cause("valkey_down")
        return None, True
    key = _shared_key(secret)
    try:
        encrypted = await client.get(key)
    except Exception as exc:
        logger.debug("[AUTH_CACHE] shared read failed: %s", type(exc).__name__)
        set_miss_cause("valkey_down")
        return None, False
    if not encrypted:
        set_miss_cause("absent")
        return None, True
    try:
        payload = json.loads(cache_service._get_cipher(secret).decrypt(encrypted))
        profile = payload["user"]
        if profile["is_active"] is not True:
            set_miss_cause("unreadable")
            return None, True
        fields = {}
        for col in _SHARED_COLUMNS:
            value = profile[col.key]
            if isinstance(col.type, TZDateTime) and value is not None:
                value = datetime.fromisoformat(value)
            fields[col.key] = value
        copy = User(client_secret=secret, **fields)
        make_transient_to_detached(copy)
    except Exception as exc:  # undecipherable or outdated copy: a miss, Valkey itself answered
        logger.debug("[AUTH_CACHE] shared copy unreadable: %s", type(exc).__name__)
        set_miss_cause("unreadable")
        return None, True
    epoch = await _current_epoch(copy.id)
    if epoch is None:
        set_miss_cause("valkey_down")
        return None, False
    if epoch != payload["epoch"]:
        set_miss_cause("epoch")
        return None, True
    try:
        await client.expire(key, settings.AUTH_CACHE_SHARED_TTL_SECONDS)
    except Exception as exc:  # the copy stays valid, it only keeps its previous expiry
        logger.debug("[AUTH_CACHE] shared TTL not extended: %s", type(exc).__name__)
    _remember_local(auth_cache_key(secret), copy, epoch)
    return copy, True


async def invalidate_user_auth(user_id: str) -> None:
    """Revoke every cached authentication of this user, in all processes and pods.

    To call AFTER the commit of the mutation (a reader in between would cache the old row under
    the new epoch). A Valkey failure is retried once, then logged and swallowed: the other processes
    then keep their local entry up to AUTH_CACHE_TTL_SECONDS and the shared entry stays valid up to
    AUTH_CACHE_SHARED_TTL_SECONDS (both levels stay bypassed for as long as Valkey cannot be read).
    """
    for key in [k for k, e in auth_cache.items() if e.user.id == user_id]:
        auth_cache.pop(key, None)
    client = cache_service.redis_client
    if client is None:
        return
    error: Exception | None = None
    for _ in range(2):
        try:
            # Global first (blocks the caching of lookups in flight), then the user's (revokes the hits).
            # Seeded first: a bare INCR of an evicted key restarts at 1, an epoch a copy may already carry.
            for key in (GLOBAL_EPOCH_KEY, _epoch_key(user_id)):
                await _seed_epoch(client, key)
                await client.incr(key)
            return
        except Exception as exc:
            error = exc
    logger.error(f"[AUTH_CACHE] epoch of user {user_id} not incremented ({type(error).__name__}): its shared "
                 f"authentication may stay valid up to {settings.AUTH_CACHE_SHARED_TTL_SECONDS} s")

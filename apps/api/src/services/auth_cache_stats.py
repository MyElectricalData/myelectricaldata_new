"""Per-minute counters of the client_secret authentication outcomes (MED-240, step 16).

Question to answer on production, without any backend log but the `[AUTH_CACHE]` lines: are the slow
requests of the 07:30Z burst the cold clients (shared copy absent: no call for more than
AUTH_CACHE_SHARED_TTL_SECONDS), or do they come from elsewhere?

For each client_secret authentication (one call of middleware.auth._active_user_by_client_secret):
- one final outcome: `hit_local`, `hit_shared`, `sql_found`, `sql_none` (their sum = authentications);
- for the SQL outcomes, crossed with the outcome, why the cache did not serve: `<outcome>_write` (not a
  GET/HEAD), `<outcome>_absent` (no shared copy: `sql_found_absent` = cold client served,
  `sql_none_absent` = unknown secret), `<outcome>_epoch` (copy of an older epoch: secret regenerated,
  account changed), `<outcome>_unreadable` (copy undecipherable or inactive), `<outcome>_valkey_down`
  (Valkey unreachable or no client);
- the duration of that authentication (Valkey waits and PostgreSQL pool wait included), by bucket:
  `t_<outcome>_lt100ms`, `_lt1s`, `_lt5s`, `_ge5s`.

Nothing is added on the hot path: the counters live in the memory of the worker, keyed by UTC minute.
An authentication past second FLUSH_AFTER_SECOND of a later minute (never at the peak of the :00 and :30
bursts, when every worker starts a new minute), or any authentication two minutes later, hands the
earlier minutes to a task that is not awaited:
one pipeline `HINCRBY` + `EXPIRE` (2 days) into the hash `auth_cache:stats:<YYYYmmddHHMM>`, shared by
all workers and pods (HINCRBY adds them up), and one aggregated `[AUTH_CACHE] stats` log line. A minute
is flushed once such a later authentication happens in that worker, or at its shutdown (flush_all). No account data (id, e-mail,
client_id, secret) is ever counted. A failed flush is dropped (debug log): counting never refuses or
slows an authentication.
"""

import asyncio
import logging
import time
from collections import Counter
from contextvars import ContextVar
from datetime import UTC, datetime

from .cache import cache_service

logger = logging.getLogger(__name__)

OUTCOMES = ("hit_local", "hit_shared", "sql_found", "sql_none")
CAUSES = ("write", "absent", "epoch", "unreadable", "valkey_down")  # fields <sql outcome>_<cause>
STATS_KEY_PREFIX = "auth_cache:stats:"
STATS_TTL_SECONDS = 2 * 24 * 3600
_BUCKETS = ((0.1, "lt100ms"), (1.0, "lt1s"), (5.0, "lt5s"))
FLUSH_AFTER_SECOND = 20

# UTC minute -> counters of this worker, not yet flushed
_pending: dict[int, Counter[str]] = {}
_tasks: set[asyncio.Task] = set()
# Why the shared copy did not serve this authentication (set by auth_cache.get_shared_user)
_miss_cause: ContextVar[str | None] = ContextVar("auth_cache_miss_cause", default=None)


def _wall() -> float:
    return time.time()


def _perf() -> float:
    return time.perf_counter()


def start() -> float:
    """Start of an authentication: clears the miss cause left by a previous one in the same task."""
    _miss_cause.set(None)
    return _perf()


def set_miss_cause(cause: str) -> None:
    _miss_cause.set(cause)


def _bucket(seconds: float) -> str:
    for limit, label in _BUCKETS:
        if seconds < limit:
            return label
    return "ge5s"


def record(outcome: str, started: float, write: bool = False) -> None:
    """Count the final outcome of one authentication started at `started` (see start())."""
    wall = _wall()
    minute = int(wall // 60)
    counts = _pending.setdefault(minute, Counter())
    counts[outcome] += 1
    if outcome.startswith("sql_"):
        counts[f"{outcome}_{'write' if write else (_miss_cause.get() or 'absent')}"] += 1
    counts[f"t_{outcome}_{_bucket(_perf() - started)}"] += 1
    last = minute if wall % 60 >= FLUSH_AFTER_SECOND else minute - 1
    for older in [m for m in _pending if m < last]:
        # popped here, not in the task: the burst's next authentications must not schedule it again
        task = asyncio.get_running_loop().create_task(_send(older, _pending.pop(older)))
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)


def stats_key(minute: int) -> str:
    return STATS_KEY_PREFIX + datetime.fromtimestamp(minute * 60, UTC).strftime("%Y%m%d%H%M")


async def flush(minute: int) -> None:
    """Hand the counters of this minute to Valkey and to one log line, then forget them."""
    counts = _pending.pop(minute, None)
    if counts:
        await _send(minute, counts)


async def _send(minute: int, counts: Counter[str]) -> None:
    key = stats_key(minute)
    logger.info("[AUTH_CACHE] stats minute=%s %s", key[len(STATS_KEY_PREFIX):],
                " ".join(f"{field}={n}" for field, n in sorted(counts.items())))
    client = cache_service.redis_client
    if client is None:
        return
    try:
        async with client.pipeline(transaction=False) as pipe:
            for field, n in counts.items():
                pipe.hincrby(key, field, n)
            pipe.expire(key, STATS_TTL_SECONDS)
            await pipe.execute()
    except Exception as exc:  # counting must never weigh on authentication
        logger.debug("[AUTH_CACHE] stats not flushed: %s", type(exc).__name__)


def pending() -> dict[int, Counter[str]]:
    return _pending


async def flush_all() -> None:
    """Shutdown of the worker (rollout, restart): hand every minute still in memory, the current one included."""
    await drain()
    for minute in sorted(_pending):
        await flush(minute)


async def drain() -> None:
    """Wait for the flushes in flight (tests, shutdown)."""
    if _tasks:
        await asyncio.gather(*list(_tasks), return_exceptions=True)


def reset() -> None:
    _pending.clear()

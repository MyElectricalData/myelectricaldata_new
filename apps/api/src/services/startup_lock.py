"""Verrous PostgreSQL pour faire tourner plusieurs pods du backend (MED-174).

Avec N replicas, chaque pod joue au démarrage `alembic upgrade head` puis `init_db()` (create_all et amorces),
et chacun lancerait les tâches de fond (rafraîchissement Tempo, EcoWatt…). Ce module les sérialise par des
verrous consultatifs PostgreSQL (`pg_advisory_lock`) tenus sur une connexion DÉDIÉE, hors du pool applicatif :

- `advisory_lock(url, clé)` : section critique (migrations, init_db) ; attend son tour, rend le verrou en
  sortie, même sur exception. Une connexion tuée libère le verrou côté PostgreSQL ;
- `LeaderElection(url, clé)` : un seul pod « leader » à la fois, sans attente (`pg_try_advisory_lock`) ; la
  perte de la connexion se voit à `still_leader()` et laisse la place à un autre pod ;
- `python -m src.services.startup_lock --key K -- commande…` : lance une commande sous verrou et rend son code
  de sortie (entrypoint.sh, pour alembic).

Pourquoi PostgreSQL et pas Valkey : une panne de Valkey laisserait passer deux migrations à la fois ; la base
est de toute façon nécessaire au démarrage. SQLite (mode client, un seul processus) : aucun verrou.
"""

import argparse
import asyncio
import logging
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

logger = logging.getLogger(__name__)

# Clés des verrous (bigint ; objid de pg_locks = la clé tant qu'elle tient sur 32 bits). La clé d'alembic est
# écrite en dur dans entrypoint.sh, celle d'init_db vit dans models/database.py (INIT_DB_LOCK_KEY = 174002)
ALEMBIC_LOCK_KEY = 174_001
SCHEDULER_LEADER_KEY = 174_003


def _is_postgres(url: str) -> bool:
    return url.startswith("postgresql")


def _engine(url: str) -> AsyncEngine:
    # NullPool : une connexion qui vit avec le verrou, jamais rendue au pool applicatif ni réutilisée
    return create_async_engine(url, poolclass=NullPool)


async def _connect(engine: AsyncEngine) -> AsyncConnection:
    conn = await engine.connect()
    # Autocommit : la connexion qui tient le verrou ne reste pas « idle in transaction »
    return await conn.execution_options(isolation_level="AUTOCOMMIT")


async def _quietly_close(conn: AsyncConnection | None, engine: AsyncEngine) -> None:
    try:
        if conn is not None:
            await conn.close()
    except Exception:  # connexion déjà tuée : rien à rendre, PostgreSQL a libéré le verrou
        pass
    try:
        await engine.dispose()
    except Exception:
        pass


@asynccontextmanager
async def advisory_lock(url: str, key: int) -> AsyncIterator[None]:
    """Section critique entre processus, sur une connexion dédiée ; sans effet hors PostgreSQL."""
    if not _is_postgres(url):
        yield
        return
    engine = _engine(url)
    conn: AsyncConnection | None = None
    try:
        conn = await _connect(engine)
        logger.info(f"[STARTUP LOCK] attente du verrou {key}")
        await conn.execute(text("SELECT pg_advisory_lock(CAST(:k AS bigint))"), {"k": key})
        logger.info(f"[STARTUP LOCK] verrou {key} acquis")
        yield
    finally:
        if conn is not None:
            try:
                await conn.execute(text("SELECT pg_advisory_unlock(CAST(:k AS bigint))"), {"k": key})
            except Exception:  # connexion perdue : le verrou est déjà rendu par PostgreSQL
                pass
        await _quietly_close(conn, engine)


class LeaderElection:
    """Élection d'un pod leader par verrou consultatif non bloquant, tenu sur une connexion dédiée."""

    def __init__(self, url: str, key: int) -> None:
        self.url = url
        self.key = key
        self.is_leader = False
        self._engine: AsyncEngine | None = None
        self._conn: AsyncConnection | None = None

    async def try_acquire(self) -> bool:
        """Devient leader si personne ne l'est ; idempotent (le verrou, réentrant, n'est pas empilé)."""
        if not _is_postgres(self.url):
            self.is_leader = True
            return True
        if self.is_leader:
            return await self.still_leader()
        self._engine = _engine(self.url)
        try:
            self._conn = await _connect(self._engine)
            result = await self._conn.execute(text("SELECT pg_try_advisory_lock(CAST(:k AS bigint))"), {"k": self.key})
            acquired = bool(result.scalar())
        except Exception as e:
            logger.warning(f"[LEADER] élection {self.key} impossible : {type(e).__name__}: {e}")
            acquired = False
        if not acquired:
            await self._drop()
            return False
        self.is_leader = True
        logger.info(f"[LEADER] ce processus devient leader ({self.key})")
        return True

    async def still_leader(self) -> bool:
        """Vérifie que la connexion vit et tient toujours le verrou ; sinon, perd le rôle (sans lever)."""
        if not _is_postgres(self.url):
            return self.is_leader
        if not self.is_leader or self._conn is None:
            return False
        try:
            result = await self._conn.execute(
                text(
                    "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND granted "
                    "AND pid = pg_backend_pid() AND objid::bigint = CAST(:k AS bigint)"
                ),
                {"k": self.key},
            )
            held = bool(result.scalar())
        except Exception as e:
            logger.warning(f"[LEADER] connexion du verrou {self.key} perdue : {type(e).__name__}: {e}")
            held = False
        if not held:
            await self._drop()
        return held

    async def release(self) -> None:
        """Rend le verrou et la connexion (sans lever) ; le processus n'est plus leader."""
        if self._conn is not None:
            try:
                await self._conn.execute(text("SELECT pg_advisory_unlock(CAST(:k AS bigint))"), {"k": self.key})
            except Exception:
                pass
        await self._drop()

    async def _drop(self) -> None:
        was_leader = self.is_leader and _is_postgres(self.url)
        self.is_leader = False
        if self._engine is not None:
            await _quietly_close(self._conn, self._engine)
        self._conn = None
        self._engine = None
        if was_leader:
            logger.warning(f"[LEADER] ce processus n'est plus leader ({self.key})")


async def _run_locked(url: str, key: int, command: list[str]) -> int:
    async with advisory_lock(url, key):
        process = await asyncio.create_subprocess_exec(*command)
        return await process.wait()


def main(argv: list[str] | None = None) -> int:
    """`--key K -- commande…` : exécute la commande sous le verrou K et rend son code de sortie."""
    args = list(sys.argv[1:] if argv is None else argv)
    if "--" not in args:
        print("usage: python -m src.services.startup_lock --key K -- commande [arguments…]", file=sys.stderr)
        return 2
    split = args.index("--")
    parser = argparse.ArgumentParser(prog="python -m src.services.startup_lock")
    parser.add_argument("--key", type=int, required=True)
    options = parser.parse_args(args[:split])
    command = args[split + 1 :]
    if not command:
        parser.error("commande manquante après --")

    from ..config import settings  # même source que alembic/env.py

    url = settings.DATABASE_URL
    if not _is_postgres(url):
        return subprocess.call(command)
    return asyncio.run(_run_locked(url, options.key, command))


if __name__ == "__main__":
    sys.exit(main())

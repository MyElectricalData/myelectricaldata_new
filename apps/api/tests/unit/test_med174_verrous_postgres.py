# ruff: noqa: F811
# (fixture importée puis reçue en argument : le motif pytest habituel)
"""MED-174 : verrous PostgreSQL dédiés au démarrage et à l'élection du leader."""

import asyncio
import re
import sys
import time
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.unit.postgres_reel import postgres_url  # noqa: F401

SECTION = 0.3
ATTENTE_MAX = 2.0


async def tuer_detenteur(url, cle):
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            resultat = await conn.execute(text("SELECT pg_terminate_backend(pid) FROM pg_locks WHERE locktype = 'advisory' AND granted AND objid = :cle AND pid <> pg_backend_pid()"), {"cle": cle})
            assert any(resultat.scalars())
    finally:
        await engine.dispose()


async def test_sqlite_verrou_sans_operation():
    """SQLite traverse le contexte de verrou immédiatement."""
    from src.services.startup_lock import advisory_lock
    debut = time.monotonic()
    async with advisory_lock("sqlite+aiosqlite:///test.db", 174):
        pass
    assert time.monotonic() - debut < SECTION


@pytest.mark.parametrize("meme_cle", [True, False])
async def test_sections_critiques_selon_la_cle(postgres_url, meme_cle):
    """Une clé commune sérialise les sections, deux clés distinctes les superposent."""
    from src.services.startup_lock import advisory_lock
    entre = asyncio.Event()
    temps = {}
    async def premier():
        async with advisory_lock(postgres_url, 17401):
            temps["a_entree"] = time.monotonic()
            entre.set()
            await asyncio.sleep(SECTION)
            temps["a_sortie"] = time.monotonic()
    async def second():
        await entre.wait()
        async with advisory_lock(postgres_url, 17401 if meme_cle else 17402):
            temps["b_entree"] = time.monotonic()
    await asyncio.gather(premier(), second())
    assert (temps["b_entree"] >= temps["a_sortie"]) == meme_cle
    assert temps["b_entree"] - temps["a_entree"] < ATTENTE_MAX


async def test_exception_libere_le_verrou(postgres_url):
    """Une exception libère le verrou pour le concurrent déjà en attente."""
    from src.services.startup_lock import advisory_lock
    entre, libere, acquis = asyncio.Event(), asyncio.Event(), asyncio.Event()
    async def premier():
        with pytest.raises(ValueError):
            async with advisory_lock(postgres_url, 17403):
                entre.set()
                await libere.wait()
                raise ValueError("test")
    async def second():
        await entre.wait()
        async with advisory_lock(postgres_url, 17403):
            acquis.set()
    a, b = asyncio.create_task(premier()), asyncio.create_task(second())
    await entre.wait()
    await asyncio.sleep(SECTION)
    assert not acquis.is_set()
    libere.set()
    await asyncio.wait_for(asyncio.gather(a, b), ATTENTE_MAX)
    assert acquis.is_set()


async def test_connexion_tuee_libere_le_verrou(postgres_url):
    """La disparition de la connexion dédiée libère le verrou côté PostgreSQL."""
    from src.services.startup_lock import advisory_lock
    entre, termine, acquis = asyncio.Event(), asyncio.Event(), asyncio.Event()
    async def premier():
        try:
            async with advisory_lock(postgres_url, 17404):
                entre.set()
                await termine.wait()
        except Exception:
            pass
    async def second():
        await entre.wait()
        async with advisory_lock(postgres_url, 17404):
            acquis.set()
    a, b = asyncio.create_task(premier()), asyncio.create_task(second())
    try:
        await entre.wait()
        await tuer_detenteur(postgres_url, 17404)
        await asyncio.wait_for(acquis.wait(), ATTENTE_MAX)
    finally:
        termine.set()
        await asyncio.gather(a, b, return_exceptions=True)


async def test_election_et_reprise_apres_liberation(postgres_url):
    """Le leader est exclusif, idempotent et transférable après libération."""
    from src.services.startup_lock import LeaderElection
    a, b = LeaderElection(postgres_url, 17405), LeaderElection(postgres_url, 17405)
    try:
        assert await a.try_acquire() is True
        assert a.is_leader and await a.still_leader()
        assert await a.try_acquire() is True
        assert await b.try_acquire() is False
        await a.release()
        assert not a.is_leader
        assert await b.try_acquire() is True
        assert b.is_leader
    finally:
        await a.release()
        await b.release()


async def test_election_detecte_connexion_tuee(postgres_url):
    """Un leader dont la connexion est tuée perd son rôle et un autre peut le prendre."""
    from src.services.startup_lock import LeaderElection
    a, b = LeaderElection(postgres_url, 17406), LeaderElection(postgres_url, 17406)
    try:
        assert await a.try_acquire()
        await tuer_detenteur(postgres_url, 17406)
        assert await a.still_leader() is False
        assert not a.is_leader
        assert await b.try_acquire() is True
    finally:
        await a.release()
        await b.release()


async def test_election_sqlite_toujours_leader():
    """SQLite élit immédiatement chaque instance sans verrou distant."""
    from src.services.startup_lock import LeaderElection
    leader = LeaderElection("sqlite+aiosqlite:///test.db", 174)
    assert await leader.try_acquire() is True
    assert await leader.try_acquire() is True
    assert leader.is_leader and await leader.still_leader()
    await leader.release()


@pytest.mark.parametrize("code", [0, 3])
def test_commande_restitue_le_code(code, monkeypatch):
    """Le lanceur transmet le code de sortie de la commande sans PostgreSQL."""
    from src.services.startup_lock import main
    monkeypatch.delenv("DATABASE_URL", raising=False)
    programme = "print(1)" if code == 0 else "raise SystemExit(3)"
    assert main(["--key", "174", "--", sys.executable, "-c", programme]) == code


def test_entrypoint_execute_migration_sous_verrou():
    """L'entrypoint protège toute migration avant le lancement d'uvicorn."""
    lignes = Path("entrypoint.sh").read_text().splitlines()
    migrations = [ligne.strip() for ligne in lignes if re.search(r"\balembic\s+upgrade\s+head\b", ligne) and not ligne.lstrip().startswith("#")]
    assert len(migrations) == 1
    assert re.search(r"python\s+-m\s+src\.services\.startup_lock\s+--key\s+\d+\s+--\s+alembic\s+upgrade\s+head\b", migrations[0])
    texte = "\n".join(lignes)
    assert texte.index("src.services.startup_lock") < texte.index("exec uvicorn")

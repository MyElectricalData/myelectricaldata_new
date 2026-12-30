"""Décisions par lot sur un fichier SQLite."""

import asyncio

import pytest
from sqlalchemy import text

from .med312_support import SessionRequete, ouvrir_banc
from .med314_support import operations, panne_python, preparer, verifier_annulation, verifier_lot


@pytest.fixture
async def sqlite(tmp_path, monkeypatch):
    async with ouvrir_banc(f"sqlite+aiosqlite:///{tmp_path / 'offres.db'}", monkeypatch) as banc:
        await preparer(banc, monkeypatch)
        yield banc


async def panne_sql(banc):
    async with banc.temoin.begin() as conn:
        await conn.execute(text("""
            CREATE TRIGGER refuser_b BEFORE UPDATE ON offer_contributions
            WHEN NEW.id = 'b'
            BEGIN SELECT RAISE(ABORT, 'Échec sur b'); END
        """))


@operations
async def test_erreur_sql(sqlite, operation):
    async with asyncio.timeout(10):
        await panne_sql(sqlite)
        await verifier_lot(sqlite, await sqlite.appeler(operation, *"abc"), operation)


async def test_erreur_apres_ecriture(sqlite, monkeypatch):
    async with asyncio.timeout(10):
        panne_python(monkeypatch)
        reponse = await sqlite.appeler("bulk-approve", *"abc")
        await verifier_lot(sqlite, reponse, "bulk-approve")


@operations
@pytest.mark.parametrize("panne", [False, True], ids=["sans_panne", "avec_panne"])
async def test_echec_du_commit_final(sqlite, operation, panne, monkeypatch):
    """Garde déjà verte sans panne sur b.

    Sans transaction ouverte, libérer un point de sauvegarde vaut commit en SQLite.
    """
    commit = SessionRequete.commit
    refuse = False

    async def refuser_une_fois(db):
        nonlocal refuse
        if not refuse:
            refuse = True
            raise RuntimeError("Échec du commit final")
        await commit(db)

    async with asyncio.timeout(10):
        if panne:
            await panne_sql(sqlite)
        monkeypatch.setattr(SessionRequete, "commit", refuser_une_fois)
        reponse = await sqlite.appeler(operation, *"abc")
        assert refuse
        await sqlite.temoin.dispose()
        await verifier_annulation(sqlite, reponse)

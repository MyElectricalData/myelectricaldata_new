"""Décisions par lot sur un fichier SQLite."""

import asyncio
import sqlite3

import pytest
from sqlalchemy import event, text

from src.config.sqlite import BUSY_TIMEOUT_MS, apply_sqlite_pragmas
from src.routers import energy_offers

from .med312_support import SessionRequete, ouvrir_banc
from .med314_support import NOMS, operations, panne_python, preparer, verifier_annulation, verifier_lot


@pytest.fixture
async def sqlite(tmp_path, monkeypatch):
    async with ouvrir_banc(f"sqlite+aiosqlite:///{tmp_path / 'offres.db'}", monkeypatch) as banc:
        await preparer(banc, monkeypatch)
        yield banc


async def panne_sql(banc, portee="ABORT"):
    async with banc.temoin.begin() as conn:
        await conn.execute(text(f"""
            CREATE TRIGGER refuser_b BEFORE UPDATE ON offer_contributions
            WHEN NEW.id = 'b'
            BEGIN SELECT RAISE({portee}, 'Échec sur b'); END
        """))


@operations
async def test_erreur_sql(sqlite, operation):
    async with asyncio.timeout(10):
        await panne_sql(sqlite)
        await verifier_lot(sqlite, await sqlite.appeler(operation, *"abc"), operation)


@operations
async def test_erreur_qui_annule_tout_le_lot(sqlite, operation):
    """SQLite annule seul toute la transaction sur certaines erreurs (disque plein) : ni « a » ni « c » ne sont écrites."""
    async with asyncio.timeout(10):
        await panne_sql(sqlite, "ROLLBACK")
        await verifier_annulation(sqlite, await sqlite.appeler(operation, *"abc"))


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


ECRITURE_VOISINE = "UPDATE energy_providers SET website = 'https://example.test'"


async def passer_en_wal(banc):
    async with banc.temoin.connect() as conn:
        assert await conn.scalar(text("PRAGMA journal_mode=WAL")) == "wal"


@operations
async def test_ecriture_voisine_apres_lecture(sqlite, tmp_path, operation):
    """Le planificateur du client écrit entre la lecture de « a » et son écriture : le lot n'échoue pas."""
    refus = []

    def ecrire(conn, curseur, sql, parametres, contexte, multiple):
        requete = " ".join(sql.lower().split())
        if refus or " from offer_contributions where offer_contributions.id = ?" not in requete:
            return
        with sqlite3.connect(tmp_path / "offres.db", timeout=0) as voisine:
            try:
                voisine.execute(ECRITURE_VOISINE)
                refus.append(None)
            except sqlite3.OperationalError as e:
                refus.append(e.sqlite_errorname)
        voisine.close()

    async with asyncio.timeout(10):
        await passer_en_wal(sqlite)
        event.listen(sqlite.moteur.sync_engine, "after_cursor_execute", ecrire)
        reponse = await sqlite.appeler(operation, *"abc")
        event.remove(sqlite.moteur.sync_engine, "after_cursor_execute", ecrire)
        assert refus == ["SQLITE_BUSY"]
        await verifier_lot(sqlite, reponse, operation, "abc", echec=False)


@operations
async def test_base_occupee(sqlite, tmp_path, monkeypatch, operation):
    """Attente bornée avec les réglages du client : refus clair, rien d'écrit, et le même lot passe ensuite."""
    monkeypatch.setattr(energy_offers, "CONTRIBUTION_LOCK_WAIT_MS", 50)

    async def verifier_attente_habituelle():
        async with sqlite.moteur.connect() as conn:
            assert await conn.scalar(text("PRAGMA busy_timeout")) == BUSY_TIMEOUT_MS

    async with asyncio.timeout(10):
        event.listen(sqlite.moteur.sync_engine, "connect", apply_sqlite_pragmas)
        await sqlite.moteur.dispose()
        await verifier_attente_habituelle()  # connexion ouverte et base en WAL avant l'écriture voisine
        voisine = sqlite3.connect(tmp_path / "offres.db")
        try:
            voisine.execute(ECRITURE_VOISINE)
            corps = (await sqlite.appeler(operation, *"abc")).json()
            assert (corps["success"], corps["error"]["code"]) == (False, "CONTRIBUTION_LOCKED")
            await verifier_attente_habituelle()
            sqlite.mail.assert_not_called()
            await sqlite.verifier([(i, NOMS[i], "pending", None) for i in "abc"], [])
        finally:
            voisine.close()
        await verifier_lot(sqlite, await sqlite.appeler(operation, *"abc"), operation, "abc", echec=False)
        await verifier_attente_habituelle()

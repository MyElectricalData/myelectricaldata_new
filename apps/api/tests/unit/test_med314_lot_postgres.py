"""Décisions par lot sur PostgreSQL."""

import asyncio
from contextlib import contextmanager

import pytest
from sqlalchemy import event, text

from src.routers import energy_offers

from .med312_support import Pause, ouvrir_banc, taches
from .med314_support import operations, panne_python, preparer, succes, verifier_annulation, verifier_lot
from .postgres_reel import postgres_url  # noqa: F401


@pytest.fixture
async def pg(postgres_url, monkeypatch):  # noqa: F811
    async with ouvrir_banc(postgres_url, monkeypatch) as banc:
        yield banc


@contextmanager
def intercepter(pg, *, auteur=False, couper=False, pause=None):
    table, cible = ("users", pg.moderateur.id) if auteur else ("offer_contributions", "b")
    injectee = False

    def avant_execution(conn, curseur, sql, parametres, contexte, multiple):
        nonlocal injectee
        requete = " ".join(sql.lower().split())
        if not requete.startswith("select ") or "for update" in requete:
            return sql, parametres
        if f" from {table} where {table}.id =" not in requete:
            return sql, parametres
        if parametres == (cible,) and not injectee:
            injectee = True
            expression = "pg_terminate_backend(pg_backend_pid())" if couper else "1 / 0"
            return f"SELECT {expression} WHERE $1::text IS NOT NULL", parametres
        if pause and injectee and parametres == ("c",):
            conn.connection.dbapi_connection.run_async(lambda _: pause.premier_appel())
        return sql, parametres

    moteur = pg.moteur.sync_engine
    event.listen(moteur, "before_cursor_execute", avant_execution, retval=True)
    try:
        yield
        assert injectee
    finally:
        event.remove(moteur, "before_cursor_execute", avant_execution)


@operations
@pytest.mark.parametrize("ordre", ["bac", "abc", "acb"])
async def test_erreur_ecriture(pg, monkeypatch, operation, ordre):
    async with asyncio.timeout(10):
        await preparer(pg, monkeypatch)
        async with pg.temoin.begin() as conn:
            await conn.execute(text("""
                CREATE OR REPLACE FUNCTION refuser_b() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                    IF NEW.id = 'b' THEN RAISE EXCEPTION 'Échec sur b'; END IF;
                    RETURN NEW;
                END;
                $$
            """))
            await conn.execute(text("""
                CREATE TRIGGER refuser_b BEFORE UPDATE ON offer_contributions
                FOR EACH ROW EXECUTE FUNCTION refuser_b()
            """))
        reponse = await pg.appeler(operation, *ordre)
        await verifier_lot(pg, reponse, operation)


@operations
@pytest.mark.parametrize("cas", ["contribution", "auteur", "avec_inconnue"])
async def test_erreur_lecture(pg, monkeypatch, operation, cas):
    async with asyncio.timeout(10):
        auteur = cas == "auteur"
        inconnues = ["inconnue"] if cas == "avec_inconnue" else []
        await preparer(pg, monkeypatch, autre_auteur="b" if auteur else None)
        with intercepter(pg, auteur=auteur):
            reponse = await pg.appeler(operation, "a", *inconnues, "b", "c")
        await verifier_lot(pg, reponse, operation, ignorees=len(inconnues))


async def test_erreur_apres_ecriture(pg, monkeypatch):
    async with asyncio.timeout(10):
        await preparer(pg, monkeypatch)
        panne_python(monkeypatch)
        reponse = await pg.appeler("bulk-approve", *"abc")
        await verifier_lot(pg, reponse, "bulk-approve")


@operations
async def test_connexion_coupee(pg, monkeypatch, operation):
    async with asyncio.timeout(10):
        await preparer(pg, monkeypatch)
        if operation == "bulk-approve":
            appliquer = energy_offers.apply_contribution_changes
            coupure = False

            async def interrompre(contribution, db, reviewer_id):
                nonlocal coupure
                if contribution.id == "b":
                    coupure = True
                    await db.execute(text("SELECT pg_terminate_backend(pg_backend_pid())"))
                return await appliquer(contribution, db, reviewer_id)

            monkeypatch.setattr(energy_offers, "apply_contribution_changes", interrompre)
            reponse = await pg.appeler(operation, *"abc")
            assert coupure
        else:
            with intercepter(pg, couper=True):
                reponse = await pg.appeler(operation, *"abc")
        await verifier_annulation(pg, reponse)


@operations
async def test_point_de_sauvegarde_refuse(pg, monkeypatch, operation):
    """L'erreur frappe la pose du point de sauvegarde de b : tout le lot est annulé, « a » compris, et le commit se tait."""
    poses = 0

    def refuser_celui_de_b(conn, nom):
        nonlocal poses
        poses += 1
        if poses == 2:
            conn.exec_driver_sql("SELECT 1 / 0")

    async with asyncio.timeout(10):
        await preparer(pg, monkeypatch)
        event.listen(pg.moteur.sync_engine, "savepoint", refuser_celui_de_b)
        reponse = await pg.appeler(operation, *"abc")
        assert poses >= 2
        await verifier_annulation(pg, reponse)


@operations
async def test_id_repete_apres_echec(pg, monkeypatch, operation):
    """Panne passagère sur b, demandée deux fois : jamais à la fois traitée et en échec."""
    async with asyncio.timeout(10):
        await preparer(pg, monkeypatch)
        with intercepter(pg):
            reponse = await pg.appeler(operation, *"abbc")
        await verifier_lot(pg, reponse, operation, ignorees=1)


async def test_mail_de_rejet_unitaire(pg, monkeypatch):
    async with asyncio.timeout(10):
        await preparer(pg, monkeypatch, "ab")
        with intercepter(pg):
            reponse = await pg.appeler("bulk-reject", *"ab")
        await verifier_lot(pg, reponse, "bulk-reject", "a")


@operations
async def test_un_mail_par_auteur(pg, monkeypatch, operation):
    async with asyncio.timeout(10):
        await preparer(pg, monkeypatch, autre_auteur="c")
        with intercepter(pg):
            reponse = await pg.appeler(operation, *"abc")
        await verifier_lot(pg, reponse, operation)


@operations
async def test_verrou_conserve_apres_echec(pg, monkeypatch, operation):
    async with taches() as lancer:
        await preparer(pg, monkeypatch)
        pause = Pause()
        with intercepter(pg, pause=pause):
            lot = lancer(pg.appeler(operation, *"abc"))
            await asyncio.wait((lot, lancer(pause.entree.wait())), return_when=asyncio.FIRST_COMPLETED)
            assert pause.entree.is_set()
            try:
                approbation = lancer(pg.appeler("approve", "b"))
                await pg.attendre_verrou(approbation)
                assert not approbation.done()
            finally:
                pause.feu_vert.set()
            reponse = await lot
            succes(await approbation)
        await verifier_lot(pg, reponse, operation, b_approuvee=True)


@operations
@pytest.mark.parametrize("ignorees", [False, True], ids=["tout_traite", "inconnue_et_deja_decidee"])
async def test_sans_panne(pg, monkeypatch, operation, ignorees):
    async with asyncio.timeout(10):
        await preparer(pg, monkeypatch)
        if ignorees:
            succes(await pg.appeler("approve", "b"))
            reponse = await pg.appeler(operation, "a", "inconnue", "b", "c")
            await verifier_lot(pg, reponse, operation, echec=False, ignorees=2, b_approuvee=True)
        else:
            reponse = await pg.appeler(operation, *"abc")
            await verifier_lot(pg, reponse, operation, "abc", echec=False)

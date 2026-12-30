# ruff: noqa: F811
"""MED-312, sérialisation des décisions portant sur une même contribution."""

import asyncio
import re
from contextlib import AsyncExitStack
from time import monotonic
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from src.config import settings
from src.models import EnergyOffer, EnergyProvider, OfferContribution, User
from src.routers import energy_offers
from tests.unit.postgres_reel import postgres_url  # noqa: F401

from .med312_support import FEVRIER, FIN_JANVIER, JANVIER, ouvrir_banc, taches

OPERATIONS = ("approve", "reject", "PUT", "DELETE", "bulk-approve", "bulk-reject")


@pytest.fixture
async def pg(postgres_url, monkeypatch):
    async with ouvrir_banc(postgres_url, monkeypatch) as banc:
        yield banc


def grilles(nom="a", debut=FEVRIER, fin=None):
    return [(nom, kva, debut, fin) for kva in (6, 9)]


def succes(reponse):
    assert reponse.status_code == 200, reponse.text
    corps = reponse.json()
    assert corps["success"] is True, corps
    return corps["data"]


def erreur(reponse, code):
    assert reponse.status_code == 200, reponse.text
    corps = reponse.json()
    assert corps["success"] is False, corps
    assert corps["error"]["code"] == code
    if code == "INVALID_STATUS":
        assert corps["error"]["message"] == "Contribution already reviewed"


def bilan(reponse, traites, ignores):
    donnees = succes(reponse)
    assert (donnees["processed"], donnees["skipped"]) == (traites, ignores)
    assert not donnees.get("errors")


def occupee(reponse, operation):
    if operation in ("PUT", "DELETE"):
        assert reponse.status_code == 409, reponse.text
    else:
        erreur(reponse, "CONTRIBUTION_LOCKED")


async def verifier_operation(banc, operation, ids=("a",)):
    if operation == "DELETE":
        await banc.verifier([], [])
    elif operation == "PUT":
        await banc.verifier([("a", "Modifiée", "pending", None)], [])
    else:
        approuvee = operation.endswith("approve")
        statut = "approved" if approuvee else "rejected"
        await banc.verifier([(i, i, statut, banc.admin.id) for i in ids], [ligne for i in ids for ligne in grilles(i)] if approuvee else [])


@pytest.mark.parametrize(("premiere", "seconde", "precharger"), [
    ("approve", "approve", False), ("approve", "approve", True),
    ("approve", "reject", False), ("reject", "approve", False),
    ("approve", "PUT", False), ("approve", "DELETE", False),
    ("DELETE", "approve", False), ("PUT", "approve", False),
    ("approve", "bulk-approve", False), ("bulk-approve", "approve", False),
    ("bulk-reject", "approve", False),
    ("approve", "bulk-approve", True), ("approve", "bulk-reject", True),
])
async def test_decisions_successives(pg, monkeypatch, premiere, seconde, precharger):
    await pg.proposer()
    await pg.ancienne_grille()
    ids = ["a"]
    if seconde.startswith("bulk-"):
        ids.append(await pg.proposer("b"))
    pause = pg.suspendre(monkeypatch, premiere)
    async with taches() as lancer:
        a = lancer(pg.appeler(premiere, "a"))
        await pause.entree.wait()
        b = lancer(pg.appeler(seconde, *ids, compte=pg.moderateur, precharger=precharger))
        try:
            await pg.attendre_verrou(b)
        finally:
            pause.feu_vert.set()
        rep_a, rep_b = await a, await b

    decisions, catalogue = [], []
    cloture = None
    if premiere == "PUT":
        decisions.append(("a", "Modifiée", "approved", pg.moderateur.id))
        catalogue.extend(grilles("Modifiée"))
    elif premiere != "DELETE":
        approuvee = premiere.endswith("approve")
        decisions.append(("a", "a", "approved" if approuvee else "rejected", pg.admin.id))
        if approuvee:
            cloture = FIN_JANVIER
            catalogue.extend(grilles())
    if seconde.startswith("bulk-"):
        decisions.append(("b", "b", "approved" if seconde == "bulk-approve" else "rejected", pg.moderateur.id))
    if seconde == "bulk-approve":
        catalogue.extend(grilles("b"))
    await pg.verifier(decisions, [("a", 6, JANVIER, cloture), *catalogue])

    if premiere.startswith("bulk-"):
        bilan(rep_a, 1, 0)
    else:
        succes(rep_a)
    if seconde.startswith("bulk-"):
        bilan(rep_b, 1, 1)
    elif seconde in ("PUT", "DELETE"):
        assert rep_b.status_code == 400, rep_b.text
    elif premiere == "PUT":
        succes(rep_b)
    else:
        erreur(rep_b, "NOT_FOUND" if premiere == "DELETE" else "INVALID_STATUS")


async def sonder(conn, modele, identifiant):
    return (await conn.execute(select(modele.id).where(modele.id == identifiant).with_for_update(nowait=True))).scalar_one()


async def test_portee_du_verrou(pg, monkeypatch):
    await pg.proposer()
    await pg.proposer("b")
    await pg.ancienne_grille()
    pause = pg.suspendre(monkeypatch, "approve")
    async with taches() as lancer:
        a = lancer(pg.appeler("approve", "a"))
        await pause.entree.wait()
        try:
            async with pg.temoin.begin() as conn:
                for modele, identifiant in ((User, pg.auteur.id), (EnergyProvider, pg.fournisseur.id), (EnergyOffer, "ancienne"), (OfferContribution, "b")):
                    assert await sonder(conn, modele, identifiant) == identifiant
                with pytest.raises(DBAPIError) as e:
                    await sonder(conn, OfferContribution, "a")
                assert e.value.orig.sqlstate == "55P03"
        finally:
            pause.feu_vert.set()
        succes(await a)
    await pg.verifier([("a", "a", "approved", pg.admin.id), ("b", "b", "pending", None)], [("a", 6, JANVIER, FIN_JANVIER), *grilles()])


async def test_lots_croises(pg, monkeypatch):
    await pg.proposer()
    await pg.proposer("b")
    pause = pg.suspendre(monkeypatch, "bulk-approve")
    async with taches() as lancer:
        a = lancer(pg.appeler("bulk-approve", "a", "b"))
        await pause.entree.wait()
        b = lancer(pg.appeler("bulk-approve", "b", "a", compte=pg.moderateur))
        try:
            # Avec des verrous unitaires, B détient b et attend a quand A reprend.
            await pg.attendre_verrou(b)
        finally:
            pause.feu_vert.set()
        rep_a, rep_b = await a, await b
    await pg.verifier([(i, i, "approved", pg.admin.id) for i in "ab"], grilles() + grilles("b"))
    bilan(rep_a, 2, 0)
    bilan(rep_b, 0, 2)


@pytest.mark.parametrize("operation", ["bulk-approve", "bulk-reject"])
async def test_lot_verrouille_en_une_lecture_triee_et_traite_dans_l_ordre_recu(pg, operation):
    await pg.proposer("z", "Tarif", JANVIER)
    await pg.proposer("a", "Tarif", FEVRIER)
    async with taches() as lancer:
        async with pg.verrou("a"):
            lot = lancer(pg.appeler(operation, "z", "a"))
            await pg.attendre_verrou(lot)
            assert not lot.done()
            # Le premier id reçu reste libre tant que le plus petit id est indisponible.
            async with pg.temoin.begin() as conn:
                assert await sonder(conn, OfferContribution, "z") == "z"
        reponse = await lot
    approbation = operation == "bulk-approve"
    statut = "approved" if approbation else "rejected"
    await pg.verifier([(i, "Tarif", statut, pg.admin.id) for i in "az"],
                      grilles("Tarif", JANVIER, FIN_JANVIER) + grilles("Tarif") if approbation else [])
    bilan(reponse, 2, 0)
    # Les grilles écrites se verrouillent à part (MED-300) : seuls les verrous de contribution sont comptés
    verrous = [sql.lower() for sql in pg.sql if re.search(r"\bfrom\s+offer_contributions\b.*\bfor\s+update\b", sql, re.I | re.S)]
    assert len(verrous) == 1, verrous


@pytest.mark.parametrize("operation", ["bulk-approve", "bulk-reject"])
@pytest.mark.parametrize("invalide", [42, None, {"id": "a"}, "a\0", "inconnu", "a"], ids=["nombre", "null", "objet", "octet-nul", "inconnu", "doublon"])
@pytest.mark.parametrize("en_premier", [True, False], ids=["avant", "apres"])
async def test_id_a_ignorer_dans_un_lot(pg, operation, invalide, en_premier):
    """Un id illisible, inconnu ou répété est ignoré, le reste du lot est vraiment écrit."""
    await pg.proposer()
    reponse = await pg.appeler(operation, *((invalide, "a") if en_premier else ("a", invalide)))
    await verifier_operation(pg, operation)
    bilan(reponse, 1, 1)


def test_constante_inferieure_au_delai_du_pool():
    assert energy_offers.CONTRIBUTION_LOCK_WAIT_MS == 5000
    assert energy_offers.CONTRIBUTION_LOCK_WAIT_MS / 1000 < settings.DB_POOL_TIMEOUT


@pytest.mark.parametrize("operation", OPERATIONS)
async def test_expiration_puis_nouvel_essai(pg, monkeypatch, operation):
    monkeypatch.setattr(energy_offers, "CONTRIBUTION_LOCK_WAIT_MS", 400, raising=False)
    await pg.proposer()
    ids = ["a", await pg.proposer("b")] if operation.startswith("bulk-") else ["a"]
    async with pg.verrou(ids[-1]):
        async with asyncio.timeout(2):
            reponse = await pg.appeler(operation, *ids)
        await pg.verifier([(i, i, "pending", None) for i in ids], [])
        occupee(reponse, operation)
    reponse = await pg.appeler(operation, *ids)
    await verifier_operation(pg, operation, ids)
    if operation.startswith("bulk-"):
        bilan(reponse, len(ids), 0)
    else:
        succes(reponse)


@pytest.mark.parametrize("operation", ["approve", "DELETE", "bulk-approve"])
async def test_lock_timeout_du_serveur_plus_court(pg, operation):
    """Un lock_timeout réglé sur la base répond aussi « occupée », pas une erreur 500."""
    await pg.proposer()
    async with pg.temoin.begin() as conn:
        await conn.execute(text("ALTER ROLE postgres SET lock_timeout = '200ms'"))
    try:
        await pg.moteur.dispose()
        async with pg.verrou("a"):
            occupee(await pg.appeler(operation, "a"), operation)
    finally:
        async with pg.temoin.begin() as conn:
            await conn.execute(text("ALTER ROLE postgres RESET lock_timeout"))
    await pg.verifier([("a", "a", "pending", None)], [])


@pytest.mark.parametrize("operation", ["bulk-approve", "bulk-reject"])
async def test_borne_totale_du_lot(pg, monkeypatch, operation):
    monkeypatch.setattr(energy_offers, "CONTRIBUTION_LOCK_WAIT_MS", 400, raising=False)
    async with AsyncExitStack() as pile, taches() as lancer:
        verrous = []
        for i in "abc":
            await pg.proposer(i)
            verrou = await pile.enter_async_context(AsyncExitStack())
            await verrou.enter_async_context(pg.verrou(i))
            verrous.append(verrou)

        requete = lancer(pg.appeler(operation, *"abc"))
        await pg.attendre_verrou(requete)

        async def liberer():
            for verrou in verrous:
                await asyncio.sleep(0.3)
                await verrou.aclose()

        liberation = lancer(liberer())
        depart = monotonic()
        reponse = await requete
        assert monotonic() - depart < 0.8
        await liberation
    await pg.verifier([(i, i, "pending", None) for i in "abc"], [])
    occupee(reponse, operation)


async def test_pool_sature_reste_disponible(pg, monkeypatch):
    monkeypatch.setattr(energy_offers, "CONTRIBUTION_LOCK_WAIT_MS", 400, raising=False)
    await pg.proposer()
    async with pg.verrou("a"), taches() as lancer:
        a = lancer(pg.appeler("approve", "a"))
        b = lancer(pg.appeler("approve", "a", compte=pg.moderateur))
        await pg.attendre_verrou(a, b)
        assert not a.done() and not b.done()
        assert pg.moteur.pool.checkedout() == 2
        async with asyncio.timeout(3):
            lecture = await pg.client.get("/energy/providers")
        assert succes(lecture)[0]["id"] == pg.fournisseur.id
        for reponse in (await a, await b):
            occupee(reponse, "approve")
    assert pg.moteur.pool.checkedout() == 0
    await pg.verifier([("a", "a", "pending", None)], [])


async def test_application_plus_longue_que_la_borne(pg, monkeypatch):
    monkeypatch.setattr(energy_offers, "CONTRIBUTION_LOCK_WAIT_MS", 300, raising=False)
    await pg.proposer()
    appliquer = energy_offers.apply_contribution_changes

    async def lente(contribution, db, reviewer_id):
        await db.execute(text("SELECT pg_sleep(0.6)"))
        return await appliquer(contribution, db, reviewer_id)

    monkeypatch.setattr(energy_offers, "apply_contribution_changes", lente)
    reponse = await pg.appeler("approve", "a")
    await verifier_operation(pg, "approve")
    succes(reponse)


@pytest.mark.parametrize(("operation", "notification"), [
    ("reject", "send_rejection_notification"),
    ("bulk-approve", "send_batch_approval_notification"),
    ("bulk-reject", "send_batch_rejection_notification"),
])
async def test_mail_apres_commit(pg, monkeypatch, operation, notification):
    ids = ["a", "b"] if operation.startswith("bulk-") else ["a"]
    for i in ids:
        await pg.proposer(i)
    observations = []

    async def controler(*args):
        async with pg.temoin.begin() as conn:
            for i in ids:
                statut = select(OfferContribution.status).where(OfferContribution.id == i).with_for_update(nowait=True)
                observations.append((i, await conn.scalar(statut)))

    mail = AsyncMock(side_effect=controler)
    monkeypatch.setattr(energy_offers, notification, mail)
    reponse = await pg.appeler(operation, *ids)
    approuvees = operation == "bulk-approve"
    statut = "approved" if approuvees else "rejected"
    await pg.verifier([(i, i, statut, pg.admin.id) for i in ids], [ligne for i in ids for ligne in grilles(i)] if approuvees else [])
    succes(reponse)
    mail.assert_awaited_once()
    assert observations == [(i, statut) for i in ids]


@pytest.mark.parametrize("operation", OPERATIONS)
async def test_sqlite_sans_instruction_postgresql(monkeypatch, operation):
    async with ouvrir_banc("sqlite+aiosqlite:///:memory:", monkeypatch) as banc:
        await banc.proposer()
        reponse = await banc.appeler(operation, "a")
        await verifier_operation(banc, operation)
        if operation.startswith("bulk-"):
            bilan(reponse, 1, 0)
        else:
            succes(reponse)
        assert not [sql for sql in banc.sql if re.search(r"for\s+update|statement_timeout|lock_timeout|set_config", sql, re.I)]

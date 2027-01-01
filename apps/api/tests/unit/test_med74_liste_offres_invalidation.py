"""MED-74, visibilité immédiate des écritures entre deux processus partageant Valkey."""

import asyncio
import gzip
import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import Mock

import pytest

from src.models import EnergyOffer, OfferContribution
from src.services.cache import cache_service
from src.services.price_update_service import PriceUpdateService

from .med74_support import EPOQUE, URL, ValkeyEnPanne, ValkeySansMarqueur, lire, sans_horodatage, succes
from .med312_support import JANVIER, Pause, SessionRequete, taches
from .med74_support import banc_offres  # noqa: F401
from .postgres_reel import postgres_url  # noqa: F401

OFFRE = f"{URL}/ancienne"
APPROUVER = "/energy/contributions/verte/approve"
INITIALE = ("a", 6, 5)
ARCHIVE = ("Archive", 6, 4)
MODIFIEE = ("a", 6, 17)
PRIX = {"subscription_price": 17}


def variantes(nom):
    return [(nom, 6, 16), (nom, 9, 19)]


def verifier_listes(listes, *actuelles, archive=True):
    """Les puissances d'une même contribution ont la même date, leur ordre relatif est libre."""
    for historique, corps in listes.items():
        offres = [(o["name"], o["power_kva"], Decimal(str(o["subscription_price"]))) for o in corps["data"]]
        attendues = [*actuelles]
        if historique and archive:
            attendues.append(ARCHIVE)
        assert sorted(offres) == sorted(attendues), historique


class DeuxProcessus:
    def __init__(self, banc):
        from src.services import offer_list_cache

        self.banc = banc
        self.module = offer_list_cache
        self.lecteur = offer_list_cache.new_offers_cache()
        self.ecrivain = offer_list_cache.new_offers_cache()
        assert self.lecteur is not self.ecrivain
        banc.monkeypatch.setattr(offer_list_cache, "offers_cache", self.ecrivain)

    async def listes(self, *, auteur=False):
        # Après chaque lecture, rendre la main à A, même si son commit est encore suspendu.
        instance = self.ecrivain if auteur else self.lecteur
        with self.banc.monkeypatch.context() as remplacement:
            remplacement.setattr(self.module, "offers_cache", instance)
            return {historique: succes(await lire(self.banc, historique)) for historique in (False, True)}

    async def chauffer(self):
        listes = await self.listes()
        entrees = [json.loads(gzip.decompress(brut)) for brut in self.banc.valkey.entrees().values()]
        for corps in listes.values():
            assert corps in entrees
        self.banc.selects.clear()
        assert await self.listes() == listes
        assert not self.banc.selects
        return listes

    async def ecrire(self, methode, chemin, **options):
        assert self.module.offers_cache is self.ecrivain
        headers = {"Authorization": f"Bearer {self.banc.admin.client_secret}"}
        return await self.banc.client.request(methode, chemin, headers=headers, **options)

    async def verifier_lecture_inchangee(self):
        apres = await self.listes()
        for historique, avant in self.avant.items():
            assert sans_horodatage(apres[historique]) == sans_horodatage(avant)


async def preparer(banc):
    processus = DeuxProcessus(banc)
    await banc.ancienne_grille()
    async with banc.sessions.begin() as db:
        db.add(
            EnergyOffer(
                id="archive",
                provider_id=banc.fournisseur.id,
                name="Archive",
                offer_type="BASE",
                power_kva=6,
                subscription_price=4,
                valid_from=JANVIER - timedelta(days=60),
                valid_to=JANVIER - timedelta(days=30),
            )
        )
    processus.avant = await processus.chauffer()
    verifier_listes(processus.avant, INITIALE)
    return processus


async def test_approbation(banc):
    await banc.proposer("verte")
    processus = await preparer(banc)
    succes(await processus.ecrire("POST", APPROUVER))
    verifier_listes(await processus.listes(), INITIALE, *variantes("verte"))


async def test_approbation_en_lot(banc):
    ids = [await banc.proposer(nom) for nom in ("verte", "bleue")]
    processus = await preparer(banc)
    reponse = await processus.ecrire("POST", "/energy/contributions/bulk-approve", json={"contribution_ids": ids})
    assert succes(reponse)["data"]["processed"] == 2
    verifier_listes(await processus.listes(), INITIALE, *variantes("verte"), *variantes("bleue"))


async def test_modification_offre(banc):
    processus = await preparer(banc)
    succes(await processus.ecrire("PUT", OFFRE, json=PRIX))
    verifier_listes(await processus.listes(), MODIFIEE)


async def test_suppression_offre(banc):
    processus = await preparer(banc)
    succes(await processus.ecrire("DELETE", OFFRE))
    verifier_listes(await processus.listes())


async def test_suppression_fournisseur(banc):
    processus = await preparer(banc)
    succes(await processus.ecrire("DELETE", f"/energy/providers/{banc.fournisseur.id}"))
    verifier_listes(await processus.listes(), archive=False)


async def test_purge_fournisseur(banc):
    processus = await preparer(banc)
    reponse = await processus.ecrire("DELETE", "/admin/offers/purge", params={"provider": banc.fournisseur.name})
    assert succes(reponse)["data"]["deleted_count"] == 2
    verifier_listes(await processus.listes(), archive=False)


async def test_application_des_prix(banc, monkeypatch):
    async def appliquer(service, provider_name, fingerprint, create, close, cached):
        offre = await service.db.get(EnergyOffer, "ancienne")
        offre.subscription_price = Decimal("17")
        return {"offers_created": 0, "offers_updated": 1, "offers_closed": 0}

    nom = banc.fournisseur.name
    monkeypatch.setitem(PriceUpdateService.SCRAPERS, nom, Mock(side_effect=AssertionError("Scraper interdit")))
    monkeypatch.setattr(PriceUpdateService, "_apply", appliquer)
    processus = await preparer(banc)
    reponse = await processus.ecrire(
        "POST", "/admin/offers/apply", params={"provider": nom}, json={"fingerprint": "apercu-test"}
    )
    assert succes(reponse)["data"]["result"]["offers_updated"] == 1
    verifier_listes(await processus.listes(), MODIFIEE)


async def test_rejet_sans_changement(banc):
    await banc.proposer("verte")
    processus = await preparer(banc)
    succes(await processus.ecrire("POST", "/energy/contributions/verte/reject", json={"reason": "Prix incorrect"}))
    await processus.verifier_lecture_inchangee()


async def test_rejet_en_lot_sans_changement(banc):
    ids = [await banc.proposer(nom) for nom in ("verte", "bleue")]
    processus = await preparer(banc)
    corps = {"contribution_ids": ids, "reason": "Prix incorrect"}
    reponse = await processus.ecrire("POST", "/energy/contributions/bulk-reject", json=corps)
    assert succes(reponse)["data"]["processed"] == 2
    await processus.verifier_lecture_inchangee()


async def test_creation_fournisseur_sans_changement(banc):
    processus = await preparer(banc)
    succes(await processus.ecrire("POST", "/energy/providers", json={"name": "Autre fournisseur"}))
    await processus.verifier_lecture_inchangee()


@pytest.mark.parametrize("operation", ["put", "approve"])
async def test_invalidation_apres_commit(banc, monkeypatch, operation):
    if operation == "approve":
        await banc.proposer("verte")
    processus = await preparer(banc)
    pause = Pause()
    commit = SessionRequete.commit

    async def suspendre(session):
        # Le premier commit de l'authentification ne modifie ni offre ni contribution.
        if any(isinstance(obj, (EnergyOffer, OfferContribution)) for obj in (*session.dirty, *session.new)):
            await pause.premier_appel()
        await commit(session)

    monkeypatch.setattr(SessionRequete, "commit", suspendre)
    async with taches() as lancer:
        if operation == "put":
            ecriture = lancer(processus.ecrire("PUT", OFFRE, json=PRIX))
            attendues = [MODIFIEE]
        else:
            ecriture = lancer(processus.ecrire("POST", APPROUVER))
            attendues = [INITIALE, *variantes("verte")]
        await pause.entree.wait()
        try:
            # Forcer B à repeupler les deux entrées sans changer l'époque durant la transaction de A.
            await banc.valkey.delete(*banc.valkey.entrees())
            verifier_listes(await processus.chauffer(), INITIALE)
        finally:
            pause.feu_vert.set()
        succes(await ecriture)
    verifier_listes(await processus.listes(), *attendues)


@pytest.mark.parametrize("perte", ["redemarrage", "eviction"])
async def test_perte_de_l_epoque_partagee(banc, perte):
    processus = await preparer(banc)
    for prix in (11, 12):
        succes(await processus.ecrire("PUT", OFFRE, json={"subscription_price": prix}))
        verifier_listes(await processus.chauffer(), ("a", 6, prix))
    # Deux invalidations ont eu lieu ; la forme du marqueur (compteur, jeton) est libre
    assert await banc.valkey.get(EPOQUE) is not None
    if perte == "redemarrage":
        await banc.valkey.delete(*banc.valkey.valeurs)
        assert not banc.valkey.valeurs
    else:
        assert await banc.valkey.delete(EPOQUE) == 1
        assert banc.valkey.entrees()

    verifier_listes(await processus.chauffer(), ("a", 6, 12))
    succes(await processus.ecrire("PUT", OFFRE, json=PRIX))
    verifier_listes(await processus.listes(), MODIFIEE)


async def test_panne_pendant_ecriture_puis_retour_de_valkey(banc, monkeypatch):
    processus = await preparer(banc)
    verifier_listes(await processus.listes(auteur=True), INITIALE)
    with monkeypatch.context() as panne:
        panne.setattr(cache_service, "redis_client", ValkeyEnPanne())
        succes(await processus.ecrire("PUT", OFFRE, json=PRIX))
    verifier_listes(await processus.listes(auteur=True), MODIFIEE)


async def test_ecriture_manquee_par_valkey_publiee_a_la_lecture_suivante(banc, monkeypatch):
    """L'écrivain n'a jamais lu le marqueur courant : il ne doit pas l'adopter, mais publier le sien."""
    processus = await preparer(banc)
    with monkeypatch.context() as panne:
        panne.setattr(cache_service, "redis_client", ValkeyEnPanne())
        succes(await processus.ecrire("PUT", OFFRE, json=PRIX))
        verifier_listes(await processus.listes(auteur=True), MODIFIEE)
    verifier_listes(await processus.listes(auteur=True), MODIFIEE)
    verifier_listes(await processus.listes(), MODIFIEE)


async def test_marqueur_illisible_ne_ressert_pas_l_ancienne_liste(banc, monkeypatch):
    """L'ancienne entrée est encore dans Valkey, mais rien ne dit plus qu'elle est à jour."""
    processus = await preparer(banc)
    anciennes = banc.valkey.entrees()
    succes(await processus.ecrire("PUT", OFFRE, json=PRIX))
    banc.valkey.valeurs.update(anciennes)
    with monkeypatch.context() as panne:
        panne.setattr(cache_service, "redis_client", ValkeySansMarqueur(banc.valkey))
        verifier_listes(await processus.listes(), MODIFIEE)
        assert banc.valkey.entrees() == anciennes, "liste d'époque inconnue gardée dans Valkey"

        banc.selects.clear()
        reponses = await asyncio.gather(*(lire(banc) for _ in range(20)))
        assert len(banc.selects) == 1
        verifier_listes({False: succes(reponses[0])}, MODIFIEE)
    verifier_listes(await processus.listes(), MODIFIEE)


async def test_ecriture_supprime_les_listes_perimees(banc):
    """Une série d'écritures ne doit pas empiler des listes mortes jusqu'à leur expiration."""
    processus = await preparer(banc)
    for prix in (11, 12, 13):
        assert len(banc.valkey.entrees()) == 2
        succes(await processus.ecrire("PUT", OFFRE, json={"subscription_price": prix}))
        assert not banc.valkey.entrees()
        verifier_listes(await processus.listes(), ("a", 6, prix))


async def test_modification_refusee_sans_changement(banc):
    processus = await preparer(banc)
    reponse = await processus.ecrire("PUT", f"{URL}/inexistante", json=PRIX)
    assert reponse.status_code == 200
    assert reponse.json()["success"] is False
    assert reponse.json()["error"]["code"] == "NOT_FOUND"
    await processus.verifier_lecture_inchangee()

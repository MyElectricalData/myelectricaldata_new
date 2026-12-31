"""MED-74, contenu, compression et partage du calcul des listes publiques."""

import asyncio
import gzip
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi import FastAPI

from src.config import settings
from src.models import EnergyOffer
from src.routers import energy_offers
from src.services.cache import cache_service
from src.services.response_cache import SharedResponseCache

from .med74_support import EPOQUE, GZIP, PREFIXE, URL, FauxValkey, ValkeyEnPanne, lire, sans_horodatage, succes
from .med74_support import banc_offres  # noqa: F401
from .postgres_reel import postgres_url  # noqa: F401


@pytest.fixture
async def catalogue(banc):
    """Un seul fournisseur, avec un ordre de début strict pour comparer les listes entières."""
    maintenant = datetime.now(UTC)

    def offre(nom, jours, **champs):
        return EnergyOffer(
            id=nom,
            name=nom,
            provider_id=banc.fournisseur.id,
            valid_from=maintenant - timedelta(days=jours),
            subscription_price=Decimal("12.34567"),
            **champs,
        )

    async with banc.sessions.begin() as db:
        db.add_all(
            [
                offre("Base", 1, offer_type="BASE", base_price=Decimal("0.20123")),
                offre(
                    "Heures creuses",
                    2,
                    offer_type="HC_HP",
                    hc_price=Decimal("0.14567"),
                    hp_price=Decimal("0.22222"),
                    hc_schedules={"monday": "22:00-06:00"},
                    valid_to=maintenant + timedelta(days=30),
                ),
                offre("Inactive", 3, offer_type="BASE", is_active=False),
                offre("Expirée", 4, offer_type="BASE", valid_to=maintenant - timedelta(days=1)),
            ]
        )
    return banc


def verifier_vary(reponse):
    assert "accept-encoding" in {champ.strip().lower() for champ in reponse.headers.get("vary", "").split(",")}


async def test_cache_du_processus_et_fabrique(monkeypatch):
    from src.services import offer_list_cache

    courant = offer_list_cache.offers_cache
    autre = offer_list_cache.new_offers_cache()
    assert courant is not autre
    for cache in (courant, autre):
        assert isinstance(cache, SharedResponseCache)
        assert cache.prefix == PREFIXE
        assert cache.ttl == 300

    valkey = FauxValkey()
    monkeypatch.setattr(cache_service, "redis_client", valkey)
    monkeypatch.setattr(offer_list_cache, "offers_cache", autre)
    await offer_list_cache.invalidate_offers_cache()
    premiere = await valkey.get(EPOQUE)
    assert premiere is not None
    await offer_list_cache.invalidate_offers_cache()
    assert await valkey.get(EPOQUE) != premiere


@pytest.mark.parametrize("historique", [False, True])
async def test_meme_json_que_la_liste_filtree(catalogue, historique):
    reponse = await lire(catalogue, historique)
    assert reponse.headers.get("content-encoding") == "gzip"
    corps = succes(reponse)
    assert corps["conventions"]
    reference = await lire(catalogue, historique, provider_id=catalogue.fournisseur.id)
    assert sans_horodatage(corps) == sans_horodatage(succes(reference))


async def test_gzip_sur_le_fil_et_dans_valkey(catalogue):
    async with catalogue.client.stream("GET", URL, headers=GZIP) as reponse:
        assert reponse.status_code == 200
        assert reponse.headers.get("content-encoding") == "gzip"
        verifier_vary(reponse)
        brut = b"".join([bloc async for bloc in reponse.aiter_raw()])
    assert brut.startswith(b"\x1f\x8b")
    corps = json.loads(gzip.decompress(brut))
    assert [offre["name"] for offre in corps["data"]] == ["Base", "Heures creuses"]
    (stocke,) = catalogue.valkey.entrees().values()
    assert json.loads(gzip.decompress(stocke)) == corps


@pytest.mark.parametrize("encodage", ["identity", "gzip;q=0"])
async def test_refus_de_gzip(catalogue, encodage):
    reference = succes(await lire(catalogue))
    reponse = await lire(catalogue, encodage=encodage)
    assert "content-encoding" not in reponse.headers
    verifier_vary(reponse)
    assert sans_horodatage(succes(reponse)) == sans_horodatage(reference)


async def test_un_calcul_par_rafale_et_deux_entrees_distinctes(catalogue):
    valkey = catalogue.valkey
    attendus = {}
    for historique in (False, True):
        noms = ["Base", "Heures creuses"] + (["Inactive", "Expirée"] if historique else [])
        avant = set(valkey.entrees())
        catalogue.selects.clear()
        reponses = await asyncio.gather(*(lire(catalogue, historique) for _ in range(20)))
        assert len(catalogue.selects) == 1
        attendus[historique] = succes(reponses[0])
        assert [offre["name"] for offre in attendus[historique]["data"]] == noms
        assert all(succes(reponse) == attendus[historique] for reponse in reponses)
        (cle,) = set(valkey.entrees()) - avant
        assert valkey.ttls[cle] == 300
        assert json.loads(gzip.decompress(await valkey.get(cle))) == attendus[historique]

        catalogue.selects.clear()
        assert succes(await lire(catalogue, historique)) == attendus[historique]
        assert not catalogue.selects

    assert len(valkey.entrees()) == 2
    assert succes(await catalogue.client.get(URL, headers=GZIP)) == attendus[False]
    assert not catalogue.selects


async def test_valkey_en_panne_puis_absent(catalogue, monkeypatch):
    reference = succes(await lire(catalogue, provider_id=catalogue.fournisseur.id))
    for client in (ValkeyEnPanne(), None):
        monkeypatch.setattr(cache_service, "redis_client", client)
        reponse = await lire(catalogue)
        assert reponse.headers.get("content-encoding") == "gzip"
        assert sans_horodatage(succes(reponse)) == sans_horodatage(reference)


@pytest.mark.parametrize("historique", [False, True])
async def test_filtre_fournisseur_hors_cache(catalogue, historique):
    """Non-régression déjà verte aujourd'hui, même avec un identifiant arbitraire."""
    for identifiant in (catalogue.fournisseur.id, "inconnu/arbitraire"):
        catalogue.selects.clear()
        for _ in range(2):
            reponse = await lire(catalogue, historique, provider_id=identifiant)
            assert "content-encoding" not in reponse.headers
            offres = succes(reponse)["data"]
            assert bool(offres) == (identifiant == catalogue.fournisseur.id)
            catalogue.valkey.verifier_absence()
        assert len(catalogue.selects) == 2


async def test_saisie_locale_visible_immediatement(banc, monkeypatch):
    """Non-régression déjà verte aujourd'hui, le client lit directement ses propres offres."""
    monkeypatch.setattr(settings, "SERVER_MODE", False)
    monkeypatch.setattr(settings, "MED_CLIENT_ID", "client-test")
    monkeypatch.setattr(settings, "MED_CLIENT_SECRET", "secret-test")
    for historique in (False, True):
        reponse = await lire(banc, historique)
        assert "content-encoding" not in reponse.headers
        assert succes(reponse)["data"] == []
    banc.valkey.verifier_absence()
    saisie = {"name": "Locale", "offer_type": "BASE", "subscription_price": 12, "base_price": 0.21}
    creation = succes(await banc.client.post("/energy/custom-offers", json=saisie), 201)
    for historique in (False, True):
        reponse = await lire(banc, historique)
        assert "content-encoding" not in reponse.headers
        assert [offre["id"] for offre in succes(reponse)["data"]] == [creation["data"]["id"]]
    banc.valkey.verifier_absence()


def test_schema_openapi():
    """Non-régression déjà verte aujourd'hui, le schéma public conserve EnergyOffersResponse."""
    app = FastAPI()
    app.include_router(energy_offers.router)
    contenu = app.openapi()["paths"][URL]["get"]["responses"]["200"]["content"]
    assert contenu["application/json"]["schema"]["$ref"] == "#/components/schemas/EnergyOffersResponse"

"""Source des prix dans le catalogue et lors d'une édition administrative."""

import re
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from src.models import EnergyOffer
from src.services.offer_grids import PARIS

from .med312_support import FICHE, JANVIER, ouvrir_banc

JOUR = date(2025, 12, 12)
EMPREINTE = "ab12" * 16
SOURCE = (FICHE, JOUR, EMPREINTE)
VIDE = (None, None, None)
CLES = ("source_url", "source_read_on", "source_sha256")
AUTRE = "http://example.test/autre.pdf"
AUJOURDHUI = datetime.now(PARIS).date()
DEMAIN = (AUJOURDHUI + timedelta(days=1)).isoformat()


@pytest.fixture
async def banc(monkeypatch):
    async with ouvrir_banc("sqlite+aiosqlite:///:memory:", monkeypatch) as instance:
        instance.client.headers["Authorization"] = f"Bearer {instance.admin.client_secret}"
        yield instance


async def ajouter(banc, identifiant="a", source=SOURCE, **champs):
    async with banc.sessions.begin() as db:
        offre = EnergyOffer(id=identifiant, provider_id=banc.fournisseur.id, name="Azur", offer_type="BASE",
                            power_kva=6, subscription_price=15, base_price=Decimal("0.20"), valid_from=JANVIER, **champs)
        offre.source_url, offre.source_read_on, offre.source_sha256 = source
        db.add(offre)


def verifier_source(offre, attendu):
    assert set(CLES) <= offre.keys()
    assert tuple(offre[cle] for cle in CLES) == attendu


@pytest.mark.parametrize("historique", [False, True])
async def test_catalogue_avec_et_sans_source(banc, historique):
    await ajouter(banc, "inconnue", VIDE, offer_url=AUTRE)
    await ajouter(banc)
    await ajouter(banc, "archive", (AUTRE, JOUR, None), is_active=False)
    params = {"include_history": "true"} if historique else {}
    corps = (await banc.client.get("/energy/offers", params=params)).json()
    assert corps["success"], corps
    attendues = {"inconnue": VIDE, "a": (FICHE, JOUR.isoformat(), EMPREINTE)}
    if historique:
        attendues["archive"] = (AUTRE, JOUR.isoformat(), None)
    for offre in corps["data"]:
        verifier_source(offre, attendues.pop(offre["id"]))
    assert not attendues


async def test_prix_saisis_sur_le_client_sans_source(banc):
    reponse = await banc.client.post("/energy/custom-offers", json={
        "name": "Mon contrat", "offer_type": "BASE", "subscription_price": 12, "base_price": 0.21,
    })
    assert reponse.status_code == 201, reponse.text
    verifier_source(reponse.json()["data"], VIDE)


@pytest.mark.parametrize(("corps", "attendu"), [
    pytest.param({"source_url": AUTRE, "source_read_on": AUJOURDHUI.isoformat(), "source_sha256": "CD" * 32,
                  "base_price": 0.21}, (AUTRE, AUJOURDHUI, "cd" * 32), id="lecture-complete"),
    pytest.param({"source_url": AUTRE}, (AUTRE, None, None), id="adresse-seule"),
    pytest.param({"source_url": AUTRE, "source_read_on": JOUR.isoformat()}, (AUTRE, JOUR, None), id="sans-empreinte"),
    pytest.param({"subscription_price": 15.01}, VIDE, id="abonnement"),
    pytest.param({"base_price": 0.2001, **dict.fromkeys(CLES)}, VIDE, id="prix-et-champs-nuls"),
    pytest.param({"name": "Ciel", "base_price": "0.20000"}, SOURCE, id="meme-prix"),
    pytest.param({"description": "Bleu", "source_url": ""}, SOURCE, id="adresse-vide"),
])
async def test_edition_remplace_la_source_en_bloc(banc, corps, attendu):
    await ajouter(banc)
    rep = (await banc.client.put("/energy/offers/a", json=corps)).json()
    assert rep["success"], rep
    async with banc.sessions() as db:
        offre = await db.get(EnergyOffer, "a")
        assert offre.base_price == Decimal(str(corps.get("base_price", 0.2)))
        assert offre.subscription_price == Decimal(str(corps.get("subscription_price", 15)))
        assert (offre.source_url, offre.source_read_on, offre.source_sha256) == attendu


@pytest.mark.parametrize(("prix", "attendu"), [(0.2, SOURCE), (0.23, VIDE)], ids=["meme-prix", "prix-change"])
async def test_source_renvoyee_telle_quelle_n_est_pas_une_lecture(banc, prix, attendu):
    """Le formulaire d'administration renvoie toute l'offre lue, source comprise."""
    await ajouter(banc)
    (lue,) = (await banc.client.get("/energy/offers")).json()["data"]
    rep = (await banc.client.put("/energy/offers/a", json=lue | {"base_price": prix})).json()
    assert rep["success"], rep
    async with banc.sessions() as db:
        offre = await db.get(EnergyOffer, "a")
        assert offre.base_price == Decimal(str(prix))
        assert (offre.source_url, offre.source_read_on, offre.source_sha256) == attendu


def sources_invalides(adresse):
    lecture = {adresse: FICHE, "source_read_on": JOUR.isoformat()}
    empreinte = r"empreinte|sha|hexad|64"
    jour = r"date|jour|lecture|read_on|futur"
    lien = r"url|adresse|lien|fiche|http|page"
    return [
        pytest.param(lecture | {"source_sha256": "a" * 63}, empreinte, id="trop-courte"),
        pytest.param(lecture | {"source_sha256": "g" * 64}, empreinte, id="non-hexadecimale"),
        pytest.param({adresse: FICHE, "source_read_on": "2025-02-30"}, jour, id="illisible"),
        pytest.param({adresse: FICHE, "source_read_on": DEMAIN}, jour, id="demain"),
        pytest.param({adresse: FICHE, "source_sha256": EMPREINTE}, jour, id="sans-date"),
        pytest.param({"source_read_on": JOUR.isoformat()}, lien, id="sans-adresse"),
        pytest.param(lecture | {adresse: "ftp://example.test/prix"}, lien, id="fiche-invalide"),
        pytest.param({"offer_url": "file:///prix"}, lien, id="page-invalide"),
        pytest.param(lecture | {adresse: "https://:443/prix.pdf"}, lien, id="sans-hote"),
    ]


@pytest.mark.parametrize(("invalide", "motif"), [
    *sources_invalides("source_url"),
    pytest.param({"source_url": "ftp://example.test/prix"}, "url|adresse|lien|http", id="adresse-seule-invalide"),
])
async def test_edition_invalide_ne_modifie_rien(banc, invalide, motif):
    await ajouter(banc)

    async def photo():
        async with banc.sessions() as db:
            return dict((await db.execute(EnergyOffer.__table__.select())).mappings().one())

    avant = await photo()
    corps = {"name": "Modifiée", "base_price": 0.29, **invalide}
    rep = (await banc.client.put("/energy/offers/a", json=corps)).json()
    assert rep["success"] is False, rep
    assert rep["error"]["code"] == "INVALID_DATA"
    assert re.search(motif, rep["error"]["message"], re.I)
    assert await photo() == avant

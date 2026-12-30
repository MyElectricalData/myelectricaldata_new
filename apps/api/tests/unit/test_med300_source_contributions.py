# ruff: noqa: F811
"""Déclaration de la lecture par le contributeur et application après modération."""

import re
from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import select

from src.models import EnergyOffer, OfferContribution
from src.services.offer_grids import end_of_day
from src.services.price_scrapers import safe_download

from .med312_support import FEVRIER, FICHE
from .test_med300_source_api import (
    AUJOURDHUI, AUTRE, EMPREINTE, JOUR, SOURCE, VIDE, ajouter, banc as banc, sources_invalides,
)

PAGE = "https://example.test/vente"
DECLARATION = dict(source_read_on=JOUR.isoformat(), source_sha256=EMPREINTE.upper(), offer_url=PAGE)
ANCIENNE = (AUTRE, date(2025, 1, 1), "cd" * 32)
PARTIELLE = (AUTRE, None, None)
FICHE_SEULE = (FICHE, None, None)
PRIX = {"subscription_price": 15, "base_price": 0.2}


@pytest.fixture(autouse=True)
def sans_telechargement(monkeypatch):
    lecture = AsyncMock(side_effect=AssertionError("Le serveur ne doit pas ouvrir la fiche"))
    monkeypatch.setattr(safe_download, "download", lecture)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", lecture)
    yield
    lecture.assert_not_called()


def proposition(banc, **champs):
    return dict(contribution_type="NEW_OFFER", offer_name="Azur", offer_type="BASE",
                existing_provider_id=banc.fournisseur.id, power_kva=6, valid_from="2026-01-01",
                pricing_data=PRIX, price_sheet_url=FICHE) | champs


def succes(reponse):
    assert reponse.is_success, reponse.text
    corps = reponse.json()
    assert corps["success"] is True, corps
    return corps["data"]


async def envoyer(banc, donnees):
    return succes(await banc.client.post("/energy/contribute", json=donnees))["id"]


async def photo(banc):
    async with banc.sessions() as db:
        lignes = (await db.execute(select(OfferContribution.__table__))).mappings()
        return {ligne.id: dict(ligne) for ligne in lignes}


@pytest.mark.parametrize("voie", ["creation", "lot", "modification"])
@pytest.mark.parametrize(("invalide", "motif"), sources_invalides("price_sheet_url"))
async def test_refus_sans_enregistrement(banc, voie, invalide, motif):
    corps = proposition(banc, offer_name="Refusée")
    if "price_sheet_url" not in invalide and "source_read_on" in invalide:
        corps.pop("price_sheet_url")
    corps.update(invalide)
    if voie == "lot":
        donnees = succes(await banc.client.post("/energy/contribute/batch", json={
            "contributions": [corps, proposition(banc, **DECLARATION)],
        }))
        assert (donnees["created"], donnees["errors"]) == (1, 1), donnees
        (message,) = donnees["error_details"]
        assert re.search(motif, message, re.I)
        assert [c["offer_name"] for c in (await photo(banc)).values()] == ["Azur"]
        return
    if voie == "modification":
        identifiant = await envoyer(banc, proposition(banc, **DECLARATION))
        avant = await photo(banc)
        rep = await banc.client.put(f"/energy/contributions/{identifiant}", json=corps)
    else:
        avant = {}
        rep = await banc.client.post("/energy/contribute", json=corps)
    assert rep.json()["success"] is False, rep.text
    assert re.search(motif, rep.json()["error"]["message"], re.I)
    assert await photo(banc) == avant


@pytest.mark.parametrize("voie", ["creation", "lot", "modification", "sans-declaration"])
async def test_declaration_en_base_et_dans_les_deux_listes(banc, voie):
    donnees = proposition(banc, **DECLARATION)
    if voie == "lot":
        donnees.pop("price_sheet_url")
        bilan = succes(await banc.client.post("/energy/contribute/batch", json={
            "price_sheet_url": FICHE, "contributions": [donnees, proposition(banc, offer_name="Autre")],
        }))
        assert (bilan["created"], bilan["errors"]) == (2, 0)
    elif voie == "modification":
        identifiant = await envoyer(banc, proposition(banc))
        succes(await banc.client.put(f"/energy/contributions/{identifiant}", json=donnees))
    else:
        await envoyer(banc, donnees if voie == "creation" else proposition(banc))

    attendues = {"Azur": (JOUR, EMPREINTE, PAGE) if voie != "sans-declaration" else VIDE}
    if voie == "lot":
        attendues["Autre"] = VIDE
    lignes = await photo(banc)
    assert {c["offer_name"] for c in lignes.values()} == attendues.keys()
    for c in lignes.values():
        assert DECLARATION.keys() <= c.keys()
        assert tuple(c[cle] for cle in DECLARATION) == attendues[c["offer_name"]]
    for chemin in ("/energy/contributions", "/energy/contributions/pending"):
        liste = succes(await banc.client.get(chemin))
        assert {c["id"] for c in liste} == lignes.keys()
        for c in liste:
            jour, empreinte, page = attendues[c["offer_name"]]
            assert DECLARATION.keys() <= c.keys()
            assert tuple(c[cle] for cle in DECLARATION) == (jour and jour.isoformat(), empreinte, page)


async def test_modification_sans_declaration_efface_les_trois_champs(banc):
    identifiant = await envoyer(banc, proposition(banc, **DECLARATION))
    succes(await banc.client.put(f"/energy/contributions/{identifiant}", json=proposition(banc)))
    ligne = (await photo(banc))[identifiant]
    assert DECLARATION.keys() <= ligne.keys()
    assert tuple(ligne[cle] for cle in DECLARATION) == VIDE


@pytest.fixture(params=["approve", "bulk-approve"])
async def approuver(request, banc):
    async def appliquer(**champs):
        identifiant = await envoyer(banc, proposition(banc, **champs))
        bilan = succes(await banc.appeler(request.param, identifiant))
        if request.param == "bulk-approve":
            assert bilan["processed"] == 1, bilan
        async with banc.sessions() as db:
            return (await db.scalars(select(EnergyOffer).order_by(EnergyOffer.power_kva))).all()
    return appliquer


def source(offre):
    return offre.source_url, offre.source_read_on, offre.source_sha256


@pytest.mark.parametrize(("champs", "attendu", "page"), [
    pytest.param(DECLARATION, SOURCE, PAGE, id="complete"),
    pytest.param({}, FICHE_SEULE, FICHE, id="fiche-seule"),
    pytest.param({"source_read_on": AUJOURDHUI.isoformat()}, (FICHE, AUJOURDHUI, None), FICHE, id="sans-empreinte"),
    pytest.param({"price_sheet_url": "", "offer_url": PAGE}, VIDE, PAGE, id="page-seule"),
    pytest.param({"price_sheet_url": "ftp://example.test/prix"}, VIDE, None, id="fiche-non-web"),
])
async def test_source_et_page_des_nouvelles_puissances(approuver, champs, attendu, page):
    offres = await approuver(power_variants=[dict(PRIX, power_kva=kva) for kva in (6, 9)], **champs)
    assert [o.power_kva for o in offres] == [6, 9]
    for offre in offres:
        assert offre.offer_url == page
        assert source(offre) == attendu


@pytest.mark.parametrize(("initiale", "prix", "champs", "attendu"), [
    pytest.param(ANCIENNE, 0.21, DECLARATION, SOURCE, id="correction"),
    pytest.param(ANCIENNE, 0.21, {}, FICHE_SEULE, id="correction-fiche-seule"),
    pytest.param(ANCIENNE, 0.21, {"price_sheet_url": ""}, VIDE, id="correction-sans-fiche"),
    pytest.param(VIDE, 0.2, DECLARATION, SOURCE, id="doublon-sans-source"),
    pytest.param(PARTIELLE, 0.2, DECLARATION, PARTIELLE, id="doublon-source-partielle"),
    pytest.param(ANCIENNE, 0.2, DECLARATION, ANCIENNE, id="doublon-source-complete"),
])
async def test_grille_du_meme_jour(banc, approuver, initiale, prix, champs, attendu):
    await ajouter(banc, source=initiale)
    offre, = await approuver(pricing_data=dict(PRIX, base_price=prix), **champs)
    assert offre.id == "a" and offre.base_price == Decimal(str(prix))
    assert source(offre) == attendu


@pytest.mark.parametrize(("modifications", "champs", "attendu"), [
    pytest.param({"base_price": 0.2001}, DECLARATION, SOURCE, id="prix"),
    pytest.param({"subscription_price": 16}, {}, FICHE_SEULE, id="abonnement"),
    pytest.param({"base_price": 0.21}, {"price_sheet_url": ""}, VIDE, id="sans-fiche"),
    pytest.param({}, DECLARATION, SOURCE, id="nouvelle-lecture"),
    pytest.param({}, {"source_read_on": JOUR.isoformat()}, (FICHE, JOUR, None), id="date-seule"),
    pytest.param({}, {"offer_url": PAGE}, ANCIENNE, id="page-seule"),
    pytest.param({}, {}, ANCIENNE, id="fiche-seule"),
    pytest.param({"valid_to": "2026-01-31"}, DECLARATION, ANCIENNE, id="cloture"),
    pytest.param({"valid_to": "2026-01-31", "base_price": 0.21}, DECLARATION, SOURCE, id="cloture-et-prix"),
])
async def test_mise_a_jour_d_une_offre(banc, approuver, modifications, champs, attendu):
    await ajouter(banc, source=ANCIENNE, offer_url=AUTRE)
    offre, = await approuver(contribution_type="UPDATE_OFFER", existing_offer_id="a",
                             pricing_data=PRIX | modifications, **champs)
    for cle, valeur in (PRIX | modifications).items():
        if cle == "valid_to":
            assert offre.valid_to is not None
        else:
            assert getattr(offre, cle) == Decimal(str(valeur))
    if "offer_url" in champs:
        assert offre.offer_url == PAGE
    assert source(offre) == attendu


@pytest.mark.parametrize("action", ["RENOMMAGE", "REACTIVATION", "SUPPRESSION"])
async def test_operation_sans_changement_tarifaire(banc, approuver, action):
    await ajouter(banc, source=ANCIENNE, valid_to=FEVRIER if action == "REACTIVATION" else None)
    offre, = await approuver(contribution_type="UPDATE_OFFER", existing_offer_id="a",
                             offer_name=f"[{action}] Ciel", **DECLARATION)
    if action == "RENOMMAGE":
        assert offre.name == "Ciel"
    elif action == "REACTIVATION":
        assert offre.valid_to is None
    else:
        assert offre.valid_to is not None
    assert source(offre) == ANCIENNE


async def test_nouvelle_lecture_d_une_grille_deja_close(banc, approuver):
    """La fin renvoyée telle quelle n'est pas une clôture : la lecture déclarée prouve les prix de cette grille."""
    await ajouter(banc, source=ANCIENNE, valid_to=end_of_day(date(2026, 1, 31)))
    offre, = await approuver(contribution_type="UPDATE_OFFER", existing_offer_id="a",
                             pricing_data=PRIX | {"valid_to": "2026-01-31"}, **DECLARATION)
    assert source(offre) == SOURCE


@pytest.mark.parametrize("champs", [
    {"offer_url": "https://example.test/" + "a" * 1024},
    {"offer_url": "https://example.test/\0"},
    {"source_read_on": 20251212},
    {"source_read_on": "20251212"},
    {"source_read_on": JOUR.isoformat(), "source_sha256": ["a"]},
], ids=["page-trop-longue", "octet-nul", "date-nombre", "date-compacte", "empreinte-liste"])
async def test_valeur_hors_norme_refusee_sans_perdre_le_lot(banc, champs):
    donnees = succes(await banc.client.post("/energy/contribute/batch", json={
        "contributions": [proposition(banc, offer_name="Refusée", **champs), proposition(banc)],
    }))
    assert (donnees["created"], donnees["errors"]) == (1, 1), donnees
    assert [c["offer_name"] for c in (await photo(banc)).values()] == ["Azur"]


async def test_fiche_trop_longue_refusee_sans_emporter_le_lot(banc):
    """La fiche est enregistrée brute : des espaces suffisent à dépasser la colonne sous PostgreSQL."""
    longue = proposition(banc, offer_name="Refusée", price_sheet_url=FICHE + " " * 1024, **DECLARATION)
    donnees = succes(await banc.client.post("/energy/contribute/batch", json={
        "contributions": [longue, proposition(banc, **DECLARATION)],
    }))
    assert (donnees["created"], donnees["errors"]) == (1, 1), donnees
    assert "trop longue" in donnees["error_details"][0]


async def test_mise_a_jour_par_variantes_refusee_sans_rien_ecrire(banc):
    """Une mise à jour ne lit que pricing_data : avec des variantes, elle remettrait les prix à zéro."""
    await ajouter(banc)
    identifiant = await envoyer(banc, proposition(
        banc, contribution_type="UPDATE_OFFER", existing_offer_id="a", pricing_data=None,
        power_variants=[{"power_kva": 6, "subscription_price": 16}], **DECLARATION,
    ))
    rep = (await banc.client.post(f"/energy/contributions/{identifiant}/approve")).json()
    assert rep["success"] is False, rep
    assert "variantes" in rep["error"]["message"]
    async with banc.sessions() as db:
        offre = await db.get(EnergyOffer, "a")
        assert (offre.subscription_price, offre.base_price) == (15, Decimal("0.2"))
        assert (offre.source_url, offre.source_read_on, offre.source_sha256) == SOURCE
        assert (await db.get(OfferContribution, identifiant)).status == "pending"

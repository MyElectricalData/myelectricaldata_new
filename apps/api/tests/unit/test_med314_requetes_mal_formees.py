"""Requêtes mal formées et erreurs limitées à une offre du lot."""

import pytest

from src.routers import energy_offers

from . import med307_support
from .med307_support import GRILLE, OFFRE, autorisation

banc = med307_support.banc

ABSENT = object()


async def soumettre(banc, methode, offre):
    compte = await banc.compte("sans_role")
    chemin = "/energy/contribute"
    if methode == "PUT":
        chemin = f"/energy/contributions/{await banc.rejetee(compte)}"
    avant = await banc.contributions()
    reponse = await banc.client.request(methode, chemin, headers=autorisation(compte),
                                        json={**offre, "price_sheet_url": GRILLE})
    assert reponse.status_code == (201 if methode == "POST" else 200), reponse.text
    return avant, reponse.json()


@pytest.mark.parametrize("methode", ["POST", "PUT"])
@pytest.mark.parametrize("champ", ["offer_name", "offer_type"])
@pytest.mark.parametrize(("valeur", "code"), [
    pytest.param(ABSENT, "MISSING_FIELD", id="absent"),
    pytest.param(None, "MISSING_FIELD", id="nul"),
    pytest.param("", "MISSING_FIELD", id="vide"),
    pytest.param("   ", "MISSING_FIELD", id="espaces"),
    pytest.param(42, "INVALID_FORMAT", id="entier"),
    pytest.param([], "INVALID_FORMAT", id="liste"),
    pytest.param({}, "INVALID_FORMAT", id="objet"),
])
async def test_champ_obligatoire_invalide(banc, methode, champ, valeur, code):
    """Un refus ne crée rien et laisse la contribution rejetée intacte."""
    offre = OFFRE.copy()
    if valeur is ABSENT:
        del offre[champ]
    else:
        offre[champ] = valeur
    avant, resultat = await soumettre(banc, methode, offre)
    assert resultat["success"] is False, resultat
    assert resultat["error"]["code"] == code
    assert await banc.contributions() == avant
    if methode == "POST":
        energy_offers.send_contribution_notification.assert_not_called()
        energy_offers.slack_service.send_contribution_notification.assert_not_called()


@pytest.mark.parametrize("methode", ["POST", "PUT"])
async def test_offre_valide(banc, methode):
    """Une création ou une correction valide met l'offre en attente."""
    avant, resultat = await soumettre(banc, methode, OFFRE)
    assert resultat["success"] is True, resultat
    ligne, = await banc.contributions()
    assert ligne["id"] == resultat["data"]["id"]
    if methode == "PUT":
        assert ligne["id"] == avant[0]["id"]
    assert ligne["status"] == "pending"
    assert ligne["offer_name"] == OFFRE["offer_name"]
    assert ligne["offer_type"] == OFFRE["offer_type"]


async def proposer_lot(banc, offres, **options):
    compte = await banc.compte("sans_role")
    reponse = await banc.client.post("/energy/contribute/batch", headers=autorisation(compte),
                                     json={"contributions": offres, "price_sheet_url": GRILLE, **options})
    assert reponse.status_code == 201, reponse.text
    return reponse.json()


@pytest.mark.parametrize("rang", [0, 1], ids=["en_tete", "en_second"])
@pytest.mark.parametrize("element", [
    pytest.param("x", id="texte"),
    pytest.param(42, id="entier"),
    pytest.param(None, id="nul"),
    pytest.param([], id="liste"),
    pytest.param({**OFFRE, "offer_name": 42}, id="nom_entier"),
    pytest.param({**OFFRE, "offer_name": []}, id="nom_liste"),
    pytest.param({**OFFRE, "valid_from": 42}, id="date_entiere"),
    pytest.param({**OFFRE, "valid_from": []}, id="date_liste"),
])
async def test_format_invalide_refuse_tout_le_lot(banc, rang, element):
    offres = [OFFRE]
    offres.insert(rang, element)
    avant = await banc.contributions()
    resultat = await proposer_lot(banc, offres)
    assert resultat["success"] is False, resultat
    assert resultat["error"]["code"] == "INVALID_FORMAT"
    assert await banc.contributions() == avant
    energy_offers.send_batch_contribution_notification.assert_not_called()
    energy_offers.slack_service.send_batch_contribution_notification.assert_not_called()


async def test_droits_verifies_avant_le_format_du_lot(banc):
    avant = await banc.contributions()
    resultat = await proposer_lot(banc, ["x"], auto_approve=True)
    assert resultat["success"] is False
    assert resultat["error"]["code"] == "FORBIDDEN"
    assert await banc.contributions() == avant


@pytest.mark.parametrize("offre", [
    pytest.param({**OFFRE, "offer_name": None}, id="nom_nul"),
    pytest.param({"offer_name": "Sans type", "power_kva": 6}, id="type_absent"),
    pytest.param({**OFFRE, "offer_name": "   "}, id="nom_espaces"),
    pytest.param({**OFFRE, "offer_type": None}, id="type_nul"),
    pytest.param({**OFFRE, "offer_type": "   "}, id="type_espaces"),
    pytest.param({**OFFRE, "offer_type": 42}, id="type_entier"),
    pytest.param({**OFFRE, "offer_type": []}, id="type_liste"),
])
async def test_erreur_limitee_a_une_ligne(banc, offre):
    resultat = await proposer_lot(banc, [offre, OFFRE])
    assert resultat["success"] is True, resultat
    assert resultat["data"]["errors"] == 1
    assert resultat["data"]["created"] == 1
    ligne, = await banc.contributions()
    assert ligne["offer_name"] == OFFRE["offer_name"]


async def test_date_nulle_comme_absente(banc):
    resultat = await proposer_lot(banc, [{**OFFRE, "offer_name": "Date nulle", "valid_from": None}, OFFRE])
    assert resultat["success"] is True, resultat
    assert resultat["data"]["created"] == 2
    dates = {ligne["offer_name"]: ligne["valid_from"] for ligne in await banc.contributions()}
    assert dates == {"Date nulle": None, OFFRE["offer_name"]: None}

"""Dans un lot, une valeur nulle se traite comme une clé absente."""

import pytest

from .med307_support import GRILLE, OFFRE, autorisation, banc  # noqa: F401


async def proposer(banc, offres, **lot):
    compte = await banc.compte("sans_role")
    reponse = await banc.client.post("/energy/contribute/batch", headers=autorisation(compte),
                                     json={"contributions": offres, **lot})
    assert reponse.status_code == 201, reponse.text
    return reponse.json()


async def test_date_nulle_ou_absente_en_dernier(banc):
    """Les offres datées restent triées, les autres suivent dans l'ordre reçu."""
    offres = [
        {**OFFRE, "offer_name": "Nulle", "valid_from": None},
        {**OFFRE, "offer_name": "Février", "valid_from": "2026-02-01"},
        {**OFFRE, "offer_name": "Absente"},
        {**OFFRE, "offer_name": "Janvier", "valid_from": "2026-01-01"},
    ]
    resultat = await proposer(banc, offres, price_sheet_url=GRILLE)
    assert resultat["success"] is True, resultat
    assert resultat["data"]["created"] == 4
    lignes = {ligne["id"]: ligne for ligne in await banc.contributions()}
    crees = [lignes[identifiant] for identifiant in resultat["data"]["contribution_ids"]]
    assert [ligne["offer_name"] for ligne in crees] == ["Janvier", "Février", "Nulle", "Absente"]
    assert [ligne["valid_from"] for ligne in crees[2:]] == [None, None]


@pytest.mark.parametrize("rang", [0, 1], ids=["en_tete", "en_second"])
@pytest.mark.parametrize("nom", [{}, {"offer_name": None}], ids=["absent", "nul"])
@pytest.mark.parametrize(("puissance", "motif"), [
    pytest.param({"power_kva": 6}, "'offer_name'", id="avec_puissance"),
    pytest.param({}, "puissance (kVA) manquante", id="sans_puissance"),
])
async def test_nom_nul_comme_absent(banc, rang, nom, puissance, motif):
    """L'offre sans nom rend une erreur métier et ne fait pas perdre sa voisine."""
    offres = [{**OFFRE, "offer_name": "Voisine"}]
    offres.insert(rang, {"offer_type": "BASE", **puissance, **nom})
    resultat = await proposer(banc, offres, price_sheet_url=GRILLE)
    assert resultat["success"] is True, resultat
    assert resultat["data"]["created"] == 1
    assert resultat["data"]["error_details"] == [f"Contribution {rang + 1}: {motif}"]
    ligne, = await banc.contributions()
    assert ligne["offer_name"] == "Voisine"


@pytest.mark.parametrize("nom", [{}, {"offer_name": None}], ids=["absent", "nul"])
async def test_nom_nul_sans_fiche(banc, nom):
    """Sans fiche des prix, le refus est le même que pour un nom absent."""
    resultat = await proposer(banc, [{"offer_type": "BASE", "power_kva": 6, **nom}])
    assert resultat["error"]["code"] == "MISSING_FIELD"
    assert await banc.contributions() == []


@pytest.mark.parametrize("profil", ["visitor", "sans_role"])
async def test_application_directe_refusee_avant_de_lire_les_offres(banc, profil):
    """Un compte sans droits reçoit le refus, même avec un élément qui n'est pas un objet."""
    compte = await banc.compte(profil)
    reponse = await banc.client.post("/energy/contribute/batch", headers=autorisation(compte),
                                     json={"contributions": ["x"], "auto_approve": True})
    assert reponse.status_code == 201, reponse.text
    assert reponse.json()["error"]["code"] == "FORBIDDEN"
    assert await banc.contributions() == []

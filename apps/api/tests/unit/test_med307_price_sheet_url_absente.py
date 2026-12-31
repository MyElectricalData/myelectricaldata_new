"""Une fiche facultative absente ou nulle est enregistrée comme chaîne vide."""

import pytest

from .med307_support import GRILLE, OFFRE, autorisation, banc, verifier_contribution  # noqa: F401


@pytest.mark.parametrize("profil", ["is_admin", "moderator", "visitor", "sans_role"])
@pytest.mark.parametrize("operation", ["creer", "modifier"])
@pytest.mark.parametrize("fiche", [{}, {"price_sheet_url": None}], ids=["absente", "nulle"])
async def test_fiche_facultative(banc, profil, operation, fiche):
    """Seuls les comptes privilégiés peuvent omettre la fiche."""
    await verifier_contribution(banc, profil, operation, fiche)


@pytest.mark.parametrize("profil", ["is_admin", "moderator", "visitor", "sans_role"])
@pytest.mark.parametrize(("fiche_offre", "fiche_lot", "attendue"), [
    pytest.param({"price_sheet_url": None}, {"price_sheet_url": GRILLE}, GRILLE, id="offre_nulle"),
    pytest.param({"price_sheet_url": ""}, {"price_sheet_url": GRILLE}, GRILLE, id="offre_vide"),
    pytest.param({"price_sheet_url": "https://example.test/propre.pdf"}, {"price_sheet_url": GRILLE},
                 "https://example.test/propre.pdf", id="offre_propre"),
    pytest.param({}, {"price_sheet_url": None}, "", id="lot_nul"),
    pytest.param({"price_sheet_url": None}, {}, "", id="offre_nulle_sans_lot"),
])
async def test_fiche_nulle_dans_un_lot(banc, profil, fiche_offre, fiche_lot, attendue):
    """Une offre sans fiche prend celle du lot, et ne fait pas perdre les autres offres."""
    compte = await banc.compte(profil)
    voisine = {**OFFRE, "offer_name": "Voisine", "price_sheet_url": "https://example.test/voisine.pdf"}
    reponse = await banc.client.post("/energy/contribute/batch", headers=autorisation(compte),
                                     json={"contributions": [{**OFFRE, **fiche_offre}, voisine], **fiche_lot})
    assert reponse.status_code == 201, reponse.text
    resultat = reponse.json()
    fiches = {ligne["offer_name"]: ligne["price_sheet_url"] for ligne in await banc.contributions()}
    if not fiche_lot.get("price_sheet_url") and profil in ("visitor", "sans_role"):
        assert resultat["error"]["code"] == "MISSING_FIELD"
        assert fiches == {}
        return
    assert resultat["success"] is True, resultat
    assert resultat["data"]["created"] == 2
    assert fiches == {OFFRE["offer_name"]: attendue, "Voisine": "https://example.test/voisine.pdf"}


async def test_reactivation_sans_fiche(banc):
    """Une réactivation reste permise sans fiche, même nulle, à un compte sans rôle."""
    compte = await banc.compte("sans_role")
    offre = {**OFFRE, "offer_name": "[REACTIVATION] Offre", "price_sheet_url": None}
    reponse = await banc.client.post("/energy/contribute/batch", headers=autorisation(compte),
                                     json={"contributions": [offre], "price_sheet_url": None})
    assert reponse.status_code == 201, reponse.text
    assert reponse.json()["data"]["created"] == 1
    ligne, = await banc.contributions()
    assert ligne["price_sheet_url"] == ""
